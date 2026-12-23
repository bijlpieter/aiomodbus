"""The Modbus TCP servers."""

import asyncio
import logging
import struct
import traceback
from contextlib import suppress
from typing import Self

from aiomb.exception import (
    IllegalDataValueException,
    ModbusException,
    ServerDeviceFailureException,
)
from aiomb.functions import (
    ModbusRequest,
    ModbusResponse,
    ReadCoils,
    ReadDiscreteInputs,
    ReadHoldingRegisters,
    ReadInputRegisters,
    WriteMultipleCoils,
    WriteMultipleRegisters,
    WriteSingleCoil,
    WriteSingleRegister,
)
from aiomb.mbap import MBAPHeader

logger = logging.getLogger(__name__)


class AIOModbusServer:
    """
    A Modbus TCP server. Subclass it and override `handle` to respond to requests, as by
    default the responses contain generated data.

    Use `async with` to run it alongside other code, or `serve_forever` to only run the
    server. The requests of each client are handled one at a time.

    Args:
        host: Interface to listen on, use "0.0.0.0" for all IPv4 interfaces.
        port: TCP port to listen on.
        total_timeout: Seconds for a whole request, including waiting for it.
        read_timeout: Seconds to wait for a request, so idle clients are disconnected
            after this.
        handle_timeout: Seconds that `handle` may take.
        write_timeout: Seconds that sending the response may take.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 502,
        total_timeout: float = 20.0,
        read_timeout: float = 10.0,
        handle_timeout: float = 10.0,
        write_timeout: float = 10.0,
    ):
        self._host = host
        self._port = port

        self.total_timeout = total_timeout
        self.read_timeout = read_timeout
        self.handle_timeout = handle_timeout
        self.write_timeout = write_timeout

        self._server: asyncio.AbstractServer | None = None
        self._tasks: set[asyncio.Task] = set()
        self._is_serving: bool = False

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        """Override this method with your connection logic."""
        logger.info(f"Handling request:   {request!r}")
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
        pdu = response.to_bytes()
        mbap.length = len(pdu) + 1
        writer.write(mbap.to_bytes() + pdu)

        async with asyncio.timeout(self.write_timeout):
            await writer.drain()

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ):
        """Wait for a single request and respond to it."""
        mbap, pdu = await self._handle_client_read(reader)
        logger.debug(f"Received request: {pdu.hex()}")

        try:
            request = ModbusRequest.parse_request(pdu)
        except ModbusException as e:
            logger.debug(f"Invalid request: {pdu.hex()} ({e!r})")
            response = e
        except (ValueError, struct.error) as e:
            logger.debug(f"Malformed request: {pdu.hex()} ({e!r})")
            response = IllegalDataValueException(pdu[0])
        else:
            response = await self._handle_request(request, mbap.unit_id)

        try:
            await self._handle_client_write(writer, mbap, response)
        except TimeoutError:
            logger.debug("Took too long to write response")

    async def _handle_request(
        self, request: ModbusRequest, uid: int
    ) -> ModbusResponse | ModbusException:
        """
        Call `handle`, and convert anything that goes wrong to an error for the client.
        """
        try:
            async with asyncio.timeout(self.handle_timeout):
                response = await self.handle(request, uid)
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
        return response

    async def _handle_client_wrapper(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ):
        """
        Handle the requests of a client until it disconnects, times out or the server
        stops.
        """
        peer = writer.get_extra_info("peername")
        try:
            while self._is_serving:
                async with asyncio.timeout(self.total_timeout):
                    await self._handle_client(reader, writer)
        except TimeoutError:
            logger.info(f"Client [{peer}] timed out... stopping connection")
        except asyncio.IncompleteReadError:
            logger.info(f"Client [{peer}] went away")
            return
        except ConnectionError as e:
            logger.info(f"[{peer}] Connection error while handling request: {e!r}")
            return
        except Exception as e:
            logger.info(f"Error handling client [{peer}]: {e!r}")
        except asyncio.CancelledError:
            logger.info("Client handler was cancelled!")
            raise
        finally:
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

    async def serve(self):
        """Start listening for clients, does not wait until the server stops."""
        if self._server is not None:
            return

        self._server = await asyncio.start_server(
            self._on_connect, self._host, self._port
        )

        self._is_serving = True

    async def close(self) -> None:
        """Disconnect all clients and stop listening."""
        if self._server is None:
            return

        self._is_serving = False

        for handler in self._tasks:
            handler.cancel()
        await asyncio.wait_for(
            asyncio.gather(*self._tasks, return_exceptions=True), timeout=3
        )

        self._server.close()
        await self._server.wait_closed()

        self._server = None
        logger.info("Server stopped serving")

    async def __aenter__(self) -> Self:
        await self.serve()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()

    async def serve_forever(self):
        """Run the server until this is cancelled."""
        async with self:
            await asyncio.Future()


class AIOModbusDummy(AIOModbusServer):
    """
    A server for testing, that stores coils and holding registers in memory.

    Values that are not set read as False or 0. Input registers return their own address
    and discrete inputs are True for odd addresses.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.coils: dict[int, bool] = {}
        self.registers: dict[int, int] = {}

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        match request:
            case ReadCoils():
                return request.make_response(
                    values=[self.coils.get(addr, False) for addr in request.range()]
                )
            case ReadDiscreteInputs():
                return request.make_response(
                    values=[bool(addr & 1) for addr in request.range()]
                )
            case ReadHoldingRegisters():
                out = [self.registers.get(addr, 0) for addr in request.range()]
                return request.make_response(
                    values=struct.pack(">" + "H" * len(out), *out)
                )
            case ReadInputRegisters():
                out = list(request.range())
                return request.make_response(
                    values=struct.pack(">" + "H" * len(out), *out)
                )
            case WriteSingleCoil():
                self.coils[request.address] = bool(request.value)
                return request.expected_response()
            case WriteSingleRegister():
                self.registers[request.address] = request.to_int()
                return request.expected_response()
            case WriteMultipleCoils():
                self.coils.update(request.to_dict())
                return request.expected_response()
            case WriteMultipleRegisters():
                self.registers.update(request.to_dict())
                return request.expected_response()
        raise NotImplementedError(f"Unsupported request type: {type(request)}")
