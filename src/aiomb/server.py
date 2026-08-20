import asyncio
import logging
import struct
import traceback
from contextlib import suppress

from aiomb.exception import (
    IllegalFunctionException,
    ModbusException,
    ServerDeviceFailureException,
)
from aiomb.functions import ModbusRequest, ModbusResponse
from aiomb.mbap import MBAPHeader

logger = logging.getLogger(__name__)


class AIOModbusRequestParser:
    def __init__(
        self,
        reader: asyncio.StreamReader,
        peer: tuple[str, int],
        read_timeout: float | None = 10.0,
    ):
        self.reader = reader
        self.peer = peer
        self.read_timeout = read_timeout

    async def parse(self) -> bytes:
        async with asyncio.timeout(self.read_timeout):
            mbap_header = await self.reader.readexactly(MBAPHeader.MBAP_HEADER_SIZE)
            mbap = MBAPHeader.from_bytes(mbap_header)
            pdu = await self.reader.readexactly(mbap.length - 1)
        return mbap_header + pdu


class AIOModbusServer:
    def __init__(
        self,
        total_timeout: float = 20.0,
        read_timeout: float = 10.0,
        handle_timeout: float = 10.0,
        write_timeout: float = 10.0,
    ):
        self._server: asyncio.AbstractServer | None = None
        self._tasks: set[asyncio.Task] = set()
        self._event: asyncio.Event = asyncio.Event()
        self._is_serving: bool = False
        self.total_timeout = total_timeout
        self.read_timeout = read_timeout
        self.handle_timeout = handle_timeout
        self.write_timeout = write_timeout

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        """Override this method with your connection logic."""
        logger.info(f"Handling request: {request!r}")
        out = request.dummy_response()
        logger.info(f"Generated response: {out!r}")
        return out

    async def _handle_client_read(
        self, reader: asyncio.StreamReader
    ) -> tuple[MBAPHeader, bytes]:
        async with asyncio.timeout(self.read_timeout):
            mbap_header = await reader.readexactly(MBAPHeader.MBAP_HEADER_SIZE)
            mbap = MBAPHeader.from_bytes(mbap_header)
            pdu = await reader.readexactly(mbap.length - 1)

        return mbap, pdu

    async def _handle_client_write(
        self,
        writer: asyncio.StreamWriter,
        mbap: MBAPHeader,
        response: ModbusResponse | ModbusException,
    ) -> None:
        async with asyncio.timeout(self.write_timeout):
            pdu = response.to_response_bytes()
            logger.debug(f"res-pdu: {pdu.hex()}, length: {len(pdu)}")
            mbap.length = len(pdu) + 1
            logger.debug(f"writing: {(mbap.to_bytes() + pdu).hex()}")
            writer.write(mbap.to_bytes() + pdu)
            await writer.drain()
            logger.debug("done writing")

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ):
        try:
            mbap, pdu = await self._handle_client_read(reader)
            logger.debug(f"Received request: {pdu.hex()}")
        except (ValueError, struct.error) as e:
            logger.debug(f"Malformed request: {e!r}")
            return IllegalFunctionException(0, "Malformed request")

        try:
            request = ModbusRequest.parse_request(pdu)
        except (ValueError, struct.error) as e:
            logger.debug(f"Malformed request: {pdu.hex()} ({e!r})")
            return IllegalFunctionException(0, "Malformed request")
        except ModbusException as e:
            logger.debug(f"Weird request: {pdu.hex()} ({e!r})")
            return e

        try:
            async with asyncio.timeout(self.handle_timeout):
                response = await self.handle(request, mbap.unit_id)
        except TimeoutError:
            logger.error("Took too long to handle request")
            response = ServerDeviceFailureException(request.FUNCTION_CODE)
        except ModbusException as e:
            logger.debug(f"Handler returned ModbusException: {e!r}")
            response = e
        except Exception as e:
            logger.error(f"Handler raised unexpected exception: {e!r}")
            response = ServerDeviceFailureException(request.FUNCTION_CODE)
            traceback.print_exc()
        if response.fc() != request.FUNCTION_CODE:
            logger.error("Internal error, response FC not equal request FC")
            response = ServerDeviceFailureException(request.FUNCTION_CODE)

        try:
            await self._handle_client_write(writer, mbap, response)
        except TimeoutError:
            logger.debug("Took too long to write response")

    async def _handle_client_wrapper(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ):
        peer = writer.get_extra_info("peername")
        try:
            while self._is_serving:
                async with asyncio.timeout(self.total_timeout):
                    await self._handle_client(reader, writer)
        except TimeoutError:
            logger.debug("Client timed out... stopping connection")
        except asyncio.IncompleteReadError:
            logger.debug("Client went away")
            return
        except ConnectionError as e:
            logger.debug(f"Connection error while handling request: {e!r}")
            return
        except Exception as e:
            logger.debug(f"Error handling client {peer}: {e!r}")
        except asyncio.CancelledError:
            logger.info("Client handler was cancelled!")
            raise
        finally:
            logger.debug(f"Client disconnected: {peer}")
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()

    async def _on_connect(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ):
        peer = writer.get_extra_info("peername")
        logger.info(f"Client connected: {peer}")
        task = asyncio.create_task(self._handle_client_wrapper(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def serve(self, host: str = "127.0.0.1", port: int = 502):
        self._server = await asyncio.start_server(self._on_connect, host, port)

        async with self._server:
            self._is_serving = True
            task = asyncio.create_task(self._server.serve_forever())
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                self._is_serving = False
                logger.info("Cancelled!")
                for handler in self._tasks:
                    handler.cancel()
                await asyncio.wait_for(asyncio.gather(*self._tasks), timeout=3)
                task.cancel()
                await task
                raise
            finally:
                logger.info("Server stopped serving")
