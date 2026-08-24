import asyncio
import struct
from collections.abc import Sequence
from contextlib import asynccontextmanager
from typing import Literal

from aiomb.functions import (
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
from aiomb.util import swap_words


class Connection:
    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        reader_task: asyncio.Task,
        max_seq: int = 65535,
        max_concurrent: int = 65535,
    ):
        self.reader = reader
        self.writer = writer
        self.reader_task = reader_task

        self._queue: asyncio.Queue[int] = asyncio.Queue(maxsize=max_seq)
        self._semaphore: asyncio.Semaphore = asyncio.Semaphore(max_concurrent)
        for seq in range(1, max_seq + 1):
            self._queue.put_nowait(seq)

    @asynccontextmanager
    async def get_transaction_id(self):
        async with self._semaphore:
            seq = await self._queue.get()
            try:
                yield seq
            finally:
                self._queue.put_nowait(seq)


class AIOModbusClient:
    _offsets: dict[str, tuple[int, int, int, int]] = {
        "zero-based": (0, 0, 0, 0),
        "one-based": (1, 1, 1, 1),
        "prefix-convention": (1, 10001, 30001, 40001),
    }

    def __init__(
        self,
        host: str,
        port: int = 502,
        uid: int = 1,
        byteorder: Literal["<", ">"] = ">",
        wordorder: Literal["<", ">"] = ">",
        addressing: (
            Literal["zero-based", "one-based", "prefix-convention"]
            | tuple[int, int, int, int]
        ) = "zero-based",
    ):
        self.host = host
        self.port = port
        self.uid = uid
        self.byteorder: Literal["<", ">"] = byteorder
        self.wordorder: Literal["<", ">"] = wordorder
        self.coil_offset, self.di_offset, self.holding_offset, self.input_offset = (
            self._offsets[addressing] if isinstance(addressing, str) else addressing
        )

        self._connect_lock: asyncio.Lock = asyncio.Lock()
        self._connection: Connection | None = None
        self._pending: dict[int, asyncio.Future[tuple[MBAPHeader, bytes]]] = {}

    async def _conn(self) -> Connection:
        if self._connection is None:
            async with self._connect_lock:
                self._connection = await self._get_fresh_connection()
        return self._connection

    async def request[R: ModbusResponse](
        self, request: ModbusRequest[R], uid: int | None = None
    ) -> R:
        conn = await self._conn()
        async with conn.get_transaction_id() as transaction_id:
            data = request.to_bytes()
            uid = self.uid if uid is None else uid
            header = MBAPHeader(
                transaction_id=transaction_id,
                protocol_id=0,
                length=1 + len(data),
                unit_id=uid,
            )

            try:
                future = asyncio.Future[tuple[MBAPHeader, bytes]]()
                self._pending[transaction_id] = future
                await self._send(header.to_bytes() + data)
                mbap, pdu = await future
            except:
                self._pending.pop(transaction_id, None)
                await self.close()
                raise

        if mbap.unit_id != uid:
            raise ValueError(f"Unit ID mismatch: {mbap.unit_id} != {uid}")
        out = request.decode_response(pdu)
        if isinstance(out, ReadRegistersResponse):
            out.byteorder = self.byteorder
            out.wordorder = self.wordorder
        return out

    async def _read_request[R: ReadBitsResponse | ReadRegistersResponse](
        self,
        r: type[ReadRequest[R]],
        address: int,
        quantity: int = 1,
        uid: int | None = None,
    ) -> R:
        request = r(address, quantity)
        return await self.request(request, uid=uid)

    async def read_coils(
        self, address: int, quantity: int = 1, uid: int | None = None
    ) -> ReadCoilsResponse:
        return await self._read_request(
            ReadCoils, address - self.coil_offset, quantity, uid
        )

    async def read_discrete_inputs(
        self, address: int, quantity: int = 1, uid: int | None = None
    ) -> ReadDiscreteInputsResponse:
        return await self._read_request(
            ReadDiscreteInputs, address - self.di_offset, quantity, uid
        )

    async def read_holding_registers(
        self, address: int, quantity: int = 1, uid: int | None = None
    ) -> ReadHoldingRegistersResponse:
        return await self._read_request(
            ReadHoldingRegisters, address - self.holding_offset, quantity, uid
        )

    async def read_input_registers(
        self, address: int, quantity: int = 1, uid: int | None = None
    ) -> ReadInputRegistersResponse:
        return await self._read_request(
            ReadInputRegisters, address - self.input_offset, quantity, uid
        )

    async def write_single_coil(
        self, address: int, value: bool, uid: int | None = None
    ) -> WriteSingleCoilResponse:
        request = WriteSingleCoil(address - self.coil_offset, value)
        return await self.request(request, uid=uid)

    async def write_single_register(
        self, address: int, value: int | float | bytes, uid: int | None = None
    ) -> WriteSingleRegisterResponse:
        if isinstance(value, int):
            if not (-0x8000 <= value <= 0xFFFF):
                raise ValueError("Value must be between -32768 and 65535")
            value = struct.pack(f"{self.byteorder}H", value & 0xFFFF)
        elif isinstance(value, float):
            value = struct.pack(f"{self.byteorder}e", value)

        request = WriteSingleRegister(address - self.holding_offset, value)
        return await self.request(request, uid=uid)

    async def write_single_int(
        self, address: int, value: int, uid: int | None = None
    ) -> WriteSingleRegisterResponse:
        if not (-0x8000 <= value <= 0xFFFF):
            raise ValueError("Value must be between -32768 and 65535")
        register = struct.pack(f"{self.byteorder}H", value & 0xFFFF)
        return await self.write_single_register(address, register, uid=uid)

    async def write_multiple_coils(
        self, address: int, values: list[bool], uid: int | None = None
    ) -> WriteMultipleCoilsResponse:
        request = WriteMultipleCoils(address - self.coil_offset, values)
        return await self.request(request, uid=uid)

    async def write_multiple_registers(
        self, address: int, values: bytes, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        request = WriteMultipleRegisters(address - self.holding_offset, values)
        return await self.request(request, uid=uid)

    async def _write_sequence[T](
        self, address: int, dtype: str, data: T | Sequence[T], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        data = [data] if not isinstance(data, Sequence) else data
        like = f"{self.byteorder}{len(data)}{dtype}"
        values = struct.pack(like, *data)
        values = values if self.wordorder == ">" else swap_words(values, like)
        request = WriteMultipleRegisters(address - self.holding_offset, values)
        return await self.request(request, uid=uid)

    async def write_i8s(
        self, address: int, data: int | Sequence[int], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "b", data, uid=uid)

    async def write_u8s(
        self, address: int, data: int | Sequence[int], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "B", data, uid=uid)

    async def write_i16s(
        self, address: int, data: int | Sequence[int], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "h", data, uid=uid)

    async def write_u16s(
        self, address: int, data: int | Sequence[int], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "H", data, uid=uid)

    async def write_i32s(
        self, address: int, data: int | Sequence[int], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "i", data, uid=uid)

    async def write_u32s(
        self, address: int, data: int | Sequence[int], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "I", data, uid=uid)

    async def write_i64s(
        self, address: int, data: int | Sequence[int], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "q", data, uid=uid)

    async def write_u64s(
        self, address: int, data: int | Sequence[int], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "Q", data, uid=uid)

    async def write_f16s(
        self, address: int, data: float | Sequence[float], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "e", data, uid=uid)

    async def write_f32s(
        self, address: int, data: float | Sequence[float], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "f", data, uid=uid)

    async def write_f64s(
        self, address: int, data: float | Sequence[float], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "d", data, uid=uid)

    async def write_c64s(
        self, address: int, data: complex | Sequence[complex], uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        return await self._write_sequence(address, "F", data, uid=uid)

    async def reconnect(self):
        await self.close()
        await self.connect()

    async def _read_loop(self):
        try:
            while True:
                mbap, pdu = await self._recv_response()
                fut = self._pending.pop(mbap.transaction_id, None)
                if fut is not None and not fut.done():
                    fut.set_result((mbap, pdu))
        except Exception as exc:
            self._fail_all(exc)

    def _fail_all(self, exc: Exception) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()

    async def _get_fresh_connection(self) -> Connection:
        async with self._connect_lock:
            reader, writer = await asyncio.open_connection(self.host, self.port)
            return Connection(reader, writer, asyncio.create_task(self._read_loop()))

    async def connect(self) -> None:
        async with self._connect_lock:
            self._connection = await self._get_fresh_connection()

    async def close(self) -> None:
        if self._connection is None:
            return

        self._fail_all(ConnectionError("Connection is closing"))
        writer = self._connection.writer
        self._connection.reader_task.cancel()
        self._connection = None

        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()

    async def _send(self, data: bytes):
        if not self.is_connected():
            await self.connect()

        try:
            conn = await self._conn()
            conn.writer.write(data)
            await conn.writer.drain()
        except ConnectionError:
            await self.close()
            raise

    async def _recv_response(self) -> tuple[MBAPHeader, bytes]:
        conn = await self._conn()
        mbap_header = await conn.reader.readexactly(MBAPHeader.MBAP_HEADER_SIZE)
        mbap = MBAPHeader.from_bytes(mbap_header)
        pdu = await conn.reader.readexactly(mbap.length - 1)
        return mbap, pdu

    def is_connected(self):
        return self._connection is not None and not self._connection.writer.is_closing()
