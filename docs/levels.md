# Overview

With `aiomb`, you can read and write values in three ways, from simple data types up to a class that
describes a whole device. This page shows them side by side, and then explains for each one what it checks
and when to use it.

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

The examples assume that they run in an `async` function with a connected `client`. A comment such as `#> 21.5` shows
what a line prints, and `# raises ValueError` marks a line that fails.

### 1. Simple data types

There is a method for each data type, so you only scale the values:

```py
# Write and read the setpoint
await client.write_u16s(address=0, data=round(21.5 * 10))
print(await client.read_u16(address=0) / 10)  #> 21.5

# Other data types, here from input registers
print(await client.read_f32(address=0, table="input"))  #> 1234.5
print(await client.read_str(address=2, quantity=4, table="input"))  #> B-200

# Several values in a row, such as the setpoints of 3 rooms
await client.write_u16s(address=20, data=[195, 200, 210])
print(await client.read_u16s(address=20, count=3))  #> (195, 200, 210)

# Coils
await client.write_single_coil(address=0, value=True)
print((await client.read_coils(address=0)).values)  #> [True]
```

### 2. Registers

Describe each value once. After that, you only use its name:

```py
from aiomb import Coil, Register, String

SETPOINT = Register(address=0, gain=10, min=5, max=80)
PUMP = Coil(address=0)
ENERGY = Register(address=0, dtype="f32", table="input")
MODEL = String(address=2, quantity=4, table="input")

# Write and read the setpoint, without scaling it yourself
await client.write(SETPOINT, 21.5)
print(await client.read(SETPOINT))  #> 21.5

# A value outside the limits is not sent
await client.write(SETPOINT, 90)  # raises ValueError

# Other types of values work the same way
await client.write(PUMP, True)
print(await client.read(ENERGY))  #> 1234.5
print(await client.read(MODEL))  #> B-200

# Several values in a row
ROOMS = Register(address=20, gain=10)
await client.write(ROOMS, [19.5, 20, 21])
print(await client.read_block(ROOMS, count=3))  #> (19.5, 20.0, 21.0)
```

### 3. Specifications

Describe the whole device once, and read all its values together:

```py
from typing import Annotated

from aiomb import Specification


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

# Read a single value of the device
print(await client.read(Boiler.registers()["setpoint"]))  #> 19.5
```

### Which one to use

| Method | You work with | It adds checks on | Use it for |
| ------ | ------------- | ----------------- | ---------- |
| [1. Simple data types](#simple-data-types-in-detail) | `client.read_u16(...)` | The protocol and data types | Scripts, exploring a device |
| [2. Registers](#registers-in-detail) | `client.read(SETPOINT)` | The meaning of a value | A few values, chosen at runtime |
| [3. Specifications](#specifications-in-detail) | `client.read(Boiler)` | The description as a whole | Applications that use many values |

Each one is built on the one before it, so **the checks add up**: a specification also has all the checks of
registers and simple data types. You can mix them freely on the same client. If you are not sure, start with a
specification for an application, and with simple data types for anything else.

If you need full control over what is sent, you can also create the
[requests and responses](guide/requests.md) of the protocol yourself.

### What do you want to read?

| To read | Simple data types | Registers and specifications |
| ------- | ----------------- | ---------------------------- |
| A number | `read_u16(0)`, `read_f32(0)` | `Register(address=0, dtype="f32")` |
| Several numbers in a row | `read_f32s(0, count=3)` | `read_block(register, count=3)`, or several fields |
| A scaled number | Scale it yourself | `Register(address=0, gain=10)` |
| An input register | `read_u16(0, table="input")` | `Register(address=0, table="input")` |
| Text or bytes | `read_str(0, quantity=8)`, `read_bytes(0, quantity=3)` | `String(address=0, quantity=8)`, `Bytes(address=0, quantity=3)` |
| Bits of a register | `read_bits(0)` | A `Flag` as [enum](guide/registers.md#enums) |
| A coil or discrete input | `read_coils(0)`, `read_discrete_inputs(0)` | `Coil(address=0)`, `DiscreteInput(address=0)` |
| Values of different types at once | Several requests | A [specification](guide/specifications.md) |

To read a value without writing any code, use the [command line](guide/cli.md).

## Simple data types in detail

The client has a method for each data type, and for each function code of the protocol:

```py
await client.write_u16s(address=0, data=215)
print(await client.read_u16(address=0) / 10)  #> 21.5

print(await client.read_f32(address=0, table="input"))  #> 1234.5
```

They use holding registers, unless you read with `table="input"`.

Use `read_f32s` to read several floats at once, and `read_str`, `read_bytes` or `read_bits` for data
that is not a number.

The [`byteorder`, `wordorder`](guide/client.md#byte-and-word-order) and
[`addressing`](guide/client.md#addressing) are options of the client, so you set those once instead
of handling them for every value. See [Client](guide/client.md) for all the methods.

### What it checks

**When writing**, each value should fit its data type:

```py
await client.write_u16s(address=0, data=70000)  # raises struct.error
await client.write_u16s(address=0, data=21.5)  # raises struct.error
await client.write_f32s(address=1, data=1e40)  # raises OverflowError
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
values as registers.

## Registers in detail

A [`Register`](guide/registers.md) describes a single value: where it is, how it is stored, and
which values are allowed. After that, you only work with the real value:

```py
from aiomb import Register

SETPOINT = Register(address=0, gain=10, min=5, max=80)
ENERGY = Register(address=0, dtype="f32", table="input")

await client.write(SETPOINT, 21.5)  # stored as 215
print(await client.read(SETPOINT))  #> 21.5
print(await client.read(ENERGY))  #> 1234.5
```

[`String` and `Bytes`](guide/registers.md#text-and-bytes) do the same for data that is not a number, and
[`Coil` and `DiscreteInput`](guide/registers.md#coils-and-discrete-inputs) for single bits.

### What it adds

**When you create a `Register`**, that the description is possible:

```py
Register(address=0, dtype="u15")  # raises ValueError
Register(address=0, min=80, max=5)  # raises ValueError
Register(address=0, dtype="u16", nan=70000)  # raises ValueError
```

This also covers a `gain` of 0, and an [enum](guide/registers.md#enums) with members that do not
fit the `dtype`. The address is only checked when you use it, as it depends on the `addressing`
of the client.

**When writing**, that the value is allowed. If it is not, nothing is sent:

```py
await client.write(SETPOINT, 90)  # raises ValueError
await client.write(SETPOINT, None)  # raises ValueError
await client.write(ENERGY, 0.0)  # raises ValueError
```

- The value is within `min` and `max`, is one of `allowed`, and is a member of the `enum`.
- `None` is only accepted by a register with a `nan`, the stored value that means "no value".
  A normal number that would be stored as that same value is refused.
- Input registers and discrete inputs are read-only.
- Text is not too long, and bytes have exactly the right length.
- Coils only accept `True` and `False`.

**When reading, the limits are deliberately not checked.** If a device reports a setpoint of 90,
you want to know that, instead of getting an error:

```py
await client.write_u16s(address=0, data=900)  # does not know the limits
print(await client.read(SETPOINT))  #> 90.0
```

Type checkers also know which type of value a register has, such as `float | None` if it has a
`nan`.

!!! warning "Not checked"

    How registers relate to each other. Two of them can use the same address by mistake, and
    each is read and written with a request of its own.

### When to use it

- You need a few values of a device, or read them at different times or intervals.
- The registers are only known at runtime, such as when they come from a configuration file.
- You write a single setting, for which a class would be too much.

## Specifications in detail

A [`Specification`](guide/specifications.md) describes all the values of a device as a class.
You read and write them together, as normal attributes. To keep it short, this one leaves out the
model of the boiler:

```py
from typing import Annotated

from aiomb import Specification


class Boiler(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, min=5, max=80)]
    pump: Annotated[bool, Coil(address=0)]
    energy: Annotated[float, Register(address=0, dtype="f32", table="input")]


boiler = await client.read(Boiler)
print(boiler)  #> Boiler(setpoint=90.0, pump=False, energy=1234.5)

boiler.setpoint = 21.5
await client.write(boiler, only=["setpoint"])
```

Values that are next to each other in the same table are combined into as few requests as possible. Here, each
value is in a different table, so this takes three requests. Fields can also follow each other without repeating their address, and a specification can contain
[others](guide/specifications.md#nesting), such as the three phases of a meter.

### What it adds

**When you define the class**, that the types of the fields match their registers. These mistakes
appear when your program starts, instead of when it reads the value:

```py
class Scaled(Specification):
    setpoint: Annotated[int, Register(address=0, gain=10)]  # raises TypeError


class Missing(Specification):
    outdoor: Annotated[float, Register(address=0, nan=0xFFFF)]  # raises TypeError
```

The first should be a `float` since it is scaled, and the second a `float | None` since it can be
missing. Repeated parts that overlap, and an odd number of 8-bit values, are refused as well.

**When writing**, all values are checked and converted before the first request is sent. One invalid
value means that nothing is written:

```py
boiler.setpoint = 90
boiler.pump = True
await client.write(boiler, only=["setpoint", "pump"])  # raises ValueError
print(await client.read(PUMP))  #> False
```

It also checks that the names in `only` exist, that lists still have the right length, and that you
do not write read-only fields. A specification with read-only fields, like this one, can only be written
with `only`.

**Whenever you want**, with `validate()`. As with registers, reading does not check the limits, so
use this if you want to know whether a device returned valid values. The error lists every invalid
field:

```py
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

If you also need JSON, custom rules or conversion of untrusted input, specifications work with
[Pydantic](guide/pydantic.md).

## Which one catches which mistake

| Mistake | Simple data types | Registers | Specifications |
| --- | --- | --- | --- |
| Too many registers, or an impossible address | Yes | Yes | Yes |
| A response that does not belong to the request | Yes | Yes | Yes |
| A value that does not fit its data type | Yes | Yes | Yes |
| Writing a value outside the limits of the device | No | Yes | Yes |
| Writing the special value for "missing" by accident | No | Yes | Yes |
| A type hint that contradicts the register | No | By a type checker | Yes |
| A wrong address, data type or scale in your code | No | No | No |

Nothing can catch the last one, as only the manual of the device has the answer. Registers and specifications
do help, since you describe each value once. To check a description, read a value that you can
also see on the display of the device.

## Combining them

All methods share one client, so you can use a specification for most of your application, and something
simpler where it fits better. `registers()` gives you the registers of a specification, for example to read one
value more often than the others:

```py
registers = Boiler.registers()
print(await client.read(registers["energy"]))  #> 1234.5
```

A specification can also be [served](guide/server.md#serving-a-specification), including its limits.
