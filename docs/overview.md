# Overview

With `aiomb`, you can read and write values in two ways: with simple data types, or with a specification that
describes your device. This page shows them side by side, and then explains for each one what it checks and
when to use it.

## Ways to read and write

The examples on this page use a boiler with these values:

| Address                  | Value       | Stored as                                        |
| ------------------------ | ----------- | ------------------------------------------------ |
| Holding register 0       | Setpoint    | `u16` in tenths of a degree, between 5 and 80 °C |
| Coil 0                   | Pump        | On or off                                        |
| Input registers 0 and 1  | Energy used | `f32` in kWh                                     |
| Input registers 2 to 5   | Model       | Text of at most 8 characters                     |

You can read and write the setpoint and the pump. The energy and the model are in input registers, which are
read-only.

The examples assume that they run in an `async` function with a connected `client`. A comment such as
`#> 21.5` shows what a line prints, and `# raises ValueError` marks a line that fails.

### 1. Simple data types

There is a method for each data type, so you only scale the values:

```py
# Write and read the setpoint
await client.write_u16(address=0, value=round(21.5 * 10))
print(await client.read_u16(address=0) / 10)  #> 21.5

# Other data types, here from input registers
print(await client.read_f32(address=0, table="input"))  #> 1234.5
print(await client.read_str(address=2, quantity=4, table="input"))  #> B-200

# Several values in a row, such as the setpoints of 3 rooms
await client.write_u16s(address=20, values=[195, 200, 210])
print(await client.read_u16s(address=20, count=3))  #> (195, 200, 210)

# Coils
await client.write_single_coil(address=0, value=True)
print(await client.read_bit(address=0))  #> True
```

### 2. Specifications

Describe the device once, as a class with a `Register`, `String` or `Coil` for each value. After that, you
only use their names:

```py
from typing import Annotated

from aiomb import Coil, Register, Specification, String


class Boiler(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, min=5, max=80)]
    pump: Annotated[bool, Coil(address=0)]
    energy: Annotated[float, Register(address=0, dtype="f32", table="input")]
    model: Annotated[str, String(address=2, quantity=4, table="input")]


# Read everything
boiler = await client.read(Boiler)
print(boiler)  #> Boiler(setpoint=21.5, pump=True, energy=1234.5, model='B-200')

# Change some of the values, `only` leaves out the read-only ones
boiler.setpoint = 19.5
boiler.pump = False
await client.write(boiler, only=["setpoint", "pump"])

# Invalid values are refused before anything is sent
boiler.setpoint = 90
await client.write(boiler, only=["setpoint", "pump"])  # raises ValueError
```

You do not need a class for a single value. A `Register`, `String` or `Coil` also works on its own:

```py
SETPOINT = Register(address=0, gain=10, min=5, max=80)

await client.write(SETPOINT, 21.5)
print(await client.read(SETPOINT))  #> 21.5
await client.write(SETPOINT, 90)  # raises ValueError

# Several values in a row, such as the setpoints of 3 rooms
ROOMS = Register(address=20, gain=10)
await client.write(ROOMS, [19.5, 20, 21])
print(await client.read_block(ROOMS, count=3))  #> (19.5, 20.0, 21.0)
```

### Which one to use

| Method | You work with | It checks | Use it for |
| ------ | ------------- | --------- | ---------- |
| [1. Simple data types](#simple-data-types-in-detail) | `client.read_u16(...)` | The protocol and data types | Scripts, exploring a device |
| [2. Specifications](#specifications-in-detail) | `client.read(Boiler)`, or `client.read(SETPOINT)` for one value | Also the meaning of the values, such as their limits | Applications |

You can mix them freely on the same client. If you are not sure, start with a specification for an
application, and with simple data types for anything else.

If you need full control over what is sent, you can also create the
[requests and responses](guide/requests.md) of the protocol yourself.

### What do you want to read?

| To read | Simple data types | In a specification, or on its own |
| ------- | ----------------- | ---------------------------- |
| A number | `read_u16(0)`, `read_f32(0)` | `Register(address=0, dtype="f32")` |
| Several numbers in a row | `read_f32s(0, count=3)` | `read_block(register, count=3)`, or several fields |
| A scaled number | Scale it yourself | `Register(address=0, gain=10)` |
| An input register | `read_u16(0, table="input")` | `Register(address=0, table="input")` |
| Text or bytes | `read_str(0, quantity=8)`, `read_bytes(0, quantity=3)` | `String(address=0, quantity=8)`, `Bytes(address=0, quantity=3)` |
| Bits of a register | `read_register_bits(0)` | A `Flag` as [enum](guide/registers.md#enums) |
| A coil or discrete input | `read_bit(0)`, `read_bit(0, table="discrete")` | `Coil(address=0)`, `DiscreteInput(address=0)` |
| Values of different types at once | `read_struct(0, "2IHf")` | A [specification](guide/specifications.md) |

To read a value without writing any code, use the [command line](guide/cli.md).

## Simple data types in detail

The client has a method for each data type, and for each function code of the protocol:

```py
await client.write_u16(address=0, value=215)
print(await client.read_u16(address=0) / 10)  #> 21.5

print(await client.read_f32(address=0, table="input"))  #> 1234.5
```

They use holding registers, unless you read with `table="input"`.

Use `read_f32s` to read several floats at once, [`read_struct`](guide/client.md#values-of-different-types) for values
of different types, and `read_str`, `read_bytes` or `read_register_bits` for data
that is not a number.

The [`byteorder`, `wordorder`](guide/client.md#byte-and-word-order) and
[`addressing`](guide/client.md#addressing) are options of the client, so you set those once instead
of handling them for every value. See [Client](guide/client.md) for all the methods.

!!! note "Raw bytes keep their order"

    The byte and word order apply to the methods for data types, and to specifications. They do not apply to
    methods that work with raw bytes, such as `read_holding_registers`, `read_input_registers` and
    [`client.request`](guide/requests.md). See [where it applies](guide/client.md#where-it-applies).

### What it checks

**When writing**, each value should fit its data type:

```py
await client.write_u16(address=0, value=70000)  # raises struct.error
await client.write_u16(address=0, value=21.5)  # raises struct.error
await client.write_f32(address=1, value=1e40)  # raises OverflowError
```

**When reading**, the number of registers follows from the data type, so you cannot read too few or
too many. Each register holds two 8-bit values, so an odd number of those is refused:

```py
await client.read_u8s(address=0, count=3)  # raises ValueError
```

**For every request**, the protocol should allow it. An invalid one is never sent:

```py
await client.read_u16s(address=0, count=126)  # raises IllegalDataValueException
await client.read_u32(address=0xFFFF)  # raises IllegalDataAddressException
```

**For every response**, it should belong to the request, have the right length and arrive within the
`timeout`. If the device returns an error, that is raised as an [exception](guide/errors.md).

!!! warning "Not checked"

    - Whether it is the *right* data type. Two registers with a float can also be read as a
      `u32` or two `u16`s, which gives a wrong number instead of an error.
    - Whether the value makes sense. The client does not know that the setpoint is stored in
      tenths of a degree, or that it is at most 80 °C.

### When to use it

- You explore a device, and try out which data type and word order give a sensible value.
- You write a short script, or read only a few values that are not scaled.
- The data is not a fixed list of values, such as text or a block of raw measurements.

Once you find yourself repeating addresses, or writing `/ 10` in several places, describe your
values in a specification.

## Specifications in detail

A [`Specification`](guide/specifications.md) describes the values of a device as a class. Each field has a
type, and a definition of where the value is, how it is stored and which values are allowed:

- [`Register`](guide/registers.md) for numbers and [enums](guide/registers.md#enums)
- [`String` and `Bytes`](guide/registers.md#text-and-bytes) for data that is not a number
- [`Coil` and `DiscreteInput`](guide/registers.md#coils-and-discrete-inputs) for single bits

You read and write them together, as normal attributes. To keep it short, this one leaves out the model of
the boiler:

```py
class Boiler(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, min=5, max=80)]
    pump: Annotated[bool, Coil(address=0)]
    energy: Annotated[float, Register(address=0, dtype="f32", table="input")]


boiler = await client.read(Boiler)
print(boiler)  #> Boiler(setpoint=21.5, pump=False, energy=1234.5)

boiler.setpoint = 20
await client.write(boiler, only=["setpoint"])  # stored as 200
```

Values that are next to each other in the same table are combined into as few requests as possible. Here,
each value is in a different table, so reading takes three requests. Fields can also follow each other
without repeating their address, and a specification can contain
[others](guide/specifications.md#nesting), such as the three phases of a meter.

### Using a single value

Each definition also works without a class. You can write one yourself, or take it from a specification
with `registers()`, for example to read one value more often than the others:

```py
PUMP = Coil(address=0)
print(await client.read(PUMP))  #> False

ENERGY = Boiler.registers()["energy"]
print(await client.read(ENERGY))  #> 1234.5
```

The checks on the definition and on the values you write are the same. Only the checks that need a class
are missing: those on type hints, and on several values together.

### What it checks

All the checks of simple data types, and more.

**When you create a definition**, it should be possible:

```py
Register(address=0, dtype="u15")  # raises ValueError
Register(address=0, min=80, max=5)  # raises ValueError
Register(address=0, dtype="u16", nan=70000)  # raises ValueError
```

This also covers a `gain` of 0, and an enum with members that do not fit the `dtype`. The address is only
checked when you use it, as it depends on the `addressing` of the client.

**When you define the class**, the types of the fields should match their definitions. These mistakes appear
when your program starts, instead of when it reads the value:

```py
class Scaled(Specification):
    setpoint: Annotated[int, Register(address=0, gain=10)]  # raises TypeError


class Missing(Specification):
    outdoor: Annotated[float, Register(address=0, nan=0xFFFF)]  # raises TypeError
```

The first should be a `float` since it is scaled, and the second a `float | None` since it can be
missing. Repeated parts that overlap, and an odd number of 8-bit values, are refused as well.

**When writing**, each value should be allowed:

```py
await client.write(SETPOINT, 90)  # raises ValueError
await client.write(SETPOINT, None)  # raises ValueError
await client.write(ENERGY, 0.0)  # raises ValueError
```

- The value is within `min` and `max`, is one of `allowed`, and is a member of the `enum`.
- `None` is only accepted by a register with a `nan`, the stored value that means "no value".
  A normal number that would be stored as that same value is refused.
- Input registers and discrete inputs are read-only. A specification that contains any, like this one, can
  only be written with `only`.
- Text is not too long, and bytes have exactly the right length.
- Coils only accept `True` and `False`.
- The names in `only` exist, and lists still have the right length.

All values of a specification are checked and converted before the first request is sent. One invalid value
means that nothing is written:

```py
boiler.setpoint = 90
boiler.pump = True
await client.write(boiler, only=["setpoint", "pump"])  # raises ValueError
print(await client.read(PUMP))  #> False
```

**When reading, the limits are deliberately not checked.** If a device reports a setpoint of 90, you want to
know that, instead of getting an error. Use `validate()` to check the values yourself, the error lists every
invalid field:

```py
await client.write_u16(address=0, value=900)  # does not know the limits
boiler = await client.read(Boiler)
print(boiler.setpoint)  #> 90.0

try:
    boiler.validate()
except ValueError as exc:
    print(exc)  #> Invalid Boiler: setpoint: Value 90.0 is higher than 80
```

!!! warning "Not checked"

    - Whether separate fields use the same address by mistake. Only
      [serving the specification](guide/server.md#serving-a-specification) refuses that.
    - Rules that involve several fields, such as a minimum that should be below a maximum.
    - Whether the device accepts everything. If the values take several requests and the device
      refuses one of them, the earlier ones have already been written.

### When to use it

- Your application uses many values of a device, or several devices of the same type.
- You want one place that documents the device, with names, types and limits.
- You want to simulate the device: a [server](guide/server.md#serving-a-specification) can use
  the same class.

Use a definition on its own if:

- You need only a few values, or write a single setting.
- The values are only known at runtime, such as when they come from a configuration file.

If you also need JSON, custom rules or conversion of untrusted input, specifications work with
[Pydantic](https://docs.pydantic.dev).

## Which one catches which mistake

| Mistake | Simple data types | Specifications |
| ------- | ----------------- | -------------- |
| Too many registers, or an impossible address | Yes | Yes |
| A response that does not belong to the request | Yes | Yes |
| A value that does not fit its data type | Yes | Yes |
| Writing a value outside the limits of the device | No | Yes |
| Writing the special value for "missing" by accident | No | Yes |
| A type hint that contradicts the definition | No | Yes, for a single value only by a type checker |
| A wrong address, data type or scale in your code | No | No |

Nothing can catch the last one, as only the manual of the device has the answer. A specification does help,
since you describe each value once. To check a description, read a value that you can also see on the
display of the device.
