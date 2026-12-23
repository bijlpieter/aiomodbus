import asyncio
from typing import Annotated, Any

import pytest

from aiomb import (
    AIOModbusClient,
    AIOModbusSpecificationServer,
    Base,
    Register,
    Specification,
)
from aiomb.exception import (
    IllegalDataAddressException,
    IllegalDataValueException,
    ServerDeviceFailureException,
)


class Phase(Specification):
    voltage: Annotated[float, Register(address=0, gain=10)]
    energy: Annotated[float, Register(address=1, dtype="f32")]


class Device(Specification):
    phases: Annotated[list[Phase], Base(0, count=2)]
    high: Annotated[int, Register(address=6, dtype="u8")]
    low: int
    counter: Annotated[int, Register(address=20, dtype="u64")]
    temperature: Annotated[float, Register(address=0, gain=10, table="input")]


HOLDING = ["phases", "high", "low", "counter"]


def make_device(start: int = 0) -> Device:
    return Device(
        phases=[
            Phase(voltage=start + 230.5, energy=start + 1.5),
            Phase(voltage=start + 231.5, energy=start + 2.5),
        ],
        high=start + 1,
        low=start + 2,
        counter=2**64 - 1 - start,
        temperature=start + 20.5,
    )


class Server(AIOModbusSpecificationServer[Device]):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, port=0, **kwargs)
        self.changes: list[dict[str, Any]] = []

    async def on_write(self, changes: dict[str, Any], uid: int) -> None:
        self.changes.append(changes)
        if changes.get("phases.0.voltage", 0) > 1000:
            raise IllegalDataValueException(16)


@pytest.fixture
async def server():
    server = Server(make_device())
    async with asyncio.timeout(10), server:
        yield server


def connect(server: AIOModbusSpecificationServer, **kwargs) -> AIOModbusClient:
    assert server._server is not None
    port = server._server.sockets[0].getsockname()[1]
    return AIOModbusClient("127.0.0.1", port, **kwargs)


@pytest.mark.parametrize("byteorder", ["<", ">"])
@pytest.mark.parametrize("wordorder", ["<", ">"])
async def test_round_trip(byteorder, wordorder):
    server = Server(make_device(), byteorder=byteorder, wordorder=wordorder)
    async with asyncio.timeout(5), server:
        async with connect(server, byteorder=byteorder, wordorder=wordorder) as client:
            assert await client.read(Device) == make_device()

            await client.write(make_device(5), only=HOLDING)
            expected = make_device(5)
            expected.temperature = 20.5  # An input register
            assert server.values == expected
            assert await client.read(Device) == expected


async def test_changes_on_the_server_are_visible(server):
    async with connect(server) as client:
        server.values.phases[1].voltage = 12.3
        assert (await client.read(Device)).phases[1].voltage == 12.3
        server.values = make_device(7)
        assert await client.read(Device) == make_device(7)


async def test_read_part_of_a_value(server):
    async with connect(server) as client:
        full = (await client.read_holding_registers(0, 7)).values
        for start in range(7):
            for end in range(start + 1, 8):
                part = (await client.read_holding_registers(start, end - start)).values
                assert part == full[start * 2 : end * 2]


async def test_write_part_of_a_value_is_refused(server):
    async with connect(server) as client:
        # The first or last half of an f32, also when other values are complete
        for address, quantity in ((1, 1), (2, 1), (0, 2), (2, 2), (20, 3)):
            with pytest.raises(IllegalDataAddressException):
                await client.write_u16s(address, [0] * quantity)
        with pytest.raises(IllegalDataAddressException):
            await client.write_single_register(1, 0)
    assert server.values == make_device()
    assert server.changes == []


async def test_write_single_register(server):
    async with connect(server) as client:
        await client.write_single_register(3, 1234)
        assert server.values.phases[1].voltage == 123.4
        # Two 8-bit values share a register
        await client.write_single_register(6, 0x0A0B)
        assert (server.values.high, server.values.low) == (10, 11)
    assert server.changes == [{"phases.1.voltage": 123.4}, {"high": 10, "low": 11}]


async def test_registers_that_do_not_exist(server):
    async with connect(server) as client:
        for address, quantity in ((7, 1), (6, 2), (19, 5), (24, 1)):
            with pytest.raises(IllegalDataAddressException):
                await client.read_holding_registers(address, quantity)
            with pytest.raises(IllegalDataAddressException):
                await client.write_u16s(address, [0] * quantity)
        with pytest.raises(IllegalDataAddressException):
            await client.read_input_registers(1)
    assert server.values == make_device()


async def test_refused_write_changes_nothing(server):
    async with connect(server) as client:
        with pytest.raises(IllegalDataValueException):
            await client.write(make_device(1000), only="phases")
        # Also with another function code than the one in `on_write`
        with pytest.raises(IllegalDataValueException):
            await client.write_single_register(0, 10010)
    assert server.values == make_device()


async def test_without_coils(server):
    async with connect(server) as client:
        with pytest.raises(IllegalDataAddressException):
            await client.read_coils(0)
        with pytest.raises(IllegalDataAddressException):
            await client.write_single_coil(0, True)


async def test_max_gap():
    class Gaps(Specification, max_gap=3):
        a: Annotated[int, Register(address=0)]
        b: Annotated[int, Register(address=4)]
        too_far: Annotated[int, Register(address=9)]

    values = Gaps(a=1, b=2, too_far=3)
    server = AIOModbusSpecificationServer(values, port=0)
    async with asyncio.timeout(5), server, connect(server) as client:
        assert await client.read(Gaps) == values
        response = await client.read_holding_registers(0, 5)
        assert response.decode.to_u16s() == (1, 0, 0, 0, 2)
        with pytest.raises(IllegalDataAddressException):
            await client.read_holding_registers(4, 6)
        for address, quantity in ((0, 5), (2, 1)):
            with pytest.raises(IllegalDataAddressException):
                await client.write_u16s(address, [7] * quantity)
        assert values == Gaps(a=1, b=2, too_far=3)


async def test_addressing():
    class Prefixed(Specification):
        setting: Annotated[int, Register(address=40001)]
        measurement: Annotated[int, Register(address=30001, table="input")]

    values = Prefixed(setting=1, measurement=2)
    server = AIOModbusSpecificationServer(
        values, port=0, addressing="prefix-convention"
    )
    async with asyncio.timeout(5), server:
        async with connect(server, addressing="prefix-convention") as client:
            assert await client.read(Prefixed) == values
        async with connect(server) as client:
            assert (await client.read_holding_registers(0)).decode.to_u16() == 1

    with pytest.raises(ValueError, match="not possible with this addressing"):
        AIOModbusSpecificationServer(make_device(), addressing="one-based")


async def test_invalid_values(server, capsys):
    async with connect(server) as client:
        server.values.phases[0].voltage = 1e6
        with pytest.raises(ServerDeviceFailureException):
            await client.read_holding_registers(0)
        # Other values are still available
        assert (await client.read_holding_registers(3)).decode.to_u16() == 2315

        server.values.phases.pop()
        with pytest.raises(ServerDeviceFailureException):
            await client.read_holding_registers(6)
    assert "phases should have 2 items" in capsys.readouterr().err

    device = make_device()
    device.high = 256
    with pytest.raises(Exception, match="format"):
        AIOModbusSpecificationServer(device)


def test_overlapping_fields_cannot_be_served():
    class Overlap(Specification):
        a: Annotated[int, Register(address=0, dtype="u32")]
        b: Annotated[int, Register(address=1)]

    with pytest.raises(ValueError, match="overlapping fields a and b"):
        AIOModbusSpecificationServer(Overlap(a=0, b=0))
