import asyncio
import struct

import pytest

from aiomb import AIOModbusClient, AIOModbusDummy, Register


@pytest.fixture
async def server():
    server = AIOModbusDummy(port=0)
    async with asyncio.timeout(10), server:
        yield server


def connect(server: AIOModbusDummy, **kwargs) -> AIOModbusClient:
    assert server._server is not None
    port = server._server.sockets[0].getsockname()[1]
    return AIOModbusClient("127.0.0.1", port, **kwargs)


async def test_scaled_value_is_stored_as_integer(server):
    voltage = Register(address=100, gain=100)
    async with connect(server) as client:
        await client.write(voltage, 230.56)
        assert server.registers == {100: 23056}
        assert await client.read(voltage) == 230.56


async def test_block_of_values(server):
    voltage = Register(address=100, gain=100)
    values = (230.56, 231.02, 229.87)
    async with connect(server) as client:
        await client.write(voltage, values)
        assert server.registers == {100: 23056, 101: 23102, 102: 22987}
        assert await client.read_block(voltage, count=3) == values


@pytest.mark.parametrize("byteorder", ["<", ">"])
@pytest.mark.parametrize("wordorder", ["<", ">"])
@pytest.mark.parametrize(
    "dtype, values",
    [
        ("i8", (-1.5, 2.5)),
        ("u8", (1.5, 2.5)),
        ("i16", (-300.5, 2.5)),
        ("u16", (300.5, 2.5)),
        ("i32", (-70000.5, 2.5)),
        ("u32", (70000.5, 2.5)),
        ("i64", (-(2.0**40), 2.5)),
        ("u64", (2.0**40, 2.5)),
        ("f16", (-1.5, 2.5)),
        ("f32", (-1.5, 2.5)),
        ("f64", (-1.5, 2.5)),
        ("c64", (1.5 + 2j, -2.5j)),
        ("c128", (1.5 + 2j, -2.5j)),
    ],
)
async def test_all_dtypes_round_trip(server, byteorder, wordorder, dtype, values):
    register = Register(address=10, dtype=dtype, gain=10, offset=-1)
    async with connect(server, byteorder=byteorder, wordorder=wordorder) as client:
        await client.write(register, values)
        assert await client.read_block(register, count=2) == values
        if dtype not in ("i8", "u8"):
            await client.write(register, values[1])
            assert await client.read(register) == values[1]


async def test_offset(server):
    temperature = Register(address=0, gain=10, offset=-40)
    async with connect(server) as client:
        await client.write(temperature, -12.5)
        assert server.registers == {0: 275}
        assert await client.read(temperature) == -12.5


async def test_input_registers(server):
    # The dummy server returns the address as the value of an input register
    register = Register(address=30124, gain=10, table="input")
    async with connect(server, addressing="prefix-convention") as client:
        assert await client.read(register) == 12.3
        with pytest.raises(ValueError, match="read-only"):
            await client.write(register, 1)


async def test_unscaled_integers_are_exact(server):
    counter = Register(address=0, dtype="u64")
    async with connect(server) as client:
        await client.write(counter, 2**64 - 1)
        value = await client.read(counter)
        assert value == 2**64 - 1
        assert isinstance(value, int)


async def test_8_bit_values_need_an_even_count(server):
    register = Register(address=0, dtype="u8")
    async with connect(server) as client:
        with pytest.raises(ValueError, match="even numbers"):
            await client.read(register)
        with pytest.raises(ValueError, match="even numbers"):
            await client.write(register, [1, 2, 3])


async def test_value_out_of_range(server):
    async with connect(server) as client:
        with pytest.raises(struct.error):
            await client.write(Register(address=0, gain=100), 655.36)
        with pytest.raises(OverflowError):
            await client.write(Register(address=0, dtype="f32"), 1e300)
    assert server.registers == {}


def test_integers_are_rounded_not_truncated():
    assert Register(address=0, gain=100).to_raw(0.29) == 29  # 0.29 * 100 < 29


@pytest.mark.parametrize("kwargs", [{"dtype": "u15"}, {"table": "coils"}, {"gain": 0}])
def test_invalid_definitions(kwargs):
    with pytest.raises(ValueError):
        Register(address=0, **kwargs)
