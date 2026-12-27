# Specifications

To describe many values at once, subclass `Specification`. Annotate a field with a
`Register` to set its address. The fields after it follow directly in memory and copy its
other settings, up to the next annotated field:

```py
from typing import Annotated

from aiomb import Register, Specification


class Meter(Specification):
    voltage_1: Annotated[float, Register(address=100, gain=100)]
    voltage_2: float  # address 101
    voltage_3: float  # address 102
    power_1: Annotated[float, Register(address=110, dtype="i32", gain=10)]
    power_2: float  # address 112, since an i32 takes up 2 registers
    serial_number: Annotated[int, Register(address=200, dtype="u32")]


meter = await client.read(Meter)
print(meter.voltage_2)

meter.voltage_2 = 230.56
await client.write(meter, only=["voltage_2"])
```

Subclasses are keyword-only dataclasses, so you can also create one yourself with
`Meter(voltage_1=..., ...)`. Fields are typed `float`, `complex` for the complex dtypes, or
`int` or an [enum](registers.md#enums) for integer dtypes without a `gain` or `offset`. A mistake
in the specification raises a `TypeError` when the class is defined.

`i8` and `u8` fields should come in pairs, since each register holds two.

The fields can have [any order](#order-of-the-fields), they do not have to be sorted by address.

## Limits and missing values

The [limits and `nan`](registers.md#limits-and-missing-values) of a `Register` are copied to the
following fields as well. If it has a `nan`, type its fields as `float | None` or `int | None`:

```py
class Climate(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, min=5, max=80)]
    night_setpoint: float  # also between 5 and 80
    indoor: Annotated[float | None, Register(address=10, gain=10, nan=0xFFFF)]
    outdoor: float | None


climate = await client.read(Climate)
climate.setpoint = 90
try:
    climate.validate()
except ValueError as exc:
    print(exc)  # lists all invalid values, by the name of the field
```

Writing checks the values for you, and sends nothing if any is invalid. Call `validate()` to
check them at another moment, such as after reading.

## Byte and word order

By default, values use the [byte and word order](client.md#byte-and-word-order) of the client. Set them on the
class if they belong to the device, so that it works with any client:

```py
class EnergyMeter(Specification, wordorder="<"):
    power: Annotated[float, Register(address=300, dtype="f32")]
    energy: float
    # This one is stored differently
    counter: Annotated[int, Register(address=304, dtype="u32", wordorder=">")]


energy_meter = await client.read(EnergyMeter)  # still a single request
```

The most specific one applies: that of the `Register`, then of the class, and then of the client.
`byteorder` and `wordorder` are separate, so you can set only one of them.

- Fields without an annotation copy the order of the `Register` before them, like its other settings.
- A [nested](#nesting) specification keeps its own order. If it has none, that of the class around it applies.
- A subclass has the order of its parent, unless it sets another.
- These orders do not apply to [text and bytes](registers.md#text-and-bytes), which have a `byteorder` of their
  own.

## Text and bytes

Annotate a `str` with a [`String`](registers.md#text-and-bytes), and `bytes` with `Bytes`. Fields that
follow one have the same `quantity` and other settings:

```py
from aiomb import Bytes, String


class Identity(Specification):
    model: Annotated[str, String(address=200, quantity=8)]
    serial_number: str  # address 208, also 8 registers
    mac_address: Annotated[bytes, Bytes(address=216, quantity=3)]


identity = await client.read(Identity)
identity.model = "AB-123"
await client.write(identity, only=["model"])
```

## Coils and discrete inputs

Annotate a `bool` with a `Coil` or `DiscreteInput`. The `bool` fields after it follow directly, in
the same way as registers:

```py
from aiomb import Coil, DiscreteInput


class Pump(Specification):
    speed: Annotated[float, Register(address=0, gain=10)]
    enabled: Annotated[bool, Coil(address=0)]
    boost: bool  # coil 1
    overheated: Annotated[bool, DiscreteInput(address=0)]


pump = await client.read(Pump)
if not pump.overheated:
    pump.enabled = True
    await client.write(pump, only=["enabled"])
```

You can also use them without a specification, such as
`await client.read(Coil(address=0))` and `await client.write(Coil(address=0), True)`. Coils
are always written with function code 15.

## Writing

Without `only`, `client.write(meter)` writes every field, including values that
may have changed on the device since you read them. Input registers and discrete inputs are
read-only, so a specification that contains any can only be written with `only`.

## Nesting

A field can be another specification, to give the data structure. Annotate it
with a `Base` to add an offset to all its addresses, which lets you repeat it:

```py
from aiomb import Base


class Phase(Specification):
    voltage: Annotated[float, Register(address=0, gain=10)]
    current: float


class Inverter(Specification):
    phase_1: Annotated[Phase, Base(100)]
    phase_2: Annotated[Phase, Base(200)]
    phase_3: Annotated[Phase, Base(300)]
    temperature: Annotated[float, Register(address=400, gain=10)]


inverter = await client.read(Inverter)
print(inverter.phase_2.voltage)  # from address 200

await client.write(inverter, only=["phase_1", "phase_2.current"])
```

For many identical parts, use a list with an address for each item:

```py
class Installation(Specification):
    phases: Annotated[list[Phase], Base(100, 200, 300)]
    inverters: Annotated[list[Inverter], Base(*range(1000, 6000, 1000))]


installation = await client.read(Installation)
for phase in installation.phases:
    print(phase.voltage)

installation.phases[1].current = 1.5
await client.write(installation, only=["phases.1.current"])
```

If the items directly follow each other in memory, give the first address and a `count`:

```py
class Panel(Specification):
    phases: Annotated[list[Phase], Base(100, count=3)]  # at 100, 102 and 104
```

Without a `stride`, the size of an item runs from its first up to and including its last
field. If there are unused registers after that, use `stride` to set the number of registers
from the start of one item to the start of the next:

```py
class PaddedPanel(Specification):
    phases: Annotated[list[Phase], Base(100, count=3, stride=10)]  # at 100, 110 and 120
```

The `stride` can also be smaller than an item, for devices that interleave their data. For
example, this reads three voltages at 100 to 102, followed by three currents at 103 to 105:

```py
class InterleavedPhase(Specification):
    voltage: Annotated[float, Register(address=0, gain=10)]
    current: Annotated[float, Register(address=3, gain=10)]


class InterleavedPanel(Specification):
    phases: Annotated[list[InterleavedPhase], Base(100, count=3, stride=1)]
```

A `stride` that makes items overlap raises a `TypeError`.

Offsets also apply to coils and discrete inputs. Devices often repeat those at another
interval, so you can give them their own offsets with `bits` and `bit_stride`:

```py
class PumpStation(Specification):
    main: Annotated[Pump, Base(100, bits=16)]
    # Registers at 200, 300 and 400, and coils and discrete inputs at 24, 32 and 40
    pumps: Annotated[
        list[Pump], Base(200, count=3, stride=100, bits=24, bit_stride=8)
    ]
    # The same, with an offset for each item
    spares: Annotated[list[Pump], Base(500, 600, bits=(48, 56))]
```

With `bits` but no `bit_stride`, the bits of the items directly follow each other. If only a
`count` is given, items should take up as many bits as registers, as their spacing is
ambiguous otherwise.

- Without a `Base`, the addresses of the nested specification are used as they are. After a
  field that does have a `Base`, the next nested specification needs one too.
- Lists always need a `Base`, and must keep their length when writing.
- Nesting can go several levels deep, in which case the offsets add up.
- The first normal field after a nested specification needs its own annotation.

## Repeated blocks

Instead of nesting, you can also pass a `base` when reading or writing,
which is added to every address:

```py
phases = [await client.read(Phase, base=base) for base in (100, 200, 300)]
await client.write(phases[1], base=200)
```

To use another offset for coils and discrete inputs, pass `base=Base(200, bits=8)`. The result
does not remember its `base` or `uid`, so pass the same ones when writing it back.

## Requests

Adjacent values are read or written in one request of up to 123 registers, or
1968 coils or discrete inputs.
Any others take several requests, so the device may change values in between.

If your device supports several requests at the same time, raise the
[`max_concurrent`](client.md#concurrent-requests) of the client. A specification that takes several requests is then
read much faster. Writes are always sent one after the other, and stop at the first error.

If your device allows reading the unused addresses in between, set `max_gap` to read
across gaps of up to that many addresses:

```py
class Sensors(Specification, max_gap=10):
    temperature: Annotated[float, Register(address=0, gain=10)]
    humidity: Annotated[float, Register(address=8, gain=10)]


sensors = await client.read(Sensors)  # one request, for addresses 0 up to and including 8
```

Many devices reject such reads with an `IllegalDataAddressException`, so this is off by
default. Writes never span gaps, as that would overwrite the registers in between. For nested
specifications, only the `max_gap` of the outermost one is used.

### Order of the fields

You can define fields in any order, such as address 20 before address 10. It makes no difference for reading, but it
does for writing:

- **Reads** are sorted by address, so adjacent values are always combined.
- **Writes** follow the order of the fields, as that can matter to a device. Only adjacent values that are also defined
  after each other, by increasing address, are combined. The order of the names in `only` does not matter.

This device needs its setpoint before it is started, although the address of the setpoint is higher:

```py
class Fan(Specification):
    speed: Annotated[int, Register(address=31)]
    start: Annotated[int, Register(address=30)]


fan = await client.read(Fan)  # one request, for addresses 30 and 31
fan.speed = 1500
fan.start = 1
await client.write(fan)  # two requests, first address 31 and then address 30
```

If the order does not matter to your device, sort adjacent fields by address, so they are written with one request.

!!! warning "Fields without an address"

    A field without its own `Register` follows the field that is defined just before it, not the one with the highest
    address. If `Fan` had another field after `start`, it would be at address 31, the same as `speed`.

## Listing all fields

`definitions()` returns a flat dictionary with the complete `Register`, `String`, `Bytes`, `Coil` or
`DiscreteInput` of each field. The addresses and shared settings are filled in, so you can use it to print a
register map:

```py
class Channel(Specification):
    level: Annotated[float, Register(address=0, dtype="i16", gain=10)]
    limit: float
    enabled: Annotated[bool, Coil(address=0)]


class Mixer(Specification):
    channels: Annotated[list[Channel], Base(10, 20)]


for name, definition in Mixer.definitions().items():
    print(definition.table, definition.address, name)
    #> coil 10 channels.0.enabled
    #> coil 20 channels.1.enabled
    #> holding 10 channels.0.level
    #> holding 11 channels.0.limit
    #> holding 20 channels.1.level
    #> holding 21 channels.1.limit
```

Fields are sorted by table (discrete inputs, coils, input registers and then holding registers), and by address
within each table.

You can also read or write a single field with them:

```py
limit = Mixer.definitions()["channels.1.limit"]
await client.write(limit, 7.5)
```

Use `registers()` or `bits()` for only one kind. All three take a `base` to add to every address. An order is
`None` if neither the `Register` nor the specification sets it, as that of the client then applies.
