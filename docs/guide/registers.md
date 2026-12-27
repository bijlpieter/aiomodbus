# Registers

A `Register` describes a single value of a device: where it is, how it is stored and scaled, and which
values are allowed. To describe many values at once, use them in a
[specification](specifications.md).

## Scaled values

Devices often store a value like `230.56` as the integer `23056`. Describe such a value with
a `Register`, and the client scales it when reading and writing:

```py
from aiomb import Register

VOLTAGE = Register(address=100, dtype="u16", gain=100)
POWER = Register(address=110, dtype="i32", gain=10)

await client.write(VOLTAGE, 230.56)  # stored as 23056
await client.read(VOLTAGE)           # 230.56

# Consecutive values with the same scaling, such as three phases
await client.write(VOLTAGE, [230.56, 231.02, 229.87])
await client.read_block(VOLTAGE, count=3)  # (230.56, 231.02, 229.87)
```

| Argument  | Default      | Description                                                        |
| --------- | ------------ | ------------------------------------------------------------------ |
| `address` | *(required)* | Address of the first register, subject to [addressing](client.md#addressing) |
| `dtype`   | `"u16"`      | `i8` `i16` `i32` `i64` `u8` `u16` `u32` `u64` `f16` `f32` `f64` `c64` `c128` |
| `gain`    | `1`          | The stored value is divided by this when reading                   |
| `offset`  | `0`          | Added after dividing when reading                                  |
| `table`   | `"holding"`  | `"holding"`, or `"input"` for (read-only) input registers          |
| `min`, `max`, `allowed` | `None` | See [limits](#limits-and-missing-values)                |
| `nan`     | `None`       | See [missing values](#limits-and-missing-values)                   |
| `enum`    | `None`       | See [enums](#enums)                                                |
| `byteorder`, `wordorder` | `None` | See [byte and word order](#byte-and-word-order)        |

In short, `value = raw / gain + offset`, and the reverse when writing. If the manual lists a
scale of `0.01`, use `gain=100`.

- Integer types are rounded to the nearest raw value when writing.
- Without a `gain` or `offset`, integer types are returned as an exact `int`.
- `i8` and `u8` need an even number of values, since each register holds two. Use
  `read_block`, and write a sequence.
- Writes always use function code 16.

## Byte and word order

A `Register` uses the [byte and word order](client.md#byte-and-word-order) of the client. Some devices do not
use the same order for all values, so you can also set them for a single one:

```py
ENERGY = Register(address=120, dtype="u32", wordorder="<")

await client.write(ENERGY, 0xAABBCCDD)
print((await client.read_bytes(120, quantity=2)).hex(" "))  #> cc dd aa bb
print(await client.read(ENERGY) == 0xAABBCCDD)  #> True
```

If all values of a device use the same order, set it on its
[specification](specifications.md#byte-and-word-order) instead.

## Limits and missing values

Give a `Register` limits to prevent writing invalid values, and a `nan` if the device uses a
special value to say that there is none:

```py
SETPOINT = Register(address=0, gain=10, min=5, max=80)
MODE = Register(address=1, allowed=[0, 1, 4])
OUTDOOR = Register(address=2, dtype="i16", gain=10, nan=0x8000)

await client.write(SETPOINT, 21.5)  # 90 raises a ValueError, and sends nothing
await client.write(OUTDOOR, None)   # stored as 0x8000
await client.read(OUTDOOR)          # None
```

- `min`, `max` and `allowed` are values after scaling, just like those you read and write.
- `nan` is the value as it is stored, so before scaling. For signed types you can use both
  `0x8000` and `-32768`. Use `math.nan` if a float type uses the standard NaN.
- Limits are not checked when reading, since you would lose the value (or in a
  [specification](specifications.md), all values) if a device exceeds them.

## Enums

For registers with a fixed set of meanings, use an `Enum` with the integers that the device
uses. A `Flag` works as well, for registers in which each bit has its own meaning:

```py
from enum import Enum, Flag
from typing import Annotated

from aiomb import Register, Specification


class Mode(Enum):
    OFF = 0
    HEATING = 1
    COOLING = 4


class Alarm(Flag):
    OVERHEATED = 1
    LOW_PRESSURE = 2
    LEAKAGE = 4


class Unit(Specification):
    mode: Annotated[Mode, Register(address=0)]
    alarms: Alarm  # address 1


unit = await client.read(Unit)
if unit.mode is Mode.OFF and Alarm.LEAKAGE not in unit.alarms:
    unit.mode = Mode.HEATING
    await client.write(unit, only=["mode"])
```

For a single register, use `Register(address=0, enum=Mode)`.

If a device returns a value that is not in the enum, you get the plain integer instead of an
error, so that you do not lose the other values. It cannot be written, and `validate()`
reports it. To convert unknown values yourself, define
[`_missing_`](https://docs.python.org/3/library/enum.html#enum.Enum._missing_) on the enum.

### Without a register

Members of an `IntEnum` or `IntFlag` are integers, so you can pass them to methods such as `write_u16` directly. When
reading, you get an integer that you convert yourself:

```py
from enum import IntEnum


class FanSpeed(IntEnum):
    OFF = 0
    LOW = 1
    HIGH = 2


await client.write_u16(address=20, value=FanSpeed.HIGH)
speed = FanSpeed(await client.read_u16(address=20))
print(speed.name)  #> HIGH
```

This raises a `ValueError` if the device returns a value that is not in the enum. For a normal `Enum` or `Flag`, write
its `.value` instead.

## Text and bytes

A `String` describes text, and `Bytes` any other data that is not a number. Both take up a fixed
`quantity` of registers, which hold 2 bytes each:

```py
from aiomb import Bytes, String

MODEL = String(address=200, quantity=8)  # at most 16 bytes
MAC_ADDRESS = Bytes(address=210, quantity=3)  # exactly 6 bytes

await client.write(MODEL, "AB-123")
print(await client.read(MODEL))  #> AB-123

await client.write(MODEL, "A name that is too long")  # raises ValueError
await client.write(MAC_ADDRESS, bytes.fromhex("0123456789ab"))
print((await client.read(MAC_ADDRESS)).hex(":"))  #> 01:23:45:67:89:ab
```

- Both accept `table="input"`, and the `quantity` is at most 123.
- The byte and word order of the client or specification do not apply. If your device swaps the two bytes of
  each register, so that you read `BA1-32` instead of `AB-123`, add `byteorder="<"`.
- Text that is shorter is filled up with null characters, which are removed again when reading. Text that is
  too long is refused instead of cut off.
- Text is stored as UTF-8, use `encoding` to change that. With UTF-8, some characters take up several
  bytes.
- Bytes that are not valid text are read as `�`, so that you do not lose the other values of a
  [specification](specifications.md). Such text cannot be written, as that would change what is on the
  device.

## Coils and discrete inputs

A `Coil` describes a bit that you can read and write, and a `DiscreteInput` a read-only one:

```py
from aiomb import Coil, DiscreteInput

PUMP = Coil(address=0)
OVERHEATED = DiscreteInput(address=0)

if not await client.read(OVERHEATED):
    await client.write(PUMP, True)

await client.read_block(PUMP, count=8)  # a tuple of 8 bools
```

They only have an address. Coils are always written with function code 15.
