"""The Modbus TCP client."""

import asyncio
import logging
import struct
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from typing import Any, Self, overload

from aiomb.exception import IllegalDataAddressException, ServerResponseError
from aiomb.functions import (
    MaskWriteRegister,
    MaskWriteRegisterResponse,
    ModbusRequest,
    ModbusResponse,
    ReadBitsResponse,
    ReadCoils,
    ReadCoilsResponse,
    ReadDiscreteInputs,
    ReadDiscreteInputsResponse,
    ReadHoldingRegisters,
    ReadHoldingRegistersResponse,
    ReadInputRegisters,
    ReadInputRegistersResponse,
    ReadRegistersResponse,
    ReadRequest,
    WriteMultipleCoils,
    WriteMultipleCoilsResponse,
    WriteMultipleRegisters,
    WriteMultipleRegistersResponse,
    WriteSingleCoil,
    WriteSingleCoilResponse,
    WriteSingleRegister,
    WriteSingleRegisterResponse,
)
from aiomb.mbap import MBAPHeader
from aiomb.register import (
    Bit,
    BitTable,
    Data,
    Register,
    RegisterTable,
    decode_values,
    encode_values,
    get_quantity,
    to_raw_values,
)
from aiomb.specification import Base, Block, Specification, get_base_offsets
from aiomb.util import (
    Addressing,
    Order,
    check_orders,
    count_registers,
    count_struct_registers,
    decode,
    decode_struct,
    encode_sequence,
    encode_struct,
    get_bit_masks,
    get_offsets,
    swap_bytes,
    unpack_registers,
)

logger = logging.getLogger(__name__)

# None is a valid value, for registers with a nan
_MISSING: Any = object()


class Connection:
    """
    A single TCP connection, matches responses to requests by transaction ID. It closes
    itself if there are no requests for `idle_timeout` seconds. The `name` is shown in
    the log.
    """

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        idle_timeout: float | None = None,
        name: str = "",
    ):
        self._name = name
        self._is_closed = False
        self._reader = reader
        self._writer = writer
        self._idle_timeout = idle_timeout
        self._idle_timer: asyncio.TimerHandle | None = None
        self._active = 0  # Number of requests in progress
        self._is_retired = False
        self.received = 0  # Number of responses, including those that came too late
        self._pending: dict[int, asyncio.Future[tuple[MBAPHeader, bytes]]] = {}
        self._last_transaction_id = 0

        self._reader_task = asyncio.create_task(self._read_loop())
        self._start_idle_timer()
        logger.debug("%s connected", name)

    def _close(self, reason: str) -> None:
        """Close the connection, only the first reason is logged."""
        if not self._is_closed:
            self._is_closed = True
            logger.debug("%s disconnected: %s", self._name, reason)
        self._writer.close()

    def _start_idle_timer(self) -> None:
        if self._idle_timeout is not None and not self.is_closing():
            loop = asyncio.get_running_loop()
            reason = f"no requests for {self._idle_timeout:g} s"
            self._idle_timer = loop.call_later(self._idle_timeout, self._close, reason)

    def _stop_idle_timer(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def retire(self) -> None:
        """Close as soon as there are no more requests in progress."""
        self._is_retired = True
        if self._active == 0:
            self._stop_idle_timer()
            self._close("replaced after a timeout")

    def is_closing(self) -> bool:
        return self._writer.is_closing()

    async def request(self, uid: int, pdu: bytes) -> tuple[MBAPHeader, bytes]:
        """
        Send a request PDU and wait for its response. Other requests can be in progress
        at the same time. If this is cancelled, a late response is ignored.
        """
        self._active += 1
        self._stop_idle_timer()
        try:
            return await self._request(uid, pdu)
        finally:
            self._active -= 1
            if self._active == 0:
                if self._is_retired:
                    self._close("replaced after a timeout")
                else:
                    self._start_idle_timer()

    def _next_transaction_id(self) -> int:
        """
        Count from 1 to 65535 and start again, so an ID is reused as late as possible.
        That way, a late response to an abandoned request is not mistaken for that of a
        newer one.
        """
        if len(self._pending) >= 0xFFFF:
            raise ConnectionError("Too many requests in progress")
        while True:
            self._last_transaction_id = self._last_transaction_id % 0xFFFF + 1
            if self._last_transaction_id not in self._pending:
                return self._last_transaction_id

    async def _request(self, uid: int, pdu: bytes) -> tuple[MBAPHeader, bytes]:
        if self.is_closing():
            raise ConnectionError("Connection is closed")
        transaction_id = self._next_transaction_id()
        header = MBAPHeader(
            transaction_id=transaction_id,
            protocol_id=0,
            length=1 + len(pdu),
            unit_id=uid,
        )
        future = asyncio.get_running_loop().create_future()
        self._pending[transaction_id] = future

        is_logged = logger.isEnabledFor(logging.DEBUG)
        name = f"{self._name} unit {uid} #{transaction_id}" if is_logged else ""
        start = time.perf_counter()
        try:
            if is_logged:
                logger.debug("%s > %s", name, pdu.hex(" "))
            self._writer.write(header.to_bytes() + pdu)
            await self._writer.drain()
            header, response = await future
            if is_logged:
                ms = 1000 * (time.perf_counter() - start)
                logger.debug("%s < %s (%.1f ms)", name, response.hex(" "), ms)
            return header, response
        except BaseException as e:
            if is_logged:
                # A timeout of the client also cancels the request
                is_cancelled = isinstance(e, asyncio.CancelledError)
                reason = "timeout or cancelled" if is_cancelled else _explain(e)
                ms = 1000 * (time.perf_counter() - start)
                logger.debug("%s no response after %.1f ms: %s", name, ms, reason)
            raise
        finally:
            del self._pending[transaction_id]

    async def _read_loop(self) -> None:
        """
        Pass on responses to the requests that wait for them, until the connection is
        closed or fails. Requests that are still in progress then fail as well.
        """
        error: Exception = ConnectionError("Connection is closed")
        try:
            while True:
                header = MBAPHeader.from_bytes(
                    await self._reader.readexactly(MBAPHeader.MBAP_HEADER_SIZE)
                )
                pdu = await self._reader.readexactly(header.length - 1)
                self.received += 1
                future = self._pending.get(header.transaction_id)
                if future is not None and not future.done():
                    future.set_result((header, pdu))
                elif logger.isEnabledFor(logging.DEBUG):
                    name = f"{self._name} unit {header.unit_id}"
                    text = f"{name} #{header.transaction_id} < {pdu.hex(' ')}"
                    logger.debug("%s (ignored, no request is waiting for this)", text)
        except Exception as exc:
            error = exc
        finally:
            self._stop_idle_timer()
            self._close(_explain(error))
            self._fail_pending(error)

    def _fail_pending(self, error: Exception) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(error)
                future.exception()  # Mark as retrieved, the request may have failed

    async def close(self) -> None:
        """Close the connection, requests in progress fail with a `ConnectionError`."""
        self._stop_idle_timer()
        self._close("closed by the client")
        self._fail_pending(ConnectionError("Connection is closed"))
        self._reader_task.cancel()
        await asyncio.wait([self._reader_task])
        with suppress(OSError):
            await self._writer.wait_closed()


def _explain(error: BaseException) -> str:
    """A short text for the log."""
    if isinstance(error, asyncio.IncompleteReadError):
        return "closed by the server"
    return str(error) or type(error).__name__


# By function code
_TABLES = {
    1: "coils",
    2: "discrete inputs",
    3: "holding registers",
    4: "input registers",
    5: "coils",
    6: "holding registers",
    15: "coils",
    16: "holding registers",
    22: "holding registers",
}


def _create_request[T, R: ModbusRequest[Any]](
    cls: Callable[[int, T], R], address: int, offset: int, data: T
) -> R:
    """
    Create a request for an address of the user, `data` is its quantity or its values.
    """
    try:
        return cls(address - offset, data)
    except IllegalDataAddressException as e:
        if offset == 0:
            raise
        # The user does not know the address in the message, so explain it
        message = (
            f"{e} ({_TABLES[e.fc()]} start at {offset} with this addressing,"
            f" so {address} is sent as {address - offset})"
        )
        raise IllegalDataAddressException(e.fc(), message) from None


class AIOModbusClient:
    """
    A Modbus TCP client, for use as `async with AIOModbusClient(host) as client`.

    Requests can run concurrently, see `max_concurrent`. If the connection was closed,
    the next request opens a new one.

    Args:
        host: Hostname or IP address of the server.
        port: TCP port of the server.
        uid: Default unit ID, every method that sends a request can override it.
        byteorder: Order of the bytes within values, big-endian (">") by default.
        wordorder: Order of the registers within values that take up several, relative
            to `byteorder`. Use "<" for devices that swap words. A specification or
            `Register` can override both.
        addressing: How addresses are numbered, as the name of a convention or as the
            offsets of coils, discrete inputs, holding registers and input registers.
            These are subtracted from every address.
        timeout: Seconds that a request may take, including connecting if needed. Use
            None to wait forever.
        idle_timeout: Seconds without requests after which the connection is closed. Use
            None to keep it open.
        max_concurrent: How many requests the server gets at the same time. Others wait
            for their turn, which does not count towards `timeout`. The default of 1
            works with every device. If yours supports more, a higher number can make
            concurrent requests much faster. Use None for no limit.
    """

    def __init__(
        self,
        host: str,
        port: int = 502,
        *,
        uid: int = 1,
        byteorder: Order = ">",
        wordorder: Order = ">",
        addressing: Addressing = "zero-based",
        timeout: float | None = 10.0,
        idle_timeout: float | None = 300.0,
        max_concurrent: int | None = 1,
    ):
        check_orders(byteorder, wordorder)
        if max_concurrent is not None and max_concurrent < 1:
            raise ValueError("max_concurrent must be at least 1")
        self.host = host
        self.port = port
        self.uid = uid
        self.timeout = timeout
        self.idle_timeout = idle_timeout
        self.max_concurrent = max_concurrent
        self.byteorder: Order = byteorder
        self.wordorder: Order = wordorder
        self.coil_offset, self.di_offset, self.holding_offset, self.input_offset = (
            get_offsets(addressing)
        )

        self._connect_lock: asyncio.Lock = asyncio.Lock()
        self._connection: Connection | None = None
        # Replaced ones, that may still have requests in progress
        self._retired: set[Connection] = set()
        self._limit: asyncio.Semaphore | None = None
        if max_concurrent is not None:
            self._limit = asyncio.Semaphore(max_concurrent)
        self._times_closed = 0

    def is_connected(self) -> bool:
        """Whether there is an open connection to the server."""
        return self._connection is not None and not self._connection.is_closing()

    async def request[R: ModbusResponse](
        self, request: ModbusRequest[R], *, uid: int | None = None
    ) -> R:
        """
        Send a request and return its response. The address of the request is used as
        is, without the offset of `addressing`.

        Raises:
            ModbusException: The server returned an error.
            ServerResponseError: The response does not match the request.
            TimeoutError: The request took longer than `timeout`.
        """
        uid = self.uid if uid is None else uid
        if self._limit is None:
            return await self._request(request, uid)
        times_closed = self._times_closed
        async with self._limit:
            # Otherwise, a request that was still waiting would open a new connection
            if self._times_closed != times_closed:
                raise ConnectionError("Connection is closed")
            return await self._request(request, uid)

    async def _request[R: ModbusResponse](
        self, request: ModbusRequest[R], uid: int
    ) -> R:
        """Send a request, connects first if needed."""
        conn: Connection | None = None
        received = 0
        try:
            async with asyncio.timeout(self.timeout):
                conn = await self._conn()
                received = conn.received
                header, pdu = await conn.request(uid, request.to_bytes())
        except TimeoutError:
            if conn is not None and conn.received == received:
                self._retire(conn)
            raise

        if header.unit_id != uid:
            raise ServerResponseError(
                f"Unit ID mismatch: {header.unit_id} (received) != {uid} (expected)"
            )
        return request.decode_response(pdu)

    async def _read_request[R: ReadBitsResponse | ReadRegistersResponse](
        self,
        r: type[ReadRequest[R]],
        address: int,
        offset: int,
        quantity: int,
        uid: int | None,
    ) -> R:
        request = _create_request(r, address, offset, quantity)
        return await self.request(request, uid=uid)

    async def read_coils(
        self, address: int, quantity: int = 1, *, uid: int | None = None
    ) -> ReadCoilsResponse:
        """Read 1 to 2000 coils (function code 1), see `values` of the response."""
        return await self._read_request(
            ReadCoils, address, self.coil_offset, quantity, uid
        )

    async def read_discrete_inputs(
        self, address: int, quantity: int = 1, *, uid: int | None = None
    ) -> ReadDiscreteInputsResponse:
        """
        Read 1 to 2000 discrete inputs (function code 2), see `values` of the response.
        """
        return await self._read_request(
            ReadDiscreteInputs, address, self.di_offset, quantity, uid
        )

    async def read_holding_registers(
        self, address: int, quantity: int = 1, *, uid: int | None = None
    ) -> ReadHoldingRegistersResponse:
        """
        Read 1 to 125 holding registers (function code 3), as the bytes in `values` of
        the response. Methods such as `read_f32` convert them for you.
        """
        return await self._read_request(
            ReadHoldingRegisters, address, self.holding_offset, quantity, uid
        )

    async def read_input_registers(
        self, address: int, quantity: int = 1, *, uid: int | None = None
    ) -> ReadInputRegistersResponse:
        """
        Read 1 to 125 input registers (function code 4), as the bytes in `values` of the
        response. Use `table="input"` of methods such as `read_f32` to convert them.
        """
        return await self._read_request(
            ReadInputRegisters, address, self.input_offset, quantity, uid
        )

    async def _read_registers(
        self, table: RegisterTable, address: int, quantity: int, uid: int | None
    ) -> bytes:
        if table == "holding":
            return (
                await self.read_holding_registers(address, quantity, uid=uid)
            ).values
        if table == "input":
            return (await self.read_input_registers(address, quantity, uid=uid)).values
        raise ValueError(f"Unknown table: {table!r}")

    async def _read_sequence(
        self,
        address: int,
        dtype: str,
        count: int,
        uid: int | None,
        table: RegisterTable,
    ) -> tuple[Any, ...]:
        """Read `count` values of a struct format character."""
        quantity = count_registers(dtype, count)
        data = await self._read_registers(table, address, quantity, uid)
        return decode(dtype, data, self.byteorder, self.wordorder)

    async def read_bytes(
        self,
        address: int,
        quantity: int = 1,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> bytes:
        """
        Read the bytes of 1 to 125 registers, as they were received: `byteorder` and
        `wordorder` do not apply.
        """
        return await self._read_registers(table, address, quantity, uid)

    async def read_struct(
        self,
        address: int,
        format: str,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[Any, ...]:
        """
        Read values of different types with one request, of at most 125 registers. The
        format has the characters of Python's `struct` module: "2I4xf" is two u32s, 4
        bytes to skip and an f32.

        The byte and word order are those of the client, so do not start the format with
        a character such as ">". Raises a `ValueError` if the format is not a whole
        number of registers, or if a value of 16 bits or more starts halfway one.
        """
        quantity = count_struct_registers(format)
        data = await self._read_registers(table, address, quantity, uid)
        return decode_struct(format, data, self.byteorder, self.wordorder)

    async def read_str(
        self,
        address: int,
        quantity: int = 1,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
        byteorder: Order = ">",
        encoding: str = "utf-8",
        errors: str = "strict",
    ) -> str:
        """
        Read text from 1 to 125 registers, which hold 2 bytes each. Null characters at
        the end are removed, as devices use those to fill unused registers.

        The orders of the client do not apply. Use `byteorder="<"` here if the two bytes
        of each register are swapped, such as "BA" instead of "AB".
        """
        check_orders(byteorder)
        data = await self._read_registers(table, address, quantity, uid)
        if byteorder == "<":
            data = swap_bytes(data)
        return data.decode(encoding, errors).rstrip("\0")

    async def read_bit(
        self, address: int, *, uid: int | None = None, table: BitTable = "coil"
    ) -> bool:
        """Read the value of a coil, or a discrete input with `table="discrete"`."""
        return (await self.read_bits(address, 1, uid=uid, table=table))[0]

    async def read_bits(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: BitTable = "coil",
    ) -> list[bool]:
        """
        Read the values of `count` consecutive coils, or of discrete inputs with
        `table="discrete"`. One request reads at most 2000. For the bits
        inside of registers, use `read_register_bits`.
        """
        if table == "coil":
            return (await self.read_coils(address, count, uid=uid)).values
        if table == "discrete":
            return (await self.read_discrete_inputs(address, count, uid=uid)).values
        raise ValueError(f"Unknown table: {table!r}")

    async def read_register_bits(
        self,
        address: int,
        quantity: int = 1,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> list[bool]:
        """
        Read the bits of 1 to 125 registers, 16 for each. Those of a register start at
        the least significant one, so for a single register `bits[3]` is its bit 3. For
        coils and discrete inputs, use `read_bits`.
        """
        return unpack_registers(
            await self._read_sequence(address, "H", quantity, uid, table)
        )

    async def read_i8s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[int, ...]:
        """
        Read `count` consecutive signed 8-bit integers from registers. Each register
        holds two, so `count` should be even.
        """
        return await self._read_sequence(address, "b", count, uid, table)

    async def read_u8s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[int, ...]:
        """
        Read `count` consecutive unsigned 8-bit integers from registers. Each register
        holds two, so `count` should be even.
        """
        return await self._read_sequence(address, "B", count, uid, table)

    async def read_i16(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> int:
        """Read a signed 16-bit integer from registers."""
        return (await self._read_sequence(address, "h", 1, uid, table))[0]

    async def read_i16s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[int, ...]:
        """Read `count` consecutive signed 16-bit integers from registers."""
        return await self._read_sequence(address, "h", count, uid, table)

    async def read_u16(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> int:
        """Read an unsigned 16-bit integer from registers."""
        return (await self._read_sequence(address, "H", 1, uid, table))[0]

    async def read_u16s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[int, ...]:
        """Read `count` consecutive unsigned 16-bit integers from registers."""
        return await self._read_sequence(address, "H", count, uid, table)

    async def read_i32(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> int:
        """Read a signed 32-bit integer from registers."""
        return (await self._read_sequence(address, "i", 1, uid, table))[0]

    async def read_i32s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[int, ...]:
        """Read `count` consecutive signed 32-bit integers from registers."""
        return await self._read_sequence(address, "i", count, uid, table)

    async def read_u32(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> int:
        """Read an unsigned 32-bit integer from registers."""
        return (await self._read_sequence(address, "I", 1, uid, table))[0]

    async def read_u32s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[int, ...]:
        """Read `count` consecutive unsigned 32-bit integers from registers."""
        return await self._read_sequence(address, "I", count, uid, table)

    async def read_i64(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> int:
        """Read a signed 64-bit integer from registers."""
        return (await self._read_sequence(address, "q", 1, uid, table))[0]

    async def read_i64s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[int, ...]:
        """Read `count` consecutive signed 64-bit integers from registers."""
        return await self._read_sequence(address, "q", count, uid, table)

    async def read_u64(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> int:
        """Read an unsigned 64-bit integer from registers."""
        return (await self._read_sequence(address, "Q", 1, uid, table))[0]

    async def read_u64s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[int, ...]:
        """Read `count` consecutive unsigned 64-bit integers from registers."""
        return await self._read_sequence(address, "Q", count, uid, table)

    async def read_f16(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> float:
        """Read a 16-bit float from registers."""
        return (await self._read_sequence(address, "e", 1, uid, table))[0]

    async def read_f16s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[float, ...]:
        """Read `count` consecutive 16-bit floats from registers."""
        return await self._read_sequence(address, "e", count, uid, table)

    async def read_f32(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> float:
        """Read a 32-bit float from registers."""
        return (await self._read_sequence(address, "f", 1, uid, table))[0]

    async def read_f32s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[float, ...]:
        """Read `count` consecutive 32-bit floats from registers."""
        return await self._read_sequence(address, "f", count, uid, table)

    async def read_f64(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> float:
        """Read a 64-bit float from registers."""
        return (await self._read_sequence(address, "d", 1, uid, table))[0]

    async def read_f64s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[float, ...]:
        """Read `count` consecutive 64-bit floats from registers."""
        return await self._read_sequence(address, "d", count, uid, table)

    async def read_c64(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> complex:
        """Read a 64-bit complex number from registers."""
        return (await self._read_sequence(address, "F", 1, uid, table))[0]

    async def read_c64s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[complex, ...]:
        """Read `count` consecutive 64-bit complex numbers from registers."""
        return await self._read_sequence(address, "F", count, uid, table)

    async def read_c128(
        self, address: int, *, uid: int | None = None, table: RegisterTable = "holding"
    ) -> complex:
        """Read a 128-bit complex number from registers."""
        return (await self._read_sequence(address, "D", 1, uid, table))[0]

    async def read_c128s(
        self,
        address: int,
        count: int,
        *,
        uid: int | None = None,
        table: RegisterTable = "holding",
    ) -> tuple[complex, ...]:
        """Read `count` consecutive 128-bit complex numbers from registers."""
        return await self._read_sequence(address, "D", count, uid, table)

    async def write_single_coil(
        self, address: int, value: bool, *, uid: int | None = None
    ) -> WriteSingleCoilResponse:
        """Write one coil (function code 5)."""
        request = _create_request(WriteSingleCoil, address, self.coil_offset, value)
        return await self.request(request, uid=uid)

    async def write_single_register(
        self, address: int, value: int | float | bytes, *, uid: int | None = None
    ) -> WriteSingleRegisterResponse:
        """
        Write one holding register (function code 6). The value is an integer between
        -32768 and 65535, a float that is stored with 16 bits, or 2 bytes that are sent
        as is.
        """
        if isinstance(value, int):
            if not (-0x8000 <= value <= 0xFFFF):
                raise ValueError("Value must be between -32768 and 65535")
            value = struct.pack(f"{self.byteorder}H", value & 0xFFFF)
        elif isinstance(value, float):
            value = struct.pack(f"{self.byteorder}e", value)

        request = _create_request(
            WriteSingleRegister, address, self.holding_offset, value
        )
        return await self.request(request, uid=uid)

    async def write_multiple_coils(
        self, address: int, values: list[bool], *, uid: int | None = None
    ) -> WriteMultipleCoilsResponse:
        """Write 1 to 1968 coils (function code 15)."""
        request = _create_request(WriteMultipleCoils, address, self.coil_offset, values)
        return await self.request(request, uid=uid)

    async def write_multiple_registers(
        self, address: int, values: bytes, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """
        Write 1 to 123 holding registers (function code 16). The bytes are sent as is,
        so `byteorder` and `wordorder` do not apply.
        """
        request = _create_request(
            WriteMultipleRegisters, address, self.holding_offset, values
        )
        return await self.request(request, uid=uid)

    async def mask_write_register(
        self, address: int, and_mask: int, or_mask: int, *, uid: int | None = None
    ) -> MaskWriteRegisterResponse:
        """
        Change some of the bits of one holding register (function code 22). Bits that
        are 1 in `and_mask` stay the same, the others get the value that they have in
        `or_mask`. `write_register_bits` calculates these masks for you.

        The device does this in one step, so changes by others are not lost. Not every
        device supports it.
        """
        masks: list[int] = []
        for mask in (and_mask, or_mask):
            if not (-0x8000 <= mask <= 0xFFFF):
                raise ValueError("Masks must be between -32768 and 65535")
            data = struct.pack(f"{self.byteorder}H", mask & 0xFFFF)
            masks.append(int.from_bytes(data, "big"))
        request = _create_request(
            lambda address, masks: MaskWriteRegister(address, *masks),
            address,
            self.holding_offset,
            masks,
        )
        return await self.request(request, uid=uid)

    async def write_register_bits(
        self, address: int, bits: Mapping[int, bool], *, uid: int | None = None
    ) -> MaskWriteRegisterResponse:
        """
        Change some of the bits of one holding register, and leave the others as they
        are (function code 22). For example, `{3: True, 7: False}` turns bit 3 on and
        bit 7 off. Bit 0 is the least significant one, as for `read_register_bits`.

        The device does this in one step, so changes by others are not lost. Not every
        device supports it.
        """
        and_mask, or_mask = get_bit_masks(bits)
        return await self.mask_write_register(address, and_mask, or_mask, uid=uid)

    async def _write_sequence(
        self, address: int, dtype: str, values: Sequence[Any], uid: int | None
    ) -> WriteMultipleRegistersResponse:
        """Write values of a struct format character to holding registers."""
        data = encode_sequence(dtype, values, self.byteorder, self.wordorder)
        return await self.write_multiple_registers(address, data, uid=uid)

    async def write_struct(
        self,
        address: int,
        format: str,
        values: Sequence[Any],
        *,
        uid: int | None = None,
    ) -> WriteMultipleRegistersResponse:
        """
        Write values of different types with one request, of at most 123 holding
        registers. See `read_struct` for the format. Bytes that are skipped with "x" are
        written as zeros.
        """
        data = encode_struct(format, values, self.byteorder, self.wordorder)
        return await self.write_multiple_registers(address, data, uid=uid)

    async def write_i8s(
        self, address: int, values: Sequence[int], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """
        Write signed 8-bit integers to holding registers. Each register holds two, so
        there should be an even number of them.
        """
        return await self._write_sequence(address, "b", values, uid)

    async def write_u8s(
        self, address: int, values: Sequence[int], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """
        Write unsigned 8-bit integers to holding registers. Each register holds two, so
        there should be an even number of them.
        """
        return await self._write_sequence(address, "B", values, uid)

    async def write_i16(
        self, address: int, value: int, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write a signed 16-bit integer to holding registers."""
        return await self._write_sequence(address, "h", [value], uid)

    async def write_i16s(
        self, address: int, values: Sequence[int], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive signed 16-bit integers to holding registers."""
        return await self._write_sequence(address, "h", values, uid)

    async def write_i32(
        self, address: int, value: int, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write a signed 32-bit integer to holding registers."""
        return await self._write_sequence(address, "i", [value], uid)

    async def write_i32s(
        self, address: int, values: Sequence[int], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive signed 32-bit integers to holding registers."""
        return await self._write_sequence(address, "i", values, uid)

    async def write_i64(
        self, address: int, value: int, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write a signed 64-bit integer to holding registers."""
        return await self._write_sequence(address, "q", [value], uid)

    async def write_i64s(
        self, address: int, values: Sequence[int], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive signed 64-bit integers to holding registers."""
        return await self._write_sequence(address, "q", values, uid)

    async def write_u16(
        self, address: int, value: int, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write an unsigned 16-bit integer to holding registers."""
        return await self._write_sequence(address, "H", [value], uid)

    async def write_u16s(
        self, address: int, values: Sequence[int], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive unsigned 16-bit integers to holding registers."""
        return await self._write_sequence(address, "H", values, uid)

    async def write_u32(
        self, address: int, value: int, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write an unsigned 32-bit integer to holding registers."""
        return await self._write_sequence(address, "I", [value], uid)

    async def write_u32s(
        self, address: int, values: Sequence[int], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive unsigned 32-bit integers to holding registers."""
        return await self._write_sequence(address, "I", values, uid)

    async def write_u64(
        self, address: int, value: int, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write an unsigned 64-bit integer to holding registers."""
        return await self._write_sequence(address, "Q", [value], uid)

    async def write_u64s(
        self, address: int, values: Sequence[int], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive unsigned 64-bit integers to holding registers."""
        return await self._write_sequence(address, "Q", values, uid)

    async def write_f16(
        self, address: int, value: float, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write a 16-bit float to holding registers."""
        return await self._write_sequence(address, "e", [value], uid)

    async def write_f16s(
        self, address: int, values: Sequence[float], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive 16-bit floats to holding registers."""
        return await self._write_sequence(address, "e", values, uid)

    async def write_f32(
        self, address: int, value: float, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write a 32-bit float to holding registers."""
        return await self._write_sequence(address, "f", [value], uid)

    async def write_f32s(
        self, address: int, values: Sequence[float], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive 32-bit floats to holding registers."""
        return await self._write_sequence(address, "f", values, uid)

    async def write_f64(
        self, address: int, value: float, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write a 64-bit float to holding registers."""
        return await self._write_sequence(address, "d", [value], uid)

    async def write_f64s(
        self, address: int, values: Sequence[float], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive 64-bit floats to holding registers."""
        return await self._write_sequence(address, "d", values, uid)

    async def write_c64(
        self, address: int, value: complex, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write a 64-bit complex number to holding registers."""
        return await self._write_sequence(address, "F", [value], uid)

    async def write_c64s(
        self, address: int, values: Sequence[complex], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive 64-bit complex numbers to holding registers."""
        return await self._write_sequence(address, "F", values, uid)

    async def write_c128(
        self, address: int, value: complex, *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write a 128-bit complex number to holding registers."""
        return await self._write_sequence(address, "D", [value], uid)

    async def write_c128s(
        self, address: int, values: Sequence[complex], *, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        """Write consecutive 128-bit complex numbers to holding registers."""
        return await self._write_sequence(address, "D", values, uid)

    @overload
    async def read[S: Specification](
        self, target: type[S], *, uid: int | None = None, base: int | Base = 0
    ) -> S: ...
    @overload
    async def read[T](
        self, target: Register[T] | Data[T], *, uid: int | None = None
    ) -> T: ...
    @overload
    async def read(self, target: Bit, *, uid: int | None = None) -> bool: ...
    async def read(
        self,
        target: Register[Any] | Data[Any] | Bit | type[Specification],
        *,
        uid: int | None = None,
        base: int | Base = 0,
    ) -> Any:
        """
        Read the value of a definition, such as a `Register` or `Coil`, or all values of
        a specification. For a specification, `base` is added to every address. If it
        takes several requests, up to `max_concurrent` are sent at the same time.
        """
        if isinstance(target, Register | Data | Bit):
            if base != 0:
                raise TypeError("`base` is only supported for specifications")
            return (await self.read_block(target, count=1, uid=uid))[0]

        register_offset, bit_offset = get_base_offsets(base)

        async def read_values(block: Block) -> dict[str, Any]:
            if block.table == "coil" or block.table == "discrete":
                address = bit_offset + block.address
                bits = await self.read_bits(
                    address, block.quantity, uid=uid, table=block.table
                )
                return block.from_raw(block.select_bits(bits))
            data = await self._read_registers(
                block.table, register_offset + block.address, block.quantity, uid
            )
            return block.from_raw(block.decode(data, self.byteorder, self.wordorder))

        blocks = target._read_blocks()
        values: dict[str, Any] = {}
        if self.max_concurrent == 1 or len(blocks) == 1:
            # Not only a shortcut: nothing else is sent after a request that fails
            for block in blocks:
                values |= await read_values(block)
            return target._from_values(values)

        tasks = [asyncio.create_task(read_values(block)) for block in blocks]
        try:
            for part in await asyncio.gather(*tasks):
                values |= part
        finally:
            for task in tasks:  # If one failed, the others are not needed anymore
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return target._from_values(values)

    @overload
    async def read_block[T](
        self, target: Register[T] | Data[T], count: int, *, uid: int | None = None
    ) -> tuple[T, ...]: ...
    @overload
    async def read_block(
        self, target: Bit, count: int, *, uid: int | None = None
    ) -> tuple[bool, ...]: ...
    async def read_block(
        self,
        target: Register[Any] | Data[Any] | Bit,
        count: int,
        *,
        uid: int | None = None,
    ) -> tuple[Any, ...]:
        """Read `count` consecutive values, starting at the address of `target`."""
        if isinstance(target, Bit):
            return tuple(
                await self.read_bits(target.address, count, uid=uid, table=target.table)
            )
        quantity = get_quantity(target, count)
        data = await self._read_registers(target.table, target.address, quantity, uid)
        return decode_values(target, data, self.byteorder, self.wordorder)

    @overload
    async def write(
        self,
        target: Specification,
        *,
        uid: int | None = None,
        base: int | Base = 0,
        only: str | Iterable[str] | None = None,
    ) -> None: ...
    @overload
    async def write[T](
        self,
        target: Register[T] | Data[T],
        value: T | Sequence[T],
        *,
        uid: int | None = None,
    ) -> WriteMultipleRegistersResponse: ...
    @overload
    async def write(
        self, target: Bit, value: bool | Sequence[bool], *, uid: int | None = None
    ) -> WriteMultipleCoilsResponse: ...
    async def write(
        self,
        target: Register[Any] | Data[Any] | Bit | Specification,
        value: Any = _MISSING,
        *,
        uid: int | None = None,
        base: int | Base = 0,
        only: str | Iterable[str] | None = None,
    ) -> WriteMultipleRegistersResponse | WriteMultipleCoilsResponse | None:
        """
        Write one or more consecutive values starting at the address of a definition,
        such as a `Register` or `Coil`, or all values of a specification. For a
        specification, `base` is added to every address, and `only` limits which fields
        are written.
        """
        if isinstance(target, Specification):
            await self._write_specification(target, uid, base, only)
            return None
        if base != 0 or only is not None:
            raise TypeError("`base` and `only` are only supported for specifications")
        if value is _MISSING:
            raise TypeError("Value is missing")

        if target.table in ("input", "discrete"):
            raise ValueError("Input registers and discrete inputs are read-only")
        if isinstance(target, Bit):
            bits = to_raw_values(target, value)
            return await self.write_multiple_coils(target.address, bits, uid=uid)
        data = encode_values(target, value, self.byteorder, self.wordorder)
        return await self.write_multiple_registers(target.address, data, uid=uid)

    async def _write_specification(
        self,
        specification: Specification,
        uid: int | None,
        base: int | Base,
        only: str | Iterable[str] | None,
    ) -> None:
        register_offset, bit_offset = get_base_offsets(base)
        specification._check_lengths()
        blocks = specification._write_blocks(only)
        # Convert everything first, so that nothing is written if a value is invalid
        data: list[Any] = []
        for block in blocks:
            raw: Any = block.to_raw(specification)
            if not block.is_bits:
                raw = block.encode(raw, self.byteorder, self.wordorder)
            data.append(raw)

        for block, values in zip(blocks, data, strict=True):
            if block.is_bits:
                address = bit_offset + block.address
                await self.write_multiple_coils(address, values, uid=uid)
            else:
                address = register_offset + block.address
                await self.write_multiple_registers(address, values, uid=uid)

    async def _conn(self) -> Connection:
        """Get the open connection, or connect if there is none."""
        async with self._connect_lock:
            if self._connection is None or self._connection.is_closing():
                reader, writer = await asyncio.open_connection(self.host, self.port)
                host = f"[{self.host}]" if ":" in self.host else self.host
                self._connection = Connection(
                    reader, writer, self.idle_timeout, f"{host}:{self.port}"
                )
            return self._connection

    def _retire(self, connection: Connection) -> None:
        """
        Let the next request use a new connection, as this one may be dead without the
        operating system knowing it. Requests that are in progress can still finish.
        """
        self._retired = {c for c in self._retired if not c.is_closing()}
        if self._connection is connection:
            self._connection = None
            self._retired.add(connection)
            connection.retire()

    async def connect(self) -> None:
        """Connect to the server, does nothing if already connected."""
        async with asyncio.timeout(self.timeout):
            await self._conn()

    async def close(self) -> None:
        """
        Close the connection. Requests that are in progress, or that wait for their
        turn, fail with a `ConnectionError`.
        """
        self._times_closed += 1
        connection, self._connection = self._connection, None
        retired, self._retired = self._retired, set()
        if connection is not None:
            await connection.close()
        for connection in retired:
            await connection.close()

    async def reconnect(self) -> None:
        """Replace the connection, for example if a device stopped responding."""
        await self.close()
        await self.connect()

    async def __aenter__(self) -> Self:
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()
