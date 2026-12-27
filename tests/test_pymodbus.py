"""
Tests against pymodbus, an independent implementation of Modbus. Otherwise, a mistake
that is in both the client and the server of this library would go unnoticed.
"""

import asyncio
import random
import struct
from typing import Annotated, Any

import pytest

from aiomb import (
    AIOModbusClient,
    AIOModbusDummy,
    AIOModbusSpecificationServer,
    Base,
    Coil,
    DiscreteInput,
    Register,
    Specification,
)
from aiomb.exception import IllegalDataAddressException

pytest.importorskip("pymodbus")

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.server import ModbusTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

HOST = "127.0.0.1"
COUNT = 0x10000
DATATYPE = AsyncModbusTcpClient.DATATYPE


def make_device(count: int = COUNT) -> SimDevice:
    """A device with the same contents as `AIOModbusDummy`."""
    odd = [bool(i & 1) for i in range(count)]
    return SimDevice(
        0,  # Any unit ID
        simdata=(
            [SimData(0, values=[False] * count, datatype=DataType.BITS)],
            [SimData(0, values=odd, datatype=DataType.BITS)],
            [SimData(0, values=[0] * count, datatype=DataType.REGISTERS)],
            [SimData(0, values=list(range(count)), datatype=DataType.REGISTERS)],
        ),
    )


class PymodbusServer:
    def __init__(self, count: int = COUNT):
        self.server = ModbusTcpServer(make_device(count), address=(HOST, 0))

    async def __aenter__(self) -> int:
        await self.server.serve_forever(background=True)
        transport: Any = self.server.transport  # Typed as if it has no sockets
        return transport.sockets[0].getsockname()[1]

    async def __aexit__(self, *args) -> None:
        await self.server.shutdown()


# ------------------------------------------------- Our client, server of pymodbus


async def test_client_all_functions():
    async with (
        asyncio.timeout(10),
        PymodbusServer() as port,
        AIOModbusClient(HOST, port) as client,
    ):
        coils = [i % 3 == 0 for i in range(1968)]
        await client.write_multiple_coils(5, coils)
        assert (await client.read_coils(5, 1968)).values == coils
        assert len((await client.read_coils(0, 2000)).values) == 2000
        await client.write_single_coil(6, True)
        assert (await client.read_coils(5, 3)).values == [True, True, False]
        assert (await client.read_discrete_inputs(1, 3)).values == [True, False, True]

        registers = list(range(1000, 1123))
        await client.write_u16s(10, registers)
        assert await client.read_u16s(10, 123) == tuple(registers)
        assert len((await client.read_holding_registers(0, 125)).values) == 250
        await client.write_single_register(10, 0xABCD)
        assert await client.read_u16(10) == 0xABCD
        assert await client.read_u16(300, table="input") == 300

        await client.write_u16(10, 0x01A1)
        await client.mask_write_register(10, 0xFF77, 0x0008)
        assert await client.read_u16(10) == 0x0129
        await client.write_register_bits(10, {0: False, 15: True})
        assert await client.read_u16(10) == 0x8128

        await client.write_u16(0xFFFF, 5)
        assert await client.read_u16(0xFFFF) == 5


async def test_client_concurrent_requests():
    async with (
        asyncio.timeout(10),
        PymodbusServer() as port,
        AIOModbusClient(HOST, port) as client,
    ):
        values = await asyncio.gather(
            *(client.read_u16(i, table="input") for i in range(200))
        )
        assert values == list(range(200))


async def test_client_error_response():
    async with (
        asyncio.timeout(10),
        PymodbusServer(count=100) as port,
        AIOModbusClient(HOST, port) as client,
    ):
        with pytest.raises(IllegalDataAddressException):
            await client.read_holding_registers(99, 2)
        assert await client.read_u16(99) == 0


VALUES = [
    ("i16", DATATYPE.INT16, -300),
    ("u16", DATATYPE.UINT16, 60000),
    ("i32", DATATYPE.INT32, -70000),
    ("u32", DATATYPE.UINT32, 0xAABBCCDD),
    ("i64", DATATYPE.INT64, -(2**40) - 5),
    ("u64", DATATYPE.UINT64, 0x1122334455667788),
    ("f32", DATATYPE.FLOAT32, 1.5e10),
    ("f64", DATATYPE.FLOAT64, 3.14159),
]


@pytest.mark.parametrize("wordorder, word_order", [(">", "big"), ("<", "little")])
@pytest.mark.parametrize("dtype, datatype, value", VALUES)
async def test_types_and_word_order(wordorder, word_order, dtype, datatype, value):
    server = AIOModbusDummy(port=0)
    async with asyncio.timeout(10), server:
        port = server.port
        async with AIOModbusClient(HOST, port, wordorder=wordorder) as client:
            await getattr(client, f"write_{dtype}")(0, value)
            read = await getattr(client, f"read_{dtype}")(0)
            assert read == pytest.approx(value)
        registers = AsyncModbusTcpClient.convert_to_registers(
            value, datatype, word_order=word_order
        )
        stored = [server.holding[i] for i in range(len(registers))]
        assert stored == registers


class Phase(Specification):
    voltage: Annotated[float, Register(address=0, gain=10)]
    energy: Annotated[float, Register(address=1, dtype="f32")]
    enabled: Annotated[bool, Coil(address=0)]


class Device(Specification):
    phases: Annotated[list[Phase], Base(10, count=2, bits=0, bit_stride=8)]
    count: Annotated[int | None, Register(address=50, dtype="i32", nan=0x80000000)]
    alarm: Annotated[bool, DiscreteInput(address=1)]
    version: Annotated[int, Register(address=7, table="input")]


def make_values() -> Device:
    return Device(
        phases=[
            Phase(voltage=230.5, energy=1.5, enabled=True),
            Phase(voltage=231.5, energy=2.5, enabled=False),
        ],
        count=None,
        alarm=True,
        version=7,
    )


async def test_client_specification():
    async with (
        asyncio.timeout(10),
        PymodbusServer() as port,
        AIOModbusClient(HOST, port) as client,
    ):
        await client.write(make_values(), only=["phases", "count"])
        assert await client.read(Device) == make_values()


# ------------------------------------------------- Our servers, client of pymodbus


async def test_server_all_functions():
    server = AIOModbusDummy(port=0)
    async with asyncio.timeout(10), server:
        client = AsyncModbusTcpClient(HOST, port=server.port)
        assert await client.connect()
        try:
            coils = [i % 3 == 0 for i in range(1968)]
            assert not (await client.write_coils(0, coils)).isError()
            assert (await client.read_coils(0, count=1968)).bits[:1968] == coils
            assert not (await client.write_coil(1, True)).isError()
            assert (await client.read_coils(0, count=3)).bits[:3] == [True, True, False]
            response = await client.read_discrete_inputs(1, count=3)
            assert response.bits[:3] == [True, False, True]

            registers = list(range(1000, 1123))
            assert not (await client.write_registers(0, registers)).isError()
            response = await client.read_holding_registers(0, count=123)
            assert response.registers == registers
            assert not (await client.write_register(0, 0xABCD)).isError()
            assert server.holding[0] == 0xABCD
            response = await client.mask_write_register(
                address=0, and_mask=0x00F2, or_mask=0x0025
            )
            assert not response.isError()
            assert server.holding[0] == 0xABCD & 0x00F2 | 0x0025 & ~0x00F2
            response = await client.read_input_registers(300, count=2)
            assert response.registers == [300, 301]
        finally:
            client.close()


async def test_server_specification():
    server = AIOModbusSpecificationServer(make_values(), port=0)
    async with asyncio.timeout(10), server:
        client = AsyncModbusTcpClient(HOST, port=server.port)
        assert await client.connect()
        try:
            response = await client.read_holding_registers(10, count=6)
            energy = client.convert_from_registers(
                response.registers[4:6], DATATYPE.FLOAT32
            )
            assert (response.registers[0], energy) == (2305, 2.5)
            response = await client.read_holding_registers(50, count=2)
            assert response.registers == [0x8000, 0]

            registers = client.convert_to_registers(-5, DATATYPE.INT32)
            assert not (await client.write_registers(50, registers)).isError()
            assert server.values.count == -5
            assert not (await client.write_coil(8, True)).isError()
            assert server.values.phases[1].enabled is True

            # Part of a value, and an address that is not described
            for response in (
                await client.write_register(50, 1),
                await client.read_holding_registers(60),
            ):
                # Not in the type hints of every version of pymodbus
                assert getattr(response, "exception_code") == 2
        finally:
            client.close()


# ------------------------------------------------- The same requests to both servers


async def exchange(port: int, pdus: list[bytes]) -> list[bytes]:
    reader, writer = await asyncio.open_connection(HOST, port)
    responses = []
    try:
        for i, pdu in enumerate(pdus):
            writer.write(struct.pack(">HHHB", i, 0, len(pdu) + 1, 1) + pdu)
            header = await reader.readexactly(7)
            length = struct.unpack(">H", header[4:6])[0]
            responses.append(header + await reader.readexactly(length - 1))
    finally:
        writer.close()
        await writer.wait_closed()
    return responses


INVALID = [
    "01 0000 0000",  # Quantity too small
    "01 0000 07d1",  # Quantity too large
    "01 ffff 0002",  # Past the last address
    "03 0000 0000",
    "03 0000 007e",
    "03 ffff 0002",
    "05 0003 1234",  # Not a coil value
    "0f 0013 0000 00",
    "0f 0000 07b1 f7" + "00" * 247,
    "0f ffff 0002 01 03",
    "10 0001 0000 00",
    "10 0000 007c f8" + "00" * 248,
    "10 0001 0002 03 000a01",
    "10 ffff 0002 04 00000000",
    "41",  # Unsupported function code
]


def make_random_request(rng: random.Random) -> bytes:
    fc = rng.choice([1, 2, 3, 4, 5, 6, 15, 16, 22])
    address = rng.randrange(300)
    if fc <= 4:
        quantity = rng.randint(1, 2000 if fc <= 2 else 125)
        return struct.pack(">BHH", fc, address, quantity)
    if fc == 5:
        return struct.pack(">BHH", fc, address, rng.choice([0, 0xFF00]))
    if fc == 6:
        return struct.pack(">BHH", fc, address, rng.randrange(0x10000))
    if fc == 22:
        masks = rng.randrange(0x10000), rng.randrange(0x10000)
        return struct.pack(">BHHH", fc, address, *masks)
    if fc == 15:
        quantity = rng.randint(1, 1968)
        bits = rng.getrandbits(quantity).to_bytes((quantity + 7) // 8, "little")
        return struct.pack(">BHHB", fc, address, quantity, len(bits)) + bits
    quantity = rng.randint(1, 123)
    data = rng.randbytes(quantity * 2)
    return struct.pack(">BHHB", fc, address, quantity, len(data)) + data


async def test_server_refuses_wrong_byte_count():
    # Not compared, as pymodbus answers with exception 1 since version 3.17. According
    # to the specification of the protocol, it should be 3.
    async with asyncio.timeout(10), AIOModbusDummy(port=0) as server:
        pdu = bytes.fromhex("0f 0013 000a 01 cd01")
        assert (await exchange(server.port, [pdu]))[0][7:] == b"\x8f\x03"


async def test_servers_respond_identically():
    rng = random.Random(1)
    pdus = [bytes.fromhex(pdu) for pdu in INVALID]
    pdus += [make_random_request(rng) for _ in range(500)]

    server = AIOModbusDummy(port=0)
    async with asyncio.timeout(30), server, PymodbusServer() as port:
        ours = await exchange(server.port, pdus)
        theirs = await exchange(port, pdus)
    for pdu, response, expected in zip(pdus, ours, theirs, strict=True):
        assert response.hex() == expected.hex(), f"Response to {pdu.hex()}"
