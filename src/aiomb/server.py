"""The Modbus TCP servers."""

import asyncio
import logging
import struct
import traceback
from contextlib import suppress
from typing import Any, Literal, Self

from aiomb.exception import (
    IllegalDataAddressException,
    IllegalDataValueException,
    IllegalFunctionException,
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
from aiomb.memory import SIZE, BitMemory, Ranges, RegisterMemory
from aiomb.register import (
    Bit,
    BitTable,
    RegisterTable,
    Table,
    decode_values,
    encode_values,
)
from aiomb.specification import Field, Specification, _set_value
from aiomb.util import Addressing, Order, get_offsets

logger = logging.getLogger(__name__)


def _format_peer(peer: Any) -> str:
    """The address of a client for in the logs, unknown if it is already gone."""
    if not peer:
        return "(unknown)"
    host, port = peer[:2]
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


class AIOModbusServer:
    """
    A Modbus TCP server. Subclass it and override the methods for the requests that you
    need, such as `read_holding_registers_request`. They receive and return plain
    values: a list of booleans for coils and discrete inputs, and 2 bytes for each
    register. Addresses are zero-based, as they are sent.

    Raise a `ModbusException`, such as `IllegalDataAddressException()`, to return an
    error to the client. For full control, override `handle` instead.

    Use `async with` to run it alongside other code, or `serve_forever` to only run the
    server. The requests of each client are handled one at a time.

    Args:
        host: Interface to listen on, use "0.0.0.0" for all IPv4 interfaces.
        port: TCP port to listen on, use 0 to pick a free one (see the `port` property).
        total_timeout: Seconds for a whole request, including waiting for it.
        read_timeout: Seconds to wait for a request, so idle clients are disconnected
            after this.
        handle_timeout: Seconds that `handle` may take.
        write_timeout: Seconds that sending the response may take.
        unimplemented: What methods do that are not overridden. With "error", they raise
            an `IllegalDataAddressException`. With "zeros", reads return 0 or False, and
            writes are confirmed but ignored.
    """

    # What clients receive if `handle` takes too long
    _TIMEOUT_EXCEPTION: type[ModbusException] = ServerDeviceFailureException

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 502,
        total_timeout: float = 20.0,
        read_timeout: float = 10.0,
        handle_timeout: float = 10.0,
        write_timeout: float = 10.0,
        *,
        unimplemented: Literal["error", "zeros"] = "error",
    ):
        if unimplemented not in ("error", "zeros"):
            raise ValueError(f'Should be "error" or "zeros": {unimplemented!r}')
        self.unimplemented: Literal["error", "zeros"] = unimplemented

        self._host = host
        self._port = port

        self.total_timeout = total_timeout
        self.read_timeout = read_timeout
        self.handle_timeout = handle_timeout
        self.write_timeout = write_timeout

        self._server: asyncio.Server | None = None
        # The handler of each client, with the address of the client
        self._tasks: dict[asyncio.Task[None], tuple[str, int]] = {}
        self._is_serving: bool = False

    @property
    def port(self) -> int:
        """
        The TCP port. While the server is listening this is the actual one, also if it
        was created with port 0.
        """
        if self._server is not None and self._server.sockets:
            return self._server.sockets[0].getsockname()[1]
        return self._port

    @property
    def clients(self) -> list[tuple[str, int]]:
        """The IP address and port of each connected client."""
        return list(self._tasks.values())

    def _check_unimplemented(self) -> None:
        if self.unimplemented == "error":
            raise IllegalDataAddressException(message="Not implemented by this server")

    async def read_coils_request(
        self, address: int, quantity: int, uid: int
    ) -> list[bool]:
        """Return the values of `quantity` coils (function code 1)."""
        self._check_unimplemented()
        return [False] * quantity

    async def read_discrete_inputs_request(
        self, address: int, quantity: int, uid: int
    ) -> list[bool]:
        """Return the values of `quantity` discrete inputs (function code 2)."""
        self._check_unimplemented()
        return [False] * quantity

    async def read_holding_registers_request(
        self, address: int, quantity: int, uid: int
    ) -> bytes:
        """
        Return the values of `quantity` holding registers, 2 bytes for each (function
        code 3).
        """
        self._check_unimplemented()
        return bytes(2 * quantity)

    async def read_input_registers_request(
        self, address: int, quantity: int, uid: int
    ) -> bytes:
        """
        Return the values of `quantity` input registers, 2 bytes for each (function code
        4).
        """
        self._check_unimplemented()
        return bytes(2 * quantity)

    async def write_single_coil_request(
        self, address: int, value: bool, uid: int
    ) -> None:
        """
        Store the value of one coil (function code 5). Calls
        `write_multiple_coils_request` by default.
        """
        await self.write_multiple_coils_request(address, [value], uid)

    async def write_single_register_request(
        self, address: int, value: bytes, uid: int
    ) -> None:
        """
        Store the 2 bytes of one holding register (function code 6). Calls
        `write_multiple_registers_request` by default.
        """
        await self.write_multiple_registers_request(address, value, uid)

    async def write_multiple_coils_request(
        self, address: int, values: list[bool], uid: int
    ) -> None:
        """Store the values of one or more coils (function code 15)."""
        self._check_unimplemented()

    async def write_multiple_registers_request(
        self, address: int, values: bytes, uid: int
    ) -> None:
        """
        Store the values of one or more holding registers, 2 bytes for each (function
        code 16).
        """
        self._check_unimplemented()

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        """
        Calls the method for the type of request. Override this to handle the request
        objects yourself, and use `super().handle(request, uid)` to still call them.
        """
        address = request.address
        match request:
            case ReadCoils(quantity=quantity):
                bits = await self.read_coils_request(address, quantity, uid)
                return request.make_response(bits)
            case ReadDiscreteInputs(quantity=quantity):
                bits = await self.read_discrete_inputs_request(address, quantity, uid)
                return request.make_response(bits)
            case ReadHoldingRegisters(quantity=quantity):
                data = await self.read_holding_registers_request(address, quantity, uid)
                return request.make_response(data)
            case ReadInputRegisters(quantity=quantity):
                data = await self.read_input_registers_request(address, quantity, uid)
                return request.make_response(data)
            case WriteSingleCoil():
                await self.write_single_coil_request(address, request.value, uid)
                return request.expected_response()
            case WriteSingleRegister():
                await self.write_single_register_request(address, request.value, uid)
                return request.expected_response()
            case WriteMultipleCoils():
                await self.write_multiple_coils_request(address, request.values, uid)
                return request.expected_response()
            case WriteMultipleRegisters():
                await self.write_multiple_registers_request(
                    address, request.values, uid
                )
                return request.expected_response()
        raise IllegalFunctionException(request.FUNCTION_CODE)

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
            response = self._TIMEOUT_EXCEPTION(request.FUNCTION_CODE)
        except ModbusException as e:
            logger.debug(f"Handler returned ModbusException: {e!r}")
            response = e
            if e.fc() == 0:  # Not a change of `e`, as it can be raised more than once
                response = ModbusException(
                    request.FUNCTION_CODE, str(e), e.exception_code
                )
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
        peer = _format_peer(writer.get_extra_info("peername"))
        try:
            while self._is_serving:
                async with asyncio.timeout(self.total_timeout):
                    await self._handle_client(reader, writer)
        except TimeoutError:
            logger.info(f"Client {peer} timed out, closing the connection")
        except asyncio.IncompleteReadError:
            logger.info(f"Client {peer} disconnected")
            return
        except ConnectionError as e:
            logger.info(f"Client {peer} lost the connection: {e}")
            return
        except Exception as e:
            logger.info(f"Client {peer} caused an error: {e!r}")
        except asyncio.CancelledError:
            logger.info(f"Client {peer} disconnected by the server")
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
        logger.info(f"Client {_format_peer(peer)} connected")
        task = asyncio.create_task(self._handle_client_wrapper(reader, writer))
        # Unknown if the client is already gone, and IPv6 addresses have more items
        self._tasks[task] = peer[:2] if peer else ("", 0)
        task.add_done_callback(lambda task: self._tasks.pop(task, None))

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


class AIOModbusMemoryServer(AIOModbusServer):
    """
    A server that keeps all values in memory. Clients read and write the memory, and so
    can you, with `holding`, `input`, `coils` and `discrete`. For example,
    `server.input.write_f32(0, 21.5)` or `server.coils[3] = True`.

    By default clients can use all addresses. If you give the ranges of any table, only
    those are available, and the tables without ranges are not. Other addresses raise an
    `IllegalDataAddressException`. You can always use all of them yourself.

    Override `on_write_registers` or `on_write_coils` to respond to writes.

    Args:
        host: Interface to listen on, use "0.0.0.0" for all IPv4 interfaces.
        port: TCP port to listen on, use 0 to pick a free one (see the `port` property).
        holding: The addresses of holding registers that clients can use, as one or more
            ranges.
        input: The same for input registers.
        coils: The same for coils.
        discrete: The same for discrete inputs.
        byteorder: Order of the bytes within values, as in the client.
        wordorder: Order of the registers within values, as in the client.
        addressing: How you number addresses, as in the client. Also applies to the
            ranges.
        total_timeout: Seconds for a whole request, including waiting for it.
        read_timeout: Seconds to wait for a request, so idle clients are disconnected
            after this.
        handle_timeout: Seconds that handling a request may take.
        write_timeout: Seconds that sending the response may take.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 502,
        *,
        holding: Ranges | None = None,
        input: Ranges | None = None,
        coils: Ranges | None = None,
        discrete: Ranges | None = None,
        byteorder: Order = ">",
        wordorder: Order = ">",
        addressing: Addressing = "zero-based",
        total_timeout: float = 20.0,
        read_timeout: float = 10.0,
        handle_timeout: float = 10.0,
        write_timeout: float = 10.0,
    ):
        super().__init__(
            host, port, total_timeout, read_timeout, handle_timeout, write_timeout
        )
        if any(ranges is not None for ranges in (holding, input, coils, discrete)):
            holding = () if holding is None else holding
            input = () if input is None else input
            coils = () if coils is None else coils
            discrete = () if discrete is None else discrete
        coil_offset, discrete_offset, holding_offset, input_offset = get_offsets(
            addressing
        )
        self.holding = RegisterMemory(
            holding,
            table="holding",
            offset=holding_offset,
            byteorder=byteorder,
            wordorder=wordorder,
        )
        self.input = RegisterMemory(
            input,
            table="input",
            offset=input_offset,
            byteorder=byteorder,
            wordorder=wordorder,
        )
        self.coils = BitMemory(coils, table="coil", offset=coil_offset)
        self.discrete = BitMemory(discrete, table="discrete", offset=discrete_offset)

    async def on_write_registers(
        self, addresses: range, new: RegisterMemory, uid: int
    ) -> None:
        """
        Override this method to respond to writes of holding registers. It is called
        just before the values are stored: `new` is a copy of `holding` that already has
        them, so you can compare both. Changes to `new` are ignored.

        Raise a `ModbusException` to refuse the write, in which case nothing is stored.
        """

    async def on_write_coils(self, addresses: range, new: BitMemory, uid: int) -> None:
        """The same as `on_write_registers`, for writes of coils."""

    def _check_open(
        self, memory: RegisterMemory | BitMemory, address: int, quantity: int
    ) -> None:
        if not memory._is_open(address, quantity):
            raise IllegalDataAddressException()

    async def read_coils_request(
        self, address: int, quantity: int, uid: int
    ) -> list[bool]:
        self._check_open(self.coils, address, quantity)
        return self.coils._load(address, quantity)

    async def read_discrete_inputs_request(
        self, address: int, quantity: int, uid: int
    ) -> list[bool]:
        self._check_open(self.discrete, address, quantity)
        return self.discrete._load(address, quantity)

    async def read_holding_registers_request(
        self, address: int, quantity: int, uid: int
    ) -> bytes:
        self._check_open(self.holding, address, quantity)
        return self.holding._load(address, quantity)

    async def read_input_registers_request(
        self, address: int, quantity: int, uid: int
    ) -> bytes:
        self._check_open(self.input, address, quantity)
        return self.input._load(address, quantity)

    async def write_multiple_coils_request(
        self, address: int, values: list[bool], uid: int
    ) -> None:
        self._check_open(self.coils, address, len(values))
        new = self.coils._copy()
        new._store(address, values)
        start = address + self.coils._offset
        await self.on_write_coils(range(start, start + len(values)), new, uid)
        self.coils._store(address, values)

    async def write_multiple_registers_request(
        self, address: int, values: bytes, uid: int
    ) -> None:
        quantity = len(values) // 2
        self._check_open(self.holding, address, quantity)
        new = self.holding._copy()
        new._store(address, values)
        start = address + self.holding._offset
        await self.on_write_registers(range(start, start + quantity), new, uid)
        self.holding._store(address, values)


class AIOModbusDummy(AIOModbusMemoryServer):
    """
    An `AIOModbusMemoryServer` for testing, that already has some values: input
    registers contain their own address, and discrete inputs are True for odd addresses.
    Coils and holding registers start as False and 0.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 502, **kwargs: Any):
        super().__init__(host, port, **kwargs)
        self.input.data[:] = struct.pack(f">{SIZE}H", *range(SIZE))
        self.discrete[:] = [False, True] * (SIZE // 2)


class AIOModbusSpecificationServer[S: Specification](AIOModbusServer):
    """
    Serves the values of a specification. Changes to `values` are visible to clients
    right away, and values that clients write end up in `values`.

    Override `on_write` to respond to writes. The methods for each type of request, such
    as `read_coils_request`, are not used.
    """

    def __init__(
        self,
        values: S,
        host: str = "127.0.0.1",
        port: int = 502,
        byteorder: Order = ">",
        wordorder: Order = ">",
        addressing: Addressing = "zero-based",
        total_timeout: float = 20.0,
        read_timeout: float = 10.0,
        handle_timeout: float = 10.0,
        write_timeout: float = 10.0,
    ):
        super().__init__(
            host, port, total_timeout, read_timeout, handle_timeout, write_timeout
        )
        self.values = values
        self.byteorder: Order = byteorder
        self.wordorder: Order = wordorder

        coil_offset, discrete_offset, holding_offset, input_offset = get_offsets(
            addressing
        )
        self._offsets: dict[Table, int] = {
            "coil": coil_offset,
            "discrete": discrete_offset,
            "holding": holding_offset,
            "input": input_offset,
        }
        self._fields = {table: self._map_fields(table) for table in self._offsets}

        # Raise now if there are invalid values, instead of when a client asks for them
        values._check_lengths()
        for item in values.__layout__:
            item.to_raw(values)
            if not item.is_bit:
                self._encode(item)

    async def on_write(self, changes: dict[str, Any], uid: int) -> None:
        """
        Override this method to respond to writes. It is called with the new values by
        (dotted) name, just before they are stored in `values`. Raise a ModbusException
        to refuse the write, in which case nothing is stored. Its function code does not
        matter, as it is replaced by that of the request.
        """

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        match request:
            case ReadCoils():
                return request.make_response(self._read_bits("coil", request))
            case ReadDiscreteInputs():
                return request.make_response(self._read_bits("discrete", request))
            case ReadHoldingRegisters():
                return request.make_response(self._read_registers("holding", request))
            case ReadInputRegisters():
                return request.make_response(self._read_registers("input", request))
            case WriteSingleCoil():
                await self._write_bits(request, [request.value], uid)
                return request.expected_response()
            case WriteMultipleCoils():
                await self._write_bits(request, request.values, uid)
                return request.expected_response()
            case WriteSingleRegister():
                await self._write_registers(request, request.value, uid)
                return request.expected_response()
            case WriteMultipleRegisters():
                await self._write_registers(request, request.values, uid)
                return request.expected_response()
        raise IllegalFunctionException(request.FUNCTION_CODE)

    def _map_fields(self, table: Table) -> dict[int, list[Field]]:
        """The fields at each address. Gaps that can be read have no fields."""
        name = type(self.values).__name__
        items = [i for i in self.values.__layout__ if i.location.table == table]
        items.sort(key=lambda i: i.start)
        result: dict[int, list[Field]] = {}
        previous: Field | None = None
        for item in items:
            offset = self._offsets[table]
            if item.addresses[0] < offset or item.addresses[-1] > offset + 0xFFFF:
                raise ValueError(
                    f"{name}.{item.name}: address {item.addresses[0]} is not possible"
                    " with this addressing"
                )
            if previous is not None:
                if item.start < previous.end:
                    raise ValueError(
                        f"{name}: cannot serve overlapping fields {previous.name} and"
                        f" {item.name}"
                    )
                gap = range(previous.addresses.stop, item.addresses.start)
                if len(gap) <= self.values.__max_gap__:
                    result |= {address: [] for address in gap}
            for address in item.addresses:
                result.setdefault(address, []).append(item)
            previous = item
        return result

    def _find(
        self, table: Table, addresses: range, fc: int, allow_gaps: bool
    ) -> list[Field]:
        """The fields at a range of addresses, raises if any address does not exist."""
        items: dict[str, Field] = {}
        for address in addresses:
            found = self._fields[table].get(address)
            if found is None or (not found and not allow_gaps):
                raise IllegalDataAddressException(fc, f"No {table} address {address}")
            items |= {item.name: item for item in found}
        return list(items.values())

    def _encode(self, item: Field) -> bytes:
        assert not isinstance(item.location, Bit)
        raw = item.to_raw(self.values)
        return encode_values(item.location, [raw], self.byteorder, self.wordorder)

    def _get_addresses(self, table: Table, addresses: range) -> range:
        """Convert the addresses of a request to those of the specification."""
        offset = self._offsets[table]
        return range(addresses.start + offset, addresses.stop + offset)

    def _read_bits(
        self, table: BitTable, request: ReadCoils | ReadDiscreteInputs
    ) -> list[bool]:
        self.values._check_lengths()
        addresses = self._get_addresses(table, request.range())
        bits = [False] * request.quantity
        for item in self._find(
            table, addresses, request.FUNCTION_CODE, allow_gaps=True
        ):
            bits[item.start - addresses.start] = item.to_raw(self.values)
        return bits

    def _read_registers(
        self, table: RegisterTable, request: ReadHoldingRegisters | ReadInputRegisters
    ) -> bytes:
        self.values._check_lengths()
        addresses = self._get_addresses(table, request.range())
        start = addresses.start * 2
        data = bytearray(request.quantity * 2)
        for item in self._find(
            table, addresses, request.FUNCTION_CODE, allow_gaps=True
        ):
            # Requests can start or end halfway a value
            for index, byte in enumerate(self._encode(item), item.start - start):
                if 0 <= index < len(data):
                    data[index] = byte
        return bytes(data)

    async def _write_bits(
        self,
        request: WriteSingleCoil | WriteMultipleCoils,
        bits: list[bool],
        uid: int,
    ) -> None:
        fc = request.FUNCTION_CODE
        addresses = self._get_addresses("coil", request.range())
        items = self._find("coil", addresses, fc, allow_gaps=False)
        changes = {item.name: bits[item.start - addresses.start] for item in items}
        await self._store(changes, uid, fc)

    async def _write_registers(
        self,
        request: WriteSingleRegister | WriteMultipleRegisters,
        data: bytes,
        uid: int,
    ) -> None:
        fc = request.FUNCTION_CODE
        addresses = self._get_addresses("holding", request.range())
        start = addresses.start * 2
        changes: dict[str, Any] = {}
        for item in self._find("holding", addresses, fc, allow_gaps=False):
            assert not isinstance(item.location, Bit)
            if item.start < start or item.end > start + len(data):
                raise IllegalDataAddressException(
                    fc, f"Only part of the registers of {item.name} are written"
                )
            raw = decode_values(
                item.location,
                data[item.start - start : item.end - start],
                self.byteorder,
                self.wordorder,
            )[0]
            try:
                item.location.check_raw(raw)
            except ValueError as e:
                raise IllegalDataValueException(fc, f"{item.name}: {e}") from e
            changes[item.name] = item.location.from_raw(raw)
        await self._store(changes, uid, fc)

    async def _store(self, changes: dict[str, Any], uid: int, fc: int) -> None:
        self.values._check_lengths()
        try:
            await self.on_write(changes, uid)
        except ModbusException as e:
            e.function_code = fc | 0x80  # Not known to `on_write`
            raise
        for name, value in changes.items():
            _set_value(self.values, name, value)
