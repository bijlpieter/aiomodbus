"""Tests of coils and discrete inputs in definitions and specifications."""

import asyncio
from typing import Annotated, Any

import pytest

from helpers import DictServer

from aiomb import (
    AIOModbusClient,
    AIOModbusServer,
    AIOModbusSpecificationServer,
    Base,
    Coil,
    DiscreteInput,
    Register,
    Specification,
)
from aiomb.exception import (
    IllegalDataAddressException,
    IllegalDataValueException,
    ServerDeviceFailureException,
)
from aiomb.functions import ModbusRequest, ModbusResponse


class Pump(Specification):
    speed: Annotated[float, Register(address=0, gain=10)]
    pressure: float
    enabled: Annotated[bool, Coil(address=0)]
    boost: bool
    overheated: Annotated[bool, DiscreteInput(address=0)]
    blocked: bool


WRITABLE = ["speed", "pressure", "enabled", "boost"]


def make_pump(**changes: Any) -> Pump:
    values: dict[str, Any] = {
        "speed": 12.5,
        "pressure": 1.5,
        "enabled": True,
        "boost": False,
        "overheated": False,
        "blocked": True,
    }
    return Pump(**values | changes)


class RecordingDummy(DictServer):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.requests: list[tuple[int, range]] = []

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        self.requests.append((request.FUNCTION_CODE, request.range()))
        return await super().handle(request, uid)


@pytest.fixture
async def dummy():
    server = RecordingDummy(port=0)
    async with asyncio.timeout(10), server:
        yield server


def connect(server: AIOModbusServer, **kwargs) -> AIOModbusClient:
    return AIOModbusClient("127.0.0.1", server.port, **kwargs)


async def test_single_definitions(dummy):
    async with connect(dummy) as client:
        await client.write(Coil(address=5), True)
        assert dummy.coils == {5: True}
        assert await client.read(Coil(address=5)) is True
        await client.write(Coil(address=6), [False, True])
        assert await client.read_block(Coil(address=5), count=3) == (True, False, True)

        # The dummy server returns True for odd addresses
        assert await client.read(DiscreteInput(address=3)) is True
        with pytest.raises(ValueError, match="read-only"):
            await client.write(DiscreteInput(address=3), True)
        with pytest.raises(ValueError, match="should be a bool"):
            await client.write(Coil(address=0), "off")  # type: ignore


async def test_read_and_write_specification(dummy):
    async with connect(dummy) as client:
        with pytest.raises(ValueError, match="read-only"):
            await client.write(make_pump())
        await client.write(make_pump(), only=WRITABLE)
        assert dummy.requests == [(16, range(2)), (15, range(2))]
        assert dummy.coils == {0: True, 1: False}

        dummy.requests.clear()
        assert await client.read(Pump) == make_pump()
        assert dummy.requests == [(1, range(2)), (2, range(2)), (3, range(2))]

        await client.write(make_pump(boost=True), only="boost")
        assert dummy.coils == {0: True, 1: True}


def test_registers_and_bits():
    assert list(Pump.registers()) == ["speed", "pressure"]
    assert Pump.bits(base=10) == {
        "enabled": Coil(address=10),
        "boost": Coil(address=11),
        "overheated": DiscreteInput(address=10),
        "blocked": DiscreteInput(address=11),
    }


def test_definitions():
    class Unit(Specification, wordorder="<"):
        on: Annotated[bool, Coil(address=1)]
        speed: Annotated[float, Register(address=2, dtype="f32", gain=10, max=50)]
        limit: float
        alarm: Annotated[bool, DiscreteInput(address=3)]
        power: Annotated[float, Register(address=9, table="input")]
        low: Annotated[int, Register(address=0, dtype="u8")]
        high: int

    class Plant(Specification):
        units: Annotated[list[Unit], Base(100, 0)]

    # With everything that fields share
    limit = Register(
        address=1004, dtype="f32", gain=10, max=50, byteorder=None, wordorder="<"
    )
    definitions = Plant.definitions(base=1000)
    # Sorted by table and address, the second unit has the lowest addresses
    tables = (["alarm"], ["on"], ["power"], ["low", "high", "speed", "limit"])
    assert list(definitions) == [
        f"units.{i}.{name}" for names in tables for i in (1, 0) for name in names
    ]
    assert definitions["units.1.limit"] == limit
    assert definitions["units.0.on"] == Coil(address=1101)
    assert definitions["units.1.alarm"] == DiscreteInput(address=1003)
    split = Plant.bits(1000) | Plant.registers(1000)
    assert list(split.items()) == list(definitions.items())


async def test_base_argument(dummy):
    async with connect(dummy) as client:
        await client.write(make_pump(), only=WRITABLE, base=100)
        assert dummy.registers == {100: 125, 101: 15}
        assert dummy.coils == {100: True, 101: False}

        dummy.coils.clear()
        base = Base(200, bits=8)
        await client.write(make_pump(), only=WRITABLE, base=base)
        assert dummy.registers[200] == 125
        assert dummy.coils == {8: True, 9: False}
        assert await client.read(Pump, base=base) == make_pump()

        with pytest.raises(TypeError, match="single address"):
            await client.read(Pump, base=Base(1, 2))
        with pytest.raises(TypeError, match="only supported for specifications"):
            await client.read(Coil(address=0), base=1)  # type: ignore


def get_addresses(specification: type[Specification], name: str) -> list[int]:
    # In the order of the class, unlike `definitions`
    layout = specification.__layout__
    return [item.location.address for item in layout if item.name.endswith(name)]


def test_nested_offsets():
    class Shared(Specification):
        pumps: Annotated[list[Pump], Base(100, 200)]

    assert get_addresses(Shared, "speed") == [100, 200]
    assert get_addresses(Shared, "boost") == [101, 201]

    class Separate(Specification):
        single: Annotated[Pump, Base(50, bits=3)]
        pumps: Annotated[list[Pump], Base(100, 200, bits=(0, 8))]

    assert get_addresses(Separate, "speed") == [50, 100, 200]
    assert get_addresses(Separate, "boost") == [4, 1, 9]
    assert get_addresses(Separate, "blocked") == [4, 1, 9]

    class Outer(Specification):
        inner: Annotated[Separate, Base(1000, bits=100)]

    assert get_addresses(Outer, "speed") == [1050, 1100, 1200]
    assert get_addresses(Outer, "boost") == [104, 101, 109]


def test_nested_count():
    # Pump takes up as many registers as coils, so a count is not ambiguous
    class Count(Specification):
        pumps: Annotated[list[Pump], Base(100, count=2)]

    assert get_addresses(Count, "speed") == [100, 102]
    assert get_addresses(Count, "enabled") == [100, 102]

    class Stride(Specification):
        pumps: Annotated[list[Pump], Base(100, count=2, stride=10)]

    assert get_addresses(Stride, "enabled") == [100, 110]

    class Unequal(Pump):
        extra: Annotated[bool, Coil(address=2)]

    with pytest.raises(TypeError, match="ambiguous"):

        class _A(Specification):
            pumps: Annotated[list[Unequal], Base(100, count=2)]

    class Bits(Specification):
        pumps: Annotated[list[Unequal], Base(100, count=2, bits=0, bit_stride=8)]

    assert get_addresses(Bits, "speed") == [100, 102]
    assert get_addresses(Bits, "enabled") == [0, 8]

    class BitStride(Specification):
        pumps: Annotated[list[Pump], Base(100, count=2, stride=50, bit_stride=4)]

    assert get_addresses(BitStride, "speed") == [100, 150]
    assert get_addresses(BitStride, "enabled") == [100, 104]

    class Consecutive(Specification):
        pumps: Annotated[list[Pump], Base(100, count=2, stride=50, bits=7)]

    assert get_addresses(Consecutive, "enabled") == [7, 9]

    with pytest.raises(TypeError, match="overlap"):

        class _B(Specification):
            pumps: Annotated[list[Pump], Base(100, count=2, bits=0, bit_stride=1)]


def test_invalid_bases():
    with pytest.raises(TypeError, match="as many bits"):
        Base(1, 2, bits=3)
    with pytest.raises(TypeError, match="as many bits"):
        Base(1, count=2, bits=(3, 4))
    with pytest.raises(TypeError, match="bit_stride needs a count"):
        Base(1, bit_stride=2)
    with pytest.raises(ValueError, match="bit_stride must be at least 1"):
        Base(1, count=2, bit_stride=0)


def test_types_should_match():
    with pytest.raises(TypeError, match="should be bool"):

        class _A(Specification):
            a: Annotated[int, Coil(address=0)]

    with pytest.raises(TypeError, match="b: type should be bool"):

        class _B(Specification):
            a: Annotated[bool, Coil(address=0)]
            b: float

    with pytest.raises(TypeError, match="should be annotated with, or follow, a Coil"):

        class _C(Specification):
            a: Annotated[int, Register(address=0)]
            b: bool

    with pytest.raises(TypeError, match="instead of a Coil"):

        class _D(Specification):
            a: Annotated[Pump, Coil(address=0)]

    with pytest.raises(TypeError, match="should come in pairs"):

        class _E(Specification):
            a: Annotated[int, Register(address=0, dtype="u8")]
            b: Annotated[bool, Coil(address=0)]


def test_odd_number_of_bits_is_allowed():
    class Odd(Specification):
        a: Annotated[bool, Coil(address=3)]
        b: Annotated[int, Register(address=0)]

    assert Odd.bits() == {"a": Coil(address=3)}


async def test_max_gap_and_request_limit(dummy):
    class Gap(Specification, max_gap=2):
        a: Annotated[bool, Coil(address=0)]
        b: Annotated[bool, Coil(address=3)]
        c: Annotated[bool, Coil(address=7)]

    class Single(Specification):
        on: Annotated[bool, Coil(address=0)]

    class Many(Specification):
        items: Annotated[list[Single], Base(0, count=1970)]

    async with connect(dummy) as client:
        await client.write(Gap(a=True, b=True, c=True))
        assert dummy.coils.keys() == {0, 3, 7}
        dummy.requests.clear()
        assert await client.read(Gap) == Gap(a=True, b=True, c=True)
        assert dummy.requests == [(1, range(4)), (1, range(7, 8))]

        dummy.requests.clear()
        many = Many(items=[Single(on=i % 3 == 0) for i in range(1970)])
        await client.write(many)
        assert await client.read(Many) == many
        ranges = [range(1968), range(1968, 1970)]
        assert dummy.requests == [(15, r) for r in ranges] + [(1, r) for r in ranges]


class PumpServer(AIOModbusSpecificationServer[Pump]):
    async def on_write(self, changes: dict[str, Any], uid: int) -> None:
        self.changes = changes
        if changes.get("boost"):
            raise IllegalDataValueException(16)


def test_server_with_wrong_addressing():
    with pytest.raises(ValueError, match="not possible with this addressing"):
        PumpServer(make_pump(), addressing="prefix-convention")


async def test_server_round_trip():
    server = PumpServer(make_pump(), port=0)
    async with asyncio.timeout(5), server, connect(server) as client:
        assert await client.read(Pump) == make_pump()

        await client.write(make_pump(enabled=False, speed=1.5), only=WRITABLE)
        assert server.values == make_pump(enabled=False, speed=1.5)

        server.values.overheated = True
        assert await client.read(DiscreteInput(address=0)) is True
        assert (await client.read_coils(1)).values == [False]

        await client.write_single_coil(0, True)
        assert server.changes == {"enabled": True}
        assert server.values.enabled is True


async def test_server_refuses_invalid_requests():
    server = PumpServer(make_pump(), port=0)
    async with asyncio.timeout(5), server, connect(server) as client:
        # Both with function code 5 and 15
        with pytest.raises(IllegalDataValueException):
            await client.write_single_coil(1, True)
        with pytest.raises(IllegalDataValueException):
            await client.write_multiple_coils(0, [False, True])
        with pytest.raises(IllegalDataAddressException):
            await client.write_multiple_coils(0, [False, False, False])
        with pytest.raises(IllegalDataAddressException):
            await client.read_coils(2)
        with pytest.raises(IllegalDataAddressException):
            await client.read_discrete_inputs(1, 2)
        assert server.values == make_pump()

        server.values.enabled = "on"  # type: ignore
        with pytest.raises(ServerDeviceFailureException):
            await client.read_coils(0)

    with pytest.raises(ValueError, match="should be a bool"):
        PumpServer(make_pump(enabled="on"))


async def test_server_addressing_and_gaps():
    class Prefixed(Specification, max_gap=1):
        a: Annotated[bool, Coil(address=1)]
        b: Annotated[bool, Coil(address=3)]
        c: Annotated[bool, DiscreteInput(address=10001)]
        d: Annotated[bool, DiscreteInput(address=10004)]

    values = Prefixed(a=True, b=True, c=True, d=False)
    server = AIOModbusSpecificationServer(
        values, port=0, addressing="prefix-convention"
    )
    async with asyncio.timeout(5), server:
        async with connect(server, addressing="prefix-convention") as client:
            assert await client.read(Prefixed) == values
            assert (await client.read_coils(1, 3)).values == [True, False, True]
            with pytest.raises(IllegalDataAddressException):
                await client.write_multiple_coils(1, [False] * 3)
            with pytest.raises(IllegalDataAddressException):
                await client.read_discrete_inputs(10001, 4)
