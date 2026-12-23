"""Tests of the limits and missing values of registers."""

import asyncio
import math
import struct
from enum import IntEnum
from typing import Annotated, Any

import pytest

from aiomb import (
    AIOModbusClient,
    AIOModbusDummy,
    AIOModbusServer,
    AIOModbusSpecificationServer,
    Base,
    Coil,
    Register,
    Specification,
)
from aiomb.exception import IllegalDataValueException, ServerDeviceFailureException


class Mode(IntEnum):
    OFF = 0
    ON = 4


class Climate(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, min=5, max=80)]
    night_setpoint: float
    mode: Annotated[int, Register(address=2, allowed=Mode)]
    indoor: Annotated[float | None, Register(address=3, gain=10, nan=0xFFFF)]
    outdoor: float | None
    level: Annotated[float, Register(address=5, dtype="f32", min=0.1, max=0.3)]


def make_climate(**changes: Any) -> Climate:
    values: dict[str, Any] = {
        "setpoint": 21.5,
        "night_setpoint": 18,
        "mode": Mode.ON,
        "indoor": None,
        "outdoor": 3.5,
        "level": 0.2,
    }
    return Climate(**values | changes)


def connect(server: AIOModbusServer) -> AIOModbusClient:
    assert server._server is not None
    port = server._server.sockets[0].getsockname()[1]
    return AIOModbusClient("127.0.0.1", port)


@pytest.fixture
async def dummy():
    server = AIOModbusDummy(port=0)
    async with asyncio.timeout(10), server:
        yield server


def is_valid(register: Register[Any], value: Any) -> bool:
    try:
        register.to_raw(value)
    except ValueError:
        return False
    return True


@pytest.mark.parametrize("gain", [1, 10, -10, 0.1, 3])
@pytest.mark.parametrize("offset", [0, -40, 0.7])
def test_limits_are_inclusive(gain, offset):
    register = Register(
        address=0, dtype="i32", gain=gain, offset=offset, min=-20, max=80
    )
    step = 1 / abs(gain)
    # Use values that can be stored exactly
    low = min(
        register.from_raw(r) for r in range(-2000, 2000) if is_valid_raw(register, r)
    )
    high = max(
        register.from_raw(r) for r in range(-2000, 2000) if is_valid_raw(register, r)
    )
    assert -20 - 1e-6 <= low < -20 + step
    assert 80 - step < high <= 80 + 1e-6
    assert is_valid(register, low) and is_valid(register, high)
    assert not is_valid(register, low - step)
    assert not is_valid(register, high + step)


def is_valid_raw(register: Register[Any], raw: int) -> bool:
    try:
        register.check_raw(raw)
    except ValueError:
        return False
    return True


@pytest.mark.parametrize("dtype", ["f16", "f32", "f64"])
def test_float_limits_allow_for_stored_precision(dtype):
    # 0.3 is stored as slightly more in an f32
    register = Register(address=0, dtype=dtype, min=0.1, max=0.3)
    for value in (0.1, 0.2, 0.3):
        raw = register.to_raw(value)
        fmt = f">{register.fmt}"
        register.check_raw(struct.unpack(fmt, struct.pack(fmt, raw))[0])
    for value in (0.09, 0.31, math.nan, math.inf):
        assert not is_valid(register, value)

    allowed = Register(address=0, dtype=dtype, allowed=[0.1, 0.3])
    assert is_valid(allowed, 0.3)
    assert not is_valid(allowed, 0.2)


def test_limits_of_large_integers_are_exact():
    register = Register(address=0, dtype="u64", max=2**64 - 2)
    assert is_valid(register, 2**64 - 2)
    assert not is_valid(register, 2**64 - 1)


def test_allowed():
    register = Register(address=0, gain=10, allowed=[0.3, 1])
    assert is_valid(register, 0.1 + 0.2)
    assert is_valid(register, 1)
    assert not is_valid(register, 0.5)
    assert is_valid(Register(address=0, dtype="c64", allowed=[1j]), 1j)
    assert not is_valid(Register(address=0, dtype="c64", allowed=[1j]), 2j)


@pytest.mark.parametrize(
    "dtype, nan, raw",
    [
        ("u16", 0xFFFF, 0xFFFF),
        ("i16", 0x8000, -0x8000),
        ("i16", -0x8000, -0x8000),
        ("i16", 0x7FFF, 0x7FFF),
        ("i16", 0xFFFF, -1),
        ("i32", 0x80000000, -0x80000000),
        ("u64", 2**64 - 1, 2**64 - 1),
        ("i64", 2**63, -(2**63)),
        ("f32", -9999.9, struct.unpack(">f", struct.pack(">f", -9999.9))[0]),
    ],
)
def test_nan(dtype, nan, raw):
    register = Register(address=0, dtype=dtype, gain=10, nan=nan, min=-5, max=50)
    assert register.nan == raw
    assert register.to_raw(None) == raw
    assert register.from_raw(raw) is None
    assert register.from_raw(0) == 0
    register.check_raw(raw)  # Limits do not apply
    assert register == Register(
        address=0, dtype=dtype, gain=10, nan=nan, min=-5, max=50
    )


def test_float_nan():
    register = Register(address=0, dtype="f32", nan=math.nan)
    assert math.isnan(register.to_raw(None))
    assert register.from_raw(float("nan")) is None
    assert register.from_raw(1.5) == 1.5


def test_value_that_is_stored_as_nan():
    register = Register(address=0, gain=10, nan=0xFFFF)
    with pytest.raises(ValueError, match="use None"):
        register.to_raw(6553.5)
    with pytest.raises(ValueError, match="cannot be None"):
        Register(address=0).to_raw(None)  # type: ignore


@pytest.mark.parametrize(
    "kwargs",
    [
        {"min": 2, "max": 1},
        {"allowed": []},
        {"nan": 0x10000},
        {"nan": -1},
        {"nan": 1.5},
        {"dtype": "i16", "nan": 0x10000},
        {"dtype": "c64", "nan": 0},
        {"dtype": "c64", "min": 0},
        {"dtype": "f32", "nan": 1e300},
    ],
)
def test_invalid_definitions(kwargs):
    with pytest.raises(ValueError):
        Register(address=0, **kwargs)


async def test_client(dummy):
    setpoint = Register(address=0, gain=10, max=80)
    outdoor = Register(address=1, dtype="i16", gain=10, nan=0x8000)
    async with connect(dummy) as client:
        with pytest.raises(ValueError, match="higher than 80"):
            await client.write(setpoint, 90)
        with pytest.raises(TypeError, match="missing"):
            await client.write(outdoor)  # type: ignore
        assert dummy.registers == {}

        await client.write(outdoor, None)
        assert dummy.registers == {1: 0x8000}
        assert await client.read(outdoor) is None
        await client.write(outdoor, [None, -1.5])
        assert await client.read_block(outdoor, count=2) == (None, -1.5)

        # Limits are not checked when reading
        dummy.registers[0] = 900
        assert await client.read(setpoint) == 90


async def test_specification(dummy):
    async with connect(dummy) as client:
        await client.write(make_climate())
        assert dummy.registers[3] == 0xFFFF
        climate = await client.read(Climate)
        assert climate == make_climate(level=climate.level)
        assert climate.level == pytest.approx(0.2)

        dummy.registers.clear()
        for changes in (
            {"night_setpoint": 4.9},
            {"mode": 2},
            {"setpoint": None},
            {"outdoor": 6553.5},
        ):
            with pytest.raises(ValueError, match=next(iter(changes))):
                await client.write(make_climate(**changes))
        assert dummy.registers == {}

        # Fields that are not written are not checked
        await client.write(make_climate(mode=2), only="setpoint")
        assert dummy.registers == {0: 215}


def test_validate():
    class House(Specification):
        rooms: Annotated[list[Climate], Base(0, 100)]
        counter: Annotated[int, Register(address=200)]
        small: Annotated[float, Register(address=201, dtype="f16")]

    House(rooms=[make_climate(), make_climate()], counter=0, small=0).validate()
    house = House(
        rooms=[make_climate(), make_climate(setpoint=90, mode=2)],
        counter=70000,
        small=1e9,
    )
    with pytest.raises(ValueError) as error:
        house.validate()
    message = str(error.value)
    assert message.startswith("Invalid House: ")
    for part in (
        "rooms.1.setpoint: Value 90.0 is higher than 80",
        "rooms.1.mode: Value 2 is not one of",
        "counter: ",
        "small: ",
    ):
        assert part in message
    assert "rooms.0" not in message


async def test_server():
    server = AIOModbusSpecificationServer(make_climate(), port=0)
    async with asyncio.timeout(5), server, connect(server) as client:
        assert (await client.read(Climate)).indoor is None

        for address, raw in ((0, 801), (0, 49), (2, 1)):
            with pytest.raises(IllegalDataValueException):
                await client.write_single_register(address, raw)
        with pytest.raises(IllegalDataValueException):
            await client.write_u16s(0, [200, 801])
        with pytest.raises(IllegalDataValueException):
            await client.write_f32s(5, math.nan)
        assert server.values == make_climate()

        # The limits themselves are allowed, also if a float is not stored exactly
        limits = make_climate(setpoint=80, night_setpoint=5, level=0.3, indoor=1.5)
        await client.write(limits)
        assert server.values.setpoint == 80
        assert server.values.level == pytest.approx(0.3)
        assert await client.read(Climate) == server.values
        await client.write(make_climate(), only=["indoor"])
        assert server.values.indoor is None

        server.values.setpoint = 90
        with pytest.raises(ServerDeviceFailureException):
            await client.read(Climate)

    with pytest.raises(ValueError, match="setpoint: Value 90.0 is higher than 80"):
        AIOModbusSpecificationServer(make_climate(setpoint=90))


async def test_optional_integers_and_floats(dummy):
    class Sensors(Specification):
        count: Annotated[int | None, Register(address=0, nan=0xFFFF)]
        errors: int | None
        temperature: Annotated[float | None, Register(address=2, gain=10, nan=0xFFFF)]
        humidity: float | None

    async with connect(dummy) as client:
        dummy.registers = {0: 0xFFFF, 1: 0xFFFE, 2: 0xFFFF, 3: 0}
        sensors = await client.read(Sensors)
        assert sensors == Sensors(
            count=None, errors=0xFFFE, temperature=None, humidity=0
        )
        assert isinstance(sensors.errors, int)

        await client.write(
            Sensors(count=0, errors=None, temperature=1.5, humidity=None)
        )
        assert dummy.registers == {0: 0, 1: 0xFFFF, 2: 15, 3: 0xFFFF}


def test_optional_types():
    class Other(Specification):
        a: Annotated[int, Register(address=0, nan=1)] | None

    assert Other.registers()["a"].nan == 1

    with pytest.raises(TypeError, match=r"b: type should be float \| None"):

        class _A(Specification):
            a: Annotated[float | None, Register(address=0, nan=0xFFFF)]
            b: float

    with pytest.raises(TypeError, match="only be None if its Register has a nan"):

        class _B(Specification):
            a: Annotated[float | None, Register(address=0)]

    with pytest.raises(TypeError, match="only be None if its Register has a nan"):

        class _C(Specification):
            a: Annotated[bool | None, Coil(address=0)]

    with pytest.raises(TypeError, match="nested specification cannot be None"):

        class _D(Specification):
            a: Climate | None

    with pytest.raises(TypeError, match="should be int, float, complex or a Spec"):

        class _E(Specification):
            a: Annotated[int | str | None, Register(address=0, nan=1)]
