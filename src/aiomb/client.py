import asyncio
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


class AIOModbusClient:
    def __init__(
        self,
        host: str,
        port: int = 502,
        uid: int = 1,
        byteorder: Literal["<", ">"] = ">",
        wordorder: Literal["<", ">"] = ">",
    ):
        self.host = host
        self.port = port
        self.uid = uid
        self.byteorder: Literal["<", ">"] = byteorder
        self.wordorder: Literal["<", ">"] = wordorder
        self.transaction_id = 0

        self._reader = None
        self._writer = None
        self._connected = False
        self._lock = asyncio.Lock()

    async def request[R: ModbusResponse](
        self, request: ModbusRequest[R], uid: int | None = None
    ) -> R:
        uid = self.uid if uid is None else uid
        self.transaction_id = (self.transaction_id + 1) % 0x10000
        data = request.to_bytes()
        header = MBAPHeader(
            transaction_id=self.transaction_id,
            protocol_id=0,
            length=1 + len(data),
            unit_id=uid,
        )

        try:
            async with self._lock:
                await self.send(header.to_bytes() + data)
                mbap, pdu = await self.recv_response()
        except:
            await self.close()
            raise

        if mbap.transaction_id != self.transaction_id:
            raise ValueError(
                f"Transaction ID mismatch: {mbap.transaction_id} != {self.transaction_id}"
            )
        if mbap.unit_id != uid:
            raise ValueError(f"Unit ID mismatch: {mbap.unit_id} != {uid}")
        out = request.decode_response(pdu)
        if isinstance(out, ReadRegistersResponse):
            out.byteorder = self.byteorder
            out.wordorder = self.wordorder
        return out

    async def read_request[R: ReadBitsResponse | ReadRegistersResponse](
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
        return await self.read_request(ReadCoils, address, quantity, uid)

    async def read_discrete_inputs(
        self, address: int, quantity: int = 1, uid: int | None = None
    ) -> ReadDiscreteInputsResponse:
        return await self.read_request(ReadDiscreteInputs, address, quantity, uid)

    async def read_holding_registers(
        self, address: int, quantity: int = 1, uid: int | None = None
    ) -> ReadHoldingRegistersResponse:
        return await self.read_request(ReadHoldingRegisters, address, quantity, uid)

    async def read_input_registers(
        self, address: int, quantity: int = 1, uid: int | None = None
    ) -> ReadInputRegistersResponse:
        return await self.read_request(ReadInputRegisters, address, quantity, uid)

    async def write_single_coil(
        self, address: int, value: bool, uid: int | None = None
    ) -> WriteSingleCoilResponse:
        request = WriteSingleCoil(address, value)
        return await self.request(request, uid=uid)

    async def write_single_register(
        self, address: int, value: bytes, uid: int | None = None
    ) -> WriteSingleRegisterResponse:
        request = WriteSingleRegister(address, value)
        return await self.request(request, uid=uid)

    async def write_multiple_coils(
        self, address: int, values: list[bool], uid: int | None = None
    ) -> WriteMultipleCoilsResponse:
        request = WriteMultipleCoils(address, values)
        return await self.request(request, uid=uid)

    async def write_multiple_registers(
        self, address: int, values: bytes, uid: int | None = None
    ) -> WriteMultipleRegistersResponse:
        request = WriteMultipleRegisters(address, values)
        return await self.request(request, uid=uid)

    async def reconnect(self):
        await self.close()
        await self.connect()

    async def connect(self):
        if self._connected:
            return

        self._reader, self._writer = await asyncio.open_connection(self.host, self.port)
        self._connected = True

    async def close(self):
        if not self._connected:
            return

        writer = self._writer
        self._reader = None
        self._writer = None
        self._connected = False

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

    @property
    def reader(self) -> asyncio.StreamReader:
        if not self._connected or not self._reader:
            raise RuntimeError("Client not connected")
        return self._reader

    @property
    def writer(self) -> asyncio.StreamWriter:
        if not self._connected or not self._writer:
            raise RuntimeError("Client not connected")
        return self._writer

    async def send(self, data: bytes):
        if not self.is_connected():
            await self.connect()

        try:
            self.writer.write(data)
            await self.writer.drain()
        except ConnectionError:
            await self.close()
            raise

    async def recv_exactly(self, n: int) -> bytes:
        try:
            return await self.reader.readexactly(n)
        except asyncio.IncompleteReadError, ConnectionError:
            await self.close()
            raise

    async def recv_response(self) -> tuple[MBAPHeader, bytes]:
        mbap_header = await self.reader.readexactly(MBAPHeader.MBAP_HEADER_SIZE)
        mbap = MBAPHeader.from_bytes(mbap_header)
        pdu = await self.reader.readexactly(mbap.length - 1)
        return mbap, pdu

    def is_connected(self):
        return (
            self._connected
            and self._writer is not None
            and not self._writer.is_closing()
        )
