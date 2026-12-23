import math
from typing import Any

import pytest

from aiomb import (
    AIOModbusClient,
    AIOModbusMemoryServer,
    Bytes,
    Coil,
    DiscreteInput,
    Register,
    String,
)
from aiomb.exception import (
    IllegalDataAddressException,
    IllegalDataValueException,
    ServerDeviceFailureException,
)
from aiomb.memory import BitMemory, RegisterMemory

TYPES: dict[str, Any] = {
    "i16": -300,
    "u16": 60000,
    "i32": -70000,
    "u32": 0xAABBCCDD,
    "i64": -(2**40),
    "u64": 2**63,
    "f16": 1.5,
    "f32": 21.5,
    "f64": math.pi,
    "c64": 1 + 2j,
    "c128": math.pi + 2j,
}


def connect(server: AIOModbusMemoryServer, **kwargs: Any) -> AIOModbusClient:
    return AIOModbusClient("127.0.0.1", server.port, timeout=5, **kwargs)


@pytest.mark.parametrize("byteorder", ["<", ">"])
@pytest.mark.parametrize("wordorder", ["<", ">"])
async def test_same_types_as_the_client(byteorder, wordorder):
    options: dict[str, Any] = {"byteorder": byteorder, "wordorder": wordorder}
    server = AIOModbusMemoryServer(port=0, **options)
    async with server, connect(server, **options) as client:
        for dtype, value in TYPES.items():
            # What the server writes, read by the client
            getattr(server.input, f"write_{dtype}")(10, value)
            assert await getattr(client, f"read_{dtype}")(10, table="input") == value
            assert getattr(server.input, f"read_{dtype}")(10) == value
            getattr(server.input, f"write_{dtype}s")(10, [value, 0, value])
            read = getattr(client, f"read_{dtype}s")
            assert await read(10, 3, table="input") == (value, 0, value)
            # And the other way around
            await getattr(client, f"write_{dtype}s")(50, [value, value])
            assert getattr(server.holding, f"read_{dtype}s")(50, 2) == (value, value)
            await getattr(client, f"write_{dtype}")(90, value)
            assert getattr(server.holding, f"read_{dtype}")(90) == value
        for dtype, values in {"i8": (-1, 2), "u8": (1, 255)}.items():
            getattr(server.holding, f"write_{dtype}s")(0, values)
            assert await getattr(client, f"read_{dtype}s")(0, 2) == values
            assert getattr(server.holding, f"read_{dtype}s")(0, 2) == values


async def test_definitions():
    setpoint = Register(address=5, gain=10, max=80)
    swapped = Register(address=6, dtype="u32", wordorder="<")
    name = String(address=10, quantity=2, table="input")
    async with AIOModbusMemoryServer(port=0) as server, connect(server) as client:
        server.holding.write(setpoint, 21.5)
        assert server.holding[5] == 215
        assert await client.read(setpoint) == server.holding.read(setpoint) == 21.5
        with pytest.raises(ValueError, match="higher than 80"):
            server.holding.write(setpoint, 90)
        server.holding.write(swapped, [1, 2])
        assert server.holding.read_block(swapped, 2) == (1, 2)
        assert server.holding.read_bytes(6, 2) == b"\0\1\0\0"
        server.input.write(name, "abc")
        assert await client.read(name) == server.input.read(name) == "abc"
        server.holding.write(Bytes(address=0, quantity=1), b"ab")
        assert server.holding.read_bytes(0) == b"ab"
        with pytest.raises(ValueError, match="not in the holding table"):
            server.holding.write(name, "abc")

        server.coils.write(Coil(address=3), [True, True])
        assert (await client.read_coils(2, 4)).values == [False, True, True, False]
        assert server.coils.read(Coil(address=3)) is True
        with pytest.raises(ValueError, match="not in the coil table"):
            server.coils.read(DiscreteInput(address=3))


async def test_bits_and_bytes_are_shared():
    async with AIOModbusMemoryServer(port=0) as server, connect(server) as client:
        server.discrete[1] = True
        assert (await client.read_discrete_inputs(0, 3)).values == [False, True, False]
        await client.write_multiple_coils(8, [True, False, True])
        await client.write_single_coil(9, True)
        assert server.coils[7:12] == [False, True, True, True, False]
        await client.write_single_register(0xFFFF, 258)
        assert bytes(server.holding.data[-2:]) == b"\1\2"
        server.holding.data[0:4] = b"abcd"
        assert await client.read_bytes(0, 2) == b"abcd"


async def test_only_given_ranges_are_available():
    server = AIOModbusMemoryServer(
        port=0, holding=[range(0, 10), range(10, 12), range(20, 30)], coils=range(5)
    )
    async with server, connect(server) as client:
        assert server.holding.ranges == (range(0, 10), range(10, 12), range(20, 30))
        await client.read_u16s(0, 12)  # Spans two ranges
        await client.write_u16(29, 1)
        await client.write_multiple_coils(0, [True] * 5)
        for request in (
            client.read_u16s(11, 2),
            client.read_u16s(9, 12),
            client.write_u16s(19, [1, 2]),
            client.write_single_register(30, 1),
            client.write_multiple_coils(4, [False, False]),
            client.read_coils(5),
            client.read_u16(0, table="input"),
            client.read_discrete_inputs(0),
        ):
            with pytest.raises(IllegalDataAddressException):
                await request
        assert server.holding[20] == 0 and server.coils[4]  # Nothing was written
        server.input[0] = 5  # The server itself can use everything
        assert server.input[0] == 5


async def test_addressing():
    server = AIOModbusMemoryServer(
        port=0, addressing="prefix-convention", holding=range(40001, 40003)
    )
    async with server, connect(server) as client:
        server.holding.write_u16(40002, 7)
        assert await client.read_u16s(0, 2) == (0, 7)
        with pytest.raises(IllegalDataAddressException):
            await client.read_u16(2)
        with pytest.raises(IndexError, match="should be 40001 to 105536"):
            server.holding[2]
        assert server.discrete[10001] is False


class Thermostat(AIOModbusMemoryServer):
    def __init__(self, **kwargs: Any):
        super().__init__(port=0, **kwargs)
        self.calls: list[Any] = []

    async def on_write_registers(self, addresses, new, uid):
        change = (self.holding.read_f32(10), new.read_f32(10))
        self.calls.append((addresses, change, uid))
        if new.read_f32(10) > 80:
            raise IllegalDataValueException()
        new[12] = 5  # Ignored

    async def on_write_coils(self, addresses, new, uid):
        self.calls.append((addresses, self.coils[3], new[3], uid))
        if uid == 9:
            raise IllegalDataAddressException()


async def test_on_write():
    async with Thermostat() as server, connect(server) as client:
        await client.write_f32(10, 21.5)
        with pytest.raises(IllegalDataValueException, match="function code 16"):
            await client.write_f32(10, 90.0, uid=2)
        assert server.holding.read_f32(10) == 21.5 and server.holding[12] == 0
        await client.write_single_coil(3, True)
        with pytest.raises(IllegalDataAddressException, match="function code 15"):
            await client.write_multiple_coils(2, [False, False], uid=9)
        assert server.coils[2:4] == [False, True]
    assert server.calls == [
        (range(10, 12), (0, 21.5), 1),
        (range(10, 12), (21.5, 90), 2),
        (range(3, 4), False, True, 1),
        (range(2, 4), True, False, 9),
    ]


async def test_on_write_uses_the_addressing():
    async with Thermostat(addressing=(1, 1, 1, 1)) as server, connect(server) as client:
        await client.write_u16(0, 5)
        await client.write_single_coil(0, True)
    assert [call[0] for call in server.calls] == [range(1, 2), range(1, 2)]


async def test_error_in_on_write_stores_nothing():
    class Broken(AIOModbusMemoryServer):
        async def on_write_registers(self, addresses, new, uid):
            raise RuntimeError("bug")

    async with Broken(port=0) as server, connect(server) as client:
        with pytest.raises(ServerDeviceFailureException):
            await client.write_u16(0, 5)
        assert server.holding[0] == 0


def test_the_size_is_fixed():
    registers, bits = RegisterMemory(), BitMemory()
    with pytest.raises(ValueError):
        registers.data[0:4] = b"abc"
    with pytest.raises(ValueError, match="even number"):
        registers.write_bytes(0, b"abc")
    with pytest.raises(ValueError, match="Got 1 values for 2 addresses"):
        bits[0:2] = [True]
    with pytest.raises(ValueError, match="step"):
        bits[0:4:2] = [True, True]
    bits[:] = [True] * 65536
    assert bits[65535] and bits[5:3] == []


@pytest.mark.parametrize("address", [-1, 65535])
def test_addresses_out_of_range(address):
    with pytest.raises(IndexError, match="should be 0 to 65535"):
        RegisterMemory().read_u32(address)
    with pytest.raises(IndexError):
        RegisterMemory().write_u32(address, 1)
    with pytest.raises(IndexError):
        BitMemory()[address : address + 2]


@pytest.mark.parametrize(
    "ranges, error",
    [
        (range(-1, 5), IndexError),
        (range(65530, 65537), IndexError),
        (range(0, 10, 2), TypeError),
        ([5], TypeError),
    ],
)
def test_invalid_ranges(ranges, error):
    with pytest.raises(error):
        RegisterMemory(ranges)


def test_invalid_counts():
    memory = RegisterMemory()
    with pytest.raises(ValueError, match="at least 1"):
        memory.read_u16s(0, 0)
    with pytest.raises(ValueError, match="even numbers"):
        memory.read_u8s(0, 3)
