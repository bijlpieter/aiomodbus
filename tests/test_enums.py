import asyncio
from enum import Enum, Flag, IntEnum, IntFlag, StrEnum
from typing import Annotated, Any

import pytest

from aiomb import (
    AIOModbusClient,
    AIOModbusDummy,
    AIOModbusServer,
    AIOModbusSpecificationServer,
    Coil,
    Register,
    Specification,
)
from aiomb.exception import IllegalDataValueException


class Mode(Enum):
    OFF = 0
    HEATING = 1
    COOLING = 4


class Level(IntEnum):
    LOW = -1
    HIGH = 1


class Alarm(Flag):
    HOT = 1
    LEAK = 4


class Loose(IntFlag):
    A = 1


class WithUnknown(Enum):
    ON = 1
    UNKNOWN = 0xFFFE

    @classmethod
    def _missing_(cls, value: object) -> WithUnknown:
        return cls.UNKNOWN


class Unit(Specification):
    mode: Annotated[Mode, Register(address=0)]
    previous_mode: Mode
    count: int  # Shares the register settings, but not the enum
    alarms: Alarm
    level: Annotated[Level | None, Register(address=4, dtype="i16", nan=0x8000)]


def make_unit(**changes: Any) -> Unit:
    values: dict[str, Any] = {
        "mode": Mode.COOLING,
        "previous_mode": Mode.OFF,
        "count": 7,
        "alarms": Alarm.HOT | Alarm.LEAK,
        "level": Level.LOW,
    }
    return Unit(**values | changes)


def connect(server: AIOModbusServer) -> AIOModbusClient:
    assert server._server is not None
    port = server._server.sockets[0].getsockname()[1]
    return AIOModbusClient("127.0.0.1", port)


@pytest.fixture
async def dummy():
    server = AIOModbusDummy(port=0)
    async with asyncio.timeout(10), server:
        yield server


async def test_round_trip(dummy):
    async with connect(dummy) as client:
        await client.write(make_unit())
        assert dummy.registers == {0: 4, 1: 0, 2: 7, 3: 5, 4: 0xFFFF}
        unit = await client.read(Unit)
        assert unit == make_unit()
        assert unit.mode is Mode.COOLING
        assert type(unit.count) is int

        await client.write(make_unit(level=None, alarms=Alarm(0)))
        assert await client.read(Unit) == make_unit(level=None, alarms=Alarm(0))


async def test_single_register(dummy):
    register = Register(address=0, enum=Mode)
    async with connect(dummy) as client:
        await client.write(register, [Mode.HEATING, Mode.COOLING])
        assert await client.read_block(register, count=2) == (
            Mode.HEATING,
            Mode.COOLING,
        )
        assert Unit.registers()["mode"] == register


async def test_unknown_values(dummy):
    dummy.registers = {0: 3, 3: 2}
    async with connect(dummy) as client:
        unit = await client.read(Unit)
        assert (unit.mode, unit.previous_mode, unit.alarms) == (3, Mode.OFF, 2)

        with pytest.raises(ValueError, match="mode: Value 3 is not a valid Mode"):
            await client.write(unit)
        with pytest.raises(ValueError) as error:
            unit.validate()
        assert "alarms: Value 2 is not a valid Alarm" in str(error.value)


def test_accepted_values():
    register = Register(address=0, enum=Mode)
    assert register.to_raw(Mode.COOLING) == 4
    assert register.to_raw(4) == 4  # type: ignore
    with pytest.raises(ValueError, match="not a valid Mode"):
        register.to_raw(2)  # type: ignore
    with pytest.raises(ValueError, match="is not a Mode"):
        register.to_raw(Level.HIGH)  # type: ignore

    # An IntFlag accepts unknown bits by default
    assert Register(address=0, enum=Loose).from_raw(6) == Loose(6)
    assert Register(address=0, enum=Loose).to_raw(Loose(6)) == 6


def test_missing_hook():
    register = Register(address=0, enum=WithUnknown)
    assert register.from_raw(5) is WithUnknown.UNKNOWN
    register.check_raw(1)
    with pytest.raises(ValueError, match="not a valid"):
        register.check_raw(5)


def test_allowed_members():
    for register in (
        Register(address=0, enum=Mode, allowed=[Mode.OFF, Mode.HEATING]),
        Register(address=0, allowed=[0, 1]),
    ):
        assert register.to_raw(Mode.HEATING) == 1  # type: ignore
        with pytest.raises(ValueError, match="is not one of"):
            register.to_raw(Mode.COOLING)  # type: ignore


async def test_server():
    server = AIOModbusSpecificationServer(make_unit(), port=0)
    async with asyncio.timeout(5), server, connect(server) as client:
        await client.write_single_register(0, 1)
        assert server.values.mode is Mode.HEATING
        for address, value in ((0, 2), (3, 2), (4, 0)):
            with pytest.raises(IllegalDataValueException):
                await client.write_single_register(address, value)
        assert server.values == make_unit(mode=Mode.HEATING)


def test_invalid_definitions():
    class Text(StrEnum):
        A = "a"

    class Large(Enum):
        A = 0x10000

    for kwargs in (
        {"enum": Text},
        {"enum": Large},
        {"enum": Mode, "gain": 10},
        {"enum": Mode, "dtype": "f32"},
    ):
        with pytest.raises(ValueError):
            Register(address=0, **kwargs)  # type: ignore

    with pytest.raises(TypeError, match="b: Large.A has value 65536"):

        class _A(Specification):
            a: Annotated[int, Register(address=0)]
            b: Large

    with pytest.raises(TypeError, match="needs an integer dtype"):

        class _B(Specification):
            a: Annotated[Mode, Register(address=0, gain=10)]

    with pytest.raises(TypeError, match="does not match the enum"):

        class _C(Specification):
            a: Annotated[Mode, Register(address=0, enum=Level, dtype="i16")]

    with pytest.raises(TypeError, match="should be bool"):

        class _D(Specification):
            a: Annotated[Mode, Coil(address=0)]

    with pytest.raises(TypeError, match=r"should be Mode \| None"):

        class _E(Specification):
            a: Annotated[Mode, Register(address=0, nan=9)]
