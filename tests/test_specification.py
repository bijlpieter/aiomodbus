import asyncio
import struct
from typing import Annotated, ClassVar

import pytest

from aiomb import AIOModbusClient, AIOModbusDummy, Base, Register, Specification
from aiomb.functions import ModbusRequest, ModbusResponse


class RecordingServer(AIOModbusDummy):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.requests: list[tuple[int, range]] = []

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        self.requests.append((request.FUNCTION_CODE, request.range()))
        return await super().handle(request, uid)


@pytest.fixture
async def server():
    server = RecordingServer(port=0)
    async with asyncio.timeout(10), server:
        yield server


def connect(server: AIOModbusDummy, **kwargs) -> AIOModbusClient:
    assert server._server is not None
    port = server._server.sockets[0].getsockname()[1]
    return AIOModbusClient("127.0.0.1", port, **kwargs)


class Meter(Specification):
    MODEL: ClassVar[str] = "not a register"

    voltage_1: Annotated[float, Register(address=100, gain=100)]
    voltage_2: float
    voltage_3: Annotated[float, "metadata of something else"]
    power_1: Annotated[float, Register(address=110, dtype="i32", gain=10)]
    power_2: float
    serial_number: Annotated[int, Register(address=114, dtype="u64")]


METER = Meter(
    voltage_1=230.56,
    voltage_2=231.02,
    voltage_3=229.87,
    power_1=-1234.5,
    power_2=70000.1,
    serial_number=2**64 - 1,
)


def test_fields_follow_the_most_recent_annotation():
    assert Meter.registers() == {
        "voltage_1": Register(address=100, gain=100),
        "voltage_2": Register(address=101, gain=100),
        "voltage_3": Register(address=102, gain=100),
        "power_1": Register(address=110, dtype="i32", gain=10),
        "power_2": Register(address=112, dtype="i32", gain=10),
        "serial_number": Register(address=114, dtype="u64"),
    }


@pytest.mark.parametrize("byteorder", ["<", ">"])
@pytest.mark.parametrize("wordorder", ["<", ">"])
async def test_round_trip_groups_adjacent_values(server, byteorder, wordorder):
    async with connect(server, byteorder=byteorder, wordorder=wordorder) as client:
        await client.write(METER)
        assert await client.read(Meter) == METER
    # The serial number directly follows the powers, so it is part of the same request
    blocks = [range(100, 103), range(110, 118)]
    assert server.requests == [(16, r) for r in blocks] + [(3, r) for r in blocks]


async def test_single_field(server):
    async with connect(server) as client:
        await client.write(Meter.registers()["voltage_2"], 230.56)
        assert server.registers == {101: 23056}


async def test_input_registers(server):
    class Inputs(Specification):
        a: Annotated[float, Register(address=30124, gain=10, table="input")]
        b: float
        c: Annotated[int, Register(address=40126)]

    async with connect(server, addressing="prefix-convention") as client:
        inputs = await client.read(Inputs)
        assert inputs == Inputs(a=12.3, b=12.4, c=0)
        server.requests.clear()
        with pytest.raises(ValueError, match="read-only"):
            await client.write(inputs)
        assert server.requests == []


async def test_same_address_in_different_tables_is_not_grouped(server):
    class Tables(Specification):
        a: Annotated[int, Register(address=5)]
        b: Annotated[int, Register(address=6, table="input")]

    async with connect(server) as client:
        assert await client.read(Tables) == Tables(a=0, b=6)


async def test_nothing_is_written_if_a_value_is_invalid(server):
    class Settings(Specification):
        a: Annotated[int, Register(address=0)]
        b: Annotated[int, Register(address=10)]

    async with connect(server) as client:
        with pytest.raises(struct.error):
            await client.write(Settings(a=1, b=70000))
    assert server.requests == []


async def test_8_bit_values_share_registers(server):
    class Bytes(Specification):
        a: Annotated[int, Register(address=0, dtype="u8")]
        b: int
        c: int
        d: int
        e: Annotated[int, Register(address=2)]

    values = Bytes(a=1, b=2, c=3, d=4, e=5)
    async with connect(server) as client:
        await client.write(values)
        assert server.registers == {0: 0x0102, 1: 0x0304, 2: 5}
        assert await client.read(Bytes) == values


async def test_large_specifications_are_split(server):
    first = Annotated[float, Register(address=0, dtype="f32")]
    names = [f"field_{i}" for i in range(100)]
    annotations = {name: first if i == 0 else float for i, name in enumerate(names)}
    Large = type("Large", (Specification,), {"__annotations__": annotations})

    values = Large(**{name: float(i) for i, name in enumerate(names)})
    async with connect(server) as client:
        await client.write(values)
        assert await client.read(Large) == values
    # Values are never split halfway
    assert server.requests[2:] == [(3, range(122)), (3, range(122, 200))]


def test_inheritance():
    class Extended(Meter):
        status: int

    assert list(Extended.registers()) == [*Meter.registers(), "status"]
    assert Extended.registers()["status"] == Register(address=118, dtype="u64")


def test_first_field_needs_a_register():
    with pytest.raises(TypeError, match="first field"):

        class _(Specification):
            a: float


def test_types_should_match():
    with pytest.raises(TypeError, match="should be int, float, complex or a Spec"):

        class _A(Specification):
            a: Annotated[list, Register(address=0)]

    with pytest.raises(TypeError, match="should be float"):

        class _B(Specification):
            a: Annotated[int, Register(address=0, gain=10)]

    with pytest.raises(TypeError, match="does not match dtype"):

        class _C(Specification):
            a: Annotated[float, Register(address=0, dtype="c64")]


def test_8_bit_values_should_come_in_pairs():
    with pytest.raises(TypeError, match="should come in pairs"):

        class _A(Specification):
            a: Annotated[int, Register(address=0, dtype="u8")]

    with pytest.raises(TypeError, match="should come in pairs"):

        class _B(Specification):
            a: Annotated[int, Register(address=0, dtype="u8")]
            b: Annotated[int, Register(address=1)]


async def test_write_only_some_fields(server):
    async with connect(server) as client:
        await client.write(METER, only=["voltage_3", "voltage_1"])
        assert server.registers == {100: 23056, 102: 22987}
        # The register in between is not part of any request
        assert server.requests == [(16, range(100, 101)), (16, range(102, 103))]

        await client.write(METER, only="voltage_2")
        assert server.registers[101] == 23102

        with pytest.raises(ValueError, match="no fields: .'voltage_4'"):
            await client.write(METER, only=["voltage_1", "voltage_4"])


async def test_write_only_holding_registers_of_mixed_specification(server):
    class Mixed(Specification):
        measurement: Annotated[int, Register(address=0, table="input")]
        setting: Annotated[int, Register(address=5)]

    async with connect(server) as client:
        await client.write(Mixed(measurement=0, setting=7), only=["setting"])
        assert server.registers == {5: 7}


async def test_write_only_one_of_two_8_bit_values(server):
    class Bytes(Specification):
        a: Annotated[int, Register(address=0, dtype="u8")]
        b: int
        c: int
        d: int

    values = Bytes(a=1, b=2, c=3, d=4)
    async with connect(server) as client:
        for only in ("a", "b", ("b", "c")):
            with pytest.raises(ValueError, match="written together"):
                await client.write(values, only=only)
        assert server.requests == []
        await client.write(values, only=("c", "d"))
        assert server.registers == {1: 0x0304}


async def test_base(server):
    async with connect(server) as client:
        await client.write(METER, base=1000)
        assert server.registers[1100] == 23056
        assert 100 not in server.registers
        assert await client.read(Meter, base=1000) == METER

        register = Meter.registers(base=1000)["voltage_2"]
        assert register == Register(address=1101, gain=100)
        with pytest.raises(TypeError, match="only supported for specifications"):
            await client.read(register, base=1)  # type: ignore
        with pytest.raises(TypeError, match="only supported for specifications"):
            await client.write(register, 1, base=1)  # type: ignore


@pytest.mark.parametrize("byteorder", ["<", ">"])
@pytest.mark.parametrize("wordorder", ["<", ">"])
async def test_max_gap(server, byteorder, wordorder):
    class Gaps(Specification, max_gap=3):
        last: Annotated[int, Register(address=20)]
        a: Annotated[int, Register(address=0, dtype="u8")]
        b: int
        c: Annotated[float, Register(address=4, dtype="f32")]
        too_far: Annotated[int, Register(address=10, dtype="i64")]

    values = Gaps(last=5, a=1, b=2, c=1.5, too_far=-3)
    async with connect(server, byteorder=byteorder, wordorder=wordorder) as client:
        await client.write(values)
        # Writes do not span gaps, and are in the order of the fields
        assert [r.start for _, r in server.requests] == [20, 0, 4, 10]
        assert 1 not in server.registers

        server.requests.clear()
        assert await client.read(Gaps) == values
        assert server.requests == [
            (3, range(6)),
            (3, range(10, 14)),
            (3, range(20, 21)),
        ]


async def test_max_gap_respects_the_request_limit(server):
    class Far(Specification, max_gap=1000):
        a: Annotated[int, Register(address=0)]
        b: Annotated[int, Register(address=122)]
        c: Annotated[int, Register(address=123)]

    class Inherited(Far):
        d: int

    async with connect(server) as client:
        await client.read(Far)
        assert server.requests == [(3, range(123)), (3, range(123, 124))]
        server.requests.clear()
        await client.read(Inherited)
        assert server.requests == [(3, range(123)), (3, range(123, 125))]


async def test_overlapping_fields(server):
    class Overlap(Specification, max_gap=5):
        high: Annotated[int, Register(address=0, dtype="u8")]
        low: int
        both: Annotated[int, Register(address=0)]

    server.registers[0] = 0x0102
    async with connect(server) as client:
        assert await client.read(Overlap) == Overlap(high=1, low=2, both=0x0102)


def test_negative_max_gap():
    with pytest.raises(ValueError, match="negative"):

        class _(Specification, max_gap=-1):
            a: Annotated[int, Register(address=0)]


class Phase(Specification):
    voltage: Annotated[float, Register(address=0, gain=10)]
    current: float


class Inverter(Specification):
    phase_1: Annotated[Phase, Base(100)]
    phase_2: Annotated[Phase, Base(102)]
    temperature: Annotated[float, Register(address=300, gain=10)]
    humidity: float


class Plant(Specification):
    meter: Meter
    inverter_1: Annotated[Inverter, Base(1000)]
    inverter_2: Annotated[Inverter, Base(2000)]


def make_inverter(start: float) -> Inverter:
    return Inverter(
        phase_1=Phase(voltage=start, current=start + 1),
        phase_2=Phase(voltage=start + 2, current=start + 3),
        temperature=start + 4,
        humidity=start + 5,
    )


async def test_nested_specifications(server):
    plant = Plant(
        meter=METER, inverter_1=make_inverter(10.5), inverter_2=make_inverter(20.5)
    )
    async with connect(server) as client:
        await client.write(plant)
        assert server.registers[100] == 23056
        assert server.registers[1103] == 135
        assert server.registers[2100] == 205

        server.requests.clear()
        result = await client.read(Plant)
        assert result == plant
        assert isinstance(result.inverter_2.phase_1, Phase)
        # Adjacent values are grouped, also if they are in different specifications
        assert server.requests == [
            (3, range(100, 103)),
            (3, range(110, 118)),
            (3, range(1100, 1104)),
            (3, range(1300, 1302)),
            (3, range(2100, 2104)),
            (3, range(2300, 2302)),
        ]


async def test_nested_specifications_with_base_and_max_gap(server):
    class Gaps(Inverter, max_gap=200):
        pass

    inverter = make_inverter(1.5)
    values = Gaps(**vars(inverter))
    async with connect(server) as client:
        await client.write(values, base=50)
        server.requests.clear()
        assert await client.read(Gaps, base=50) == values
        # The gap of 196 registers is allowed, but does not fit in a request
        assert server.requests == [(3, range(150, 154)), (3, range(350, 352))]


def test_nested_registers():
    registers = Plant.registers(base=5)
    assert registers["inverter_2.phase_2.current"] == Register(address=2108, gain=10)
    assert registers["meter.voltage_1"] == Register(address=105, gain=100)
    assert len(registers) == 6 + 2 * 6


async def test_write_only_nested_fields(server):
    values = make_inverter(1.5)
    async with connect(server) as client:
        await client.write(values, only=["phase_1", "phase_2.current"])
        assert server.registers == {100: 15, 101: 25, 103: 45}
        for name in ("phase", "phase_1.", "phase_2.power"):
            with pytest.raises(ValueError, match="no fields"):
                await client.write(values, only=name)


def test_invalid_nesting():
    with pytest.raises(TypeError, match="Base instead of a Register"):

        class _A(Specification):
            a: Annotated[Phase, Register(address=0)]

    with pytest.raises(TypeError, match="only applies to nested"):

        class _B(Specification):
            a: Annotated[float, Base(0)]

    with pytest.raises(TypeError, match="like the nested"):

        class _C(Specification):
            a: Annotated[Phase, Base(100)]
            b: Phase

    with pytest.raises(TypeError, match="first after a nested"):

        class _D(Specification):
            a: Annotated[int, Register(address=0)]
            b: Phase
            c: float

    with pytest.raises(TypeError, match="should come in pairs"):

        class _E(Specification):
            a: Annotated[int, Register(address=0, dtype="u8")]
            b: Phase


class Installation(Specification):
    phases: Annotated[list[Phase], Base(10, 12, 30)]
    inverters: Annotated[list[Inverter], Base(*range(1000, 3000, 1000))]
    status: Annotated[int, Register(address=5)]


def make_installation() -> Installation:
    return Installation(
        phases=[Phase(voltage=i + 0.5, current=i + 0.1) for i in range(3)],
        inverters=[make_inverter(10.5), make_inverter(20.5)],
        status=3,
    )


async def test_lists_of_specifications(server):
    installation = make_installation()
    async with connect(server) as client:
        await client.write(installation)
        assert server.registers[30] == 25
        assert server.registers[2102] == 225

        server.requests.clear()
        assert await client.read(Installation) == installation
        assert server.requests[:3] == [
            (3, range(5, 6)),
            (3, range(10, 14)),
            (3, range(30, 32)),
        ]

    registers = Installation.registers()
    assert registers["phases.2.current"] == Register(address=31, gain=10)
    assert registers["inverters.1.phase_2.voltage"] == Register(address=2102, gain=10)


async def test_write_only_some_list_items(server):
    installation = make_installation()
    async with connect(server) as client:
        await client.write(installation, only=["phases.1", "phases.2.current"])
        assert server.registers == {12: 15, 13: 11, 31: 21}
        await client.write(installation, only="phases")
        assert server.registers.keys() == {10, 11, 12, 13, 30, 31}
        for name in ("phases.3", "phases.-1", "phases.voltage"):
            with pytest.raises(ValueError, match="no fields"):
                await client.write(installation, only=name)


async def test_more_than_ten_list_items(server):
    class Many(Specification):
        phases: Annotated[list[Phase], Base(*range(0, 120, 10))]

    values = Many(phases=[Phase(voltage=i, current=0) for i in range(12)])
    async with connect(server) as client:
        await client.write(values, only="phases.1")
        assert server.registers == {10: 10, 11: 0}  # Not also 10 and 11
        await client.write(values)
        assert await client.read(Many) == values


async def test_list_with_changed_length(server):
    class Outer(Specification):
        installation: Installation

    async with connect(server) as client:
        for change in (list.pop, lambda phases: phases.append(phases[0])):
            outer = Outer(installation=make_installation())
            change(outer.installation.phases)
            with pytest.raises(ValueError, match="phases should have 3 items"):
                await client.write(outer)
    assert server.requests == []


def test_invalid_lists():
    with pytest.raises(TypeError, match="address for each item"):

        class _A(Specification):
            a: list[Phase]

    with pytest.raises(TypeError, match="only apply to lists"):

        class _B(Specification):
            a: Annotated[Phase, Base(1, 2)]

    with pytest.raises(TypeError, match="should be int, float, complex or a Spec"):

        class _C(Specification):
            a: Annotated[list[float], Register(address=0)]

    with pytest.raises(TypeError, match="at least one address"):
        Base()

    with pytest.raises(TypeError, match="only apply to lists"):

        class _D(Specification):
            a: Annotated[Phase, Base(1, count=2)]

    with pytest.raises(TypeError, match="not both"):
        Base(1, 2, count=2)
    with pytest.raises(ValueError, match="at least 1"):
        Base(1, count=0)


async def test_list_with_count(server):
    class Panel(Specification):
        phases: Annotated[list[Phase], Base(100, count=3)]

    values = Panel(phases=[Phase(voltage=i + 0.5, current=i) for i in range(3)])
    async with connect(server) as client:
        await client.write(values)
        assert await client.read(Panel) == values
    assert server.requests == [(16, range(100, 106)), (3, range(100, 106))]


def test_list_with_count_of_various_sizes():
    class Item(Specification):
        # Does not start at 0, is not in order, and has a gap at address 14
        last: Annotated[float, Register(address=15, dtype="f32")]
        first: Annotated[int, Register(address=10, dtype="u64")]

    class Items(Specification):
        items: Annotated[list[Item], Base(100, count=2)]

    class Nested(Specification):
        outer: Annotated[list[Items], Base(1000, count=2)]

    registers = Nested.registers()
    assert registers["outer.0.items.0.first"].address == 1110
    assert registers["outer.0.items.1.first"].address == 1117
    assert registers["outer.0.items.1.last"].address == 1122
    assert registers["outer.1.items.0.first"].address == 1124

    class Bytes(Specification):
        a: Annotated[int, Register(address=0, dtype="u8")]
        b: int

    class ManyBytes(Specification):
        items: Annotated[list[Bytes], Base(0, count=2)]

    addresses = [r.address for r in ManyBytes.registers().values()]
    assert addresses == [0, 0, 1, 1]


def test_list_with_count_of_ambiguous_size():
    class Same(Specification):
        setting: Annotated[int, Register(address=0)]
        measurement: Annotated[int, Register(address=50, table="input")]

    class _A(Specification):
        items: Annotated[list[Same], Base(0, count=2)]

    assert _A.registers()["items.1.setting"].address == 1
    assert _A.registers()["items.1.measurement"].address == 51

    class Different(Same):
        measurement_2: int

    with pytest.raises(TypeError, match="ambiguous"):

        class _B(Specification):
            items: Annotated[list[Different], Base(0, count=2)]

    class _C(Specification):
        items: Annotated[list[Different], Base(0, count=2, stride=10)]

    assert _C.registers()["items.1.setting"].address == 10
    assert _C.registers()["items.1.measurement_2"].address == 61


async def test_list_with_stride(server):
    class Panel(Specification):
        phases: Annotated[list[Phase], Base(100, count=3, stride=10)]

    values = Panel(phases=[Phase(voltage=i + 0.5, current=i) for i in range(3)])
    async with connect(server) as client:
        await client.write(values)
        assert await client.read(Panel) == values
    assert [r.start for _, r in server.requests] == [100, 110, 120] * 2


async def test_interleaved_list(server):
    class Interleaved(Specification):
        voltage: Annotated[float, Register(address=0, gain=10)]
        current: Annotated[float, Register(address=3, gain=10)]

    class Panel(Specification):
        phases: Annotated[list[Interleaved], Base(100, count=3, stride=1)]

    server.registers = {100 + i: i for i in range(6)}
    async with connect(server) as client:
        panel = await client.read(Panel)
        assert [phase.voltage for phase in panel.phases] == [0, 0.1, 0.2]
        assert [phase.current for phase in panel.phases] == [0.3, 0.4, 0.5]
        assert server.requests == [(3, range(100, 106))]

        server.registers.clear()
        await client.write(panel)
        assert server.registers == {100 + i: i for i in range(6)}

    with pytest.raises(TypeError, match="overlap"):
        # The voltage of the last item is at the current of the first
        class _(Specification):
            phases: Annotated[list[Interleaved], Base(100, count=4, stride=1)]


def test_invalid_strides():
    with pytest.raises(TypeError, match="stride of 1 is too small for Phase"):

        class _(Specification):
            phases: Annotated[list[Phase], Base(0, count=2, stride=1)]

    with pytest.raises(TypeError, match="needs a count"):
        Base(0, stride=2)
    with pytest.raises(ValueError, match="at least 1"):
        Base(0, count=2, stride=0)
