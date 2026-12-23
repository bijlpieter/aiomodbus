# Overview

With `aiomb`, you can read and write values at four levels, from the exact bytes of the protocol up to a
class that describes a whole device. This page shows them side by side, and then explains for each one what
it checks and when to use it.

## Ways to read and write

The examples on this page use a boiler with these values:

| Address | Value       | Stored as                                      |
| ------- | ----------- | ---------------------------------------------- |
| Holding register 0        | Setpoint    | `u16` in tenths of a degree, between 5 and 80 °C |
| Holding registers 1 and 2 | Energy used | `f32` in kWh                     |
| Holding registers 10 to 13 | Model      | Text of at most 8 characters     |
| Coil 0                    | Pump        | On or off                        |

They assume that they run in an `async` function with a connected `client`. A comment such as `#> 21.5` shows
what a line prints, and `# raises ValueError` marks a line that fails.

### 1. Requests and responses

You choose the request, and convert the bytes yourself:

```py
import struct

from aiomb.functions import (
    ReadCoils,
    ReadHoldingRegisters,
    WriteMultipleRegisters,
    WriteSingleCoil,
)

# Write the setpoint, 21.5 degrees is stored as 215
await client.request(WriteMultipleRegisters(address=0, values=struct.pack(">H", 215)))

# Read it again
response = await client.request(ReadHoldingRegisters(address=0, quantity=1))
print(struct.unpack(">H", response.values)[0] / 10)  #> 21.5

# Read the setpoint and the energy with one request
response = await client.request(ReadHoldingRegisters(address=0, quantity=3))
print(struct.unpack(">Hf", response.values))  #> (215, 0.0)

# Turn on the pump, and check it
await client.request(WriteSingleCoil(address=0, value=True))
response = await client.request(ReadCoils(address=0, quantity=1))
print(response.values)  #> [True]
```

### 2. Simple data types

There is a method for each data type, so you only scale the values:

```py
# Write and read the setpoint
await client.write_u16s(address=0, data=round(21.5 * 10))
print(await client.read_u16(address=0) / 10)  #> 21.5

# Other data types
await client.write_f32s(address=1, data=1234.5)
print(await client.read_f32(address=1))  #> 1234.5

# Several values in a row, such as the setpoints of 3 rooms
await client.write_u16s(address=20, data=[195, 200, 210])
print(await client.read_u16s(address=20, count=3))  #> (195, 200, 210)

# Text
await client.write_multiple_registers(address=10, values=b"B-200\0\0\0")
print(await client.read_str(address=10, quantity=4))  #> B-200

# Coils
await client.write_single_coil(address=0, value=True)
print((await client.read_coils(address=0)).values)  #> [True]

# Input registers
print(await client.read_u16(address=7, table="input"))  #> 7
```

### 3. Registers

Describe each value once. After that, you only use its name:

```py
from aiomb import Coil, Register, String

SETPOINT = Register(address=0, gain=10, min=5, max=80)
ENERGY = Register(address=1, dtype="f32")
MODEL = String(address=10, quantity=4)
PUMP = Coil(address=0)

# Write and read the setpoint, without scaling it yourself
await client.write(SETPOINT, 21.5)
print(await client.read(SETPOINT))  #> 21.5

# A value outside the limits is not sent
await client.write(SETPOINT, 90)  # raises ValueError

# Other types of values work the same way
print(await client.read(ENERGY))  #> 1234.5
print(await client.read(MODEL))  #> B-200
await client.write(PUMP, True)

# Several values in a row
ROOMS = Register(address=20, gain=10)
await client.write(ROOMS, [19.5, 20, 21])
print(await client.read_block(ROOMS, count=3))  #> (19.5, 20.0, 21.0)
```

### 4. Specifications

Describe the whole device once, and read all its values together:

```py
from typing import Annotated

from aiomb import Specification


class Boiler(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, min=5, max=80)]
    energy: Annotated[float, Register(address=1, dtype="f32")]
    model: Annotated[str, String(address=10, quantity=4)]
    pump: Annotated[bool, Coil(address=0)]


# Read everything
boiler = await client.read(Boiler)
print(boiler)  #> Boiler(setpoint=21.5, energy=1234.5, model='B-200', pump=True)

# Change some of the values
boiler.setpoint = 19.5
boiler.pump = False
await client.write(boiler, only=["setpoint", "pump"])

# Invalid values are refused before anything is sent
boiler.setpoint = 90
await client.write(boiler)  # raises ValueError

# Read a single value of the device
print(await client.read(Boiler.registers()["setpoint"]))  #> 19.5
```

### Which one to use

| Level | You work with | It adds checks on | Use it for |
| ----- | ------------- | ----------------- | ---------- |
| [1. Requests and responses](#level-1-requests-and-responses) | `ReadHoldingRegisters(...)` and bytes | The protocol | Servers, gateways, protocol tests |
| [2. Simple data types](#level-2-simple-data-types) | `client.read_u16(...)` | The size and range of data types | Scripts, exploring a device |
| [3. Registers](#level-3-registers) | `client.read(SETPOINT)` | The meaning of a value | A few values, chosen at runtime |
| [4. Specifications](#level-4-specifications) | `client.read(Boiler)` | The description as a whole | Applications that use many values |

Each level is built on the one before it, so **the checks add up**: a specification also has
all the checks of levels 1 to 3. You can mix them freely on the same client. If you are not sure, start with a
specification for an application, and with simple data types for anything else.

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

## Level 1: requests and responses

Each function code has a request class and a response class in
[`aiomb.functions`](reference/requests.md). They convert between Python objects and the bytes
of the protocol, and do not need a connection:

```py
import struct

from aiomb.functions import ReadHoldingRegisters, WriteMultipleRegisters

request = ReadHoldingRegisters(address=1, quantity=2)
print(request.to_bytes().hex(" "))  #> 03 00 01 00 02

response = request.decode_response(bytes.fromhex("03 04 41 ac 00 00"))
print(response.values.hex(" "))  #> 41 ac 00 00
print(struct.unpack(">f", response.values))  #> (21.5,)
```

To send a request, pass it to `client.request`. The client adds the header, waits for the
response that belongs to it, and decodes it:

```py
# 21.5 degrees is stored as 215
await client.request(WriteMultipleRegisters(address=0, values=struct.pack(">H", 215)))

response = await client.request(ReadHoldingRegisters(address=0, quantity=1))
print(struct.unpack(">H", response.values))  #> (215,)
```

You do everything else yourself. The address is sent as it is, so the `addressing` of the
client does not apply, and neither do its `byteorder` and `wordorder`.

### What it checks

**When you create a request**, that the protocol allows it. An invalid one is never sent:

```py
ReadHoldingRegisters(address=0, quantity=126)  # raises IllegalDataValueException
ReadHoldingRegisters(address=0xFFFF, quantity=2)  # raises IllegalDataAddressException
WriteMultipleRegisters(address=0, values=b"abc")  # raises IllegalDataValueException
```

- The quantity is within the limits of the function code.
- All addresses are between 0 and 65535, including the last one.
- Registers consist of 2 bytes each.

**When a response is decoded**, that it answers the request:

```py
request = ReadHoldingRegisters(address=1, quantity=2)

# The device returned an error
request.decode_response(bytes.fromhex("83 02"))  # raises IllegalDataAddressException

# One register, instead of the two that were requested
request.decode_response(bytes.fromhex("03 02 00 d7"))  # raises ServerResponseError
```

- Error responses are raised, as the exception that belongs to the [error code](guide/errors.md).
- The function code, the length and the number of values match the request.
- A write is confirmed with the same address, and the same value or quantity.

**When you use `client.request`**, also that the response has the right transaction ID and unit
ID, and arrives within the `timeout`.

!!! warning "Not checked"

    What the bytes mean. Packing a value with the wrong type, scale or byte order gives a
    perfectly valid request.

### When to use it

- You write a [server](guide/server.md): its `handle` method receives these request objects.
- You build a gateway or proxy that passes requests on without knowing what they mean.
- You test how a device responds to a specific request, or decode captured traffic.
- You need a specific function code, or data in a format that the other levels do not support.

## Level 2: simple data types

The client has a method for each function code, and for each data type. These create the
requests of level 1 for you:

```py
await client.write_u16s(address=0, data=215)
await client.write_f32s(address=1, data=1234.5)

print(await client.read_u16(address=0) / 10)  #> 21.5
print(await client.read_f32(address=1))  #> 1234.5
```

Use `read_f32s` to read several floats at once, and `read_str`, `read_bytes` or `read_bits` for data
that is not a number.

The [`byteorder`, `wordorder`](guide/client.md#byte-and-word-order) and
[`addressing`](guide/client.md#addressing) of the client now apply, so you set those once
instead of handling them for every value. See [Client](guide/client.md) for all the methods.

### What it adds

**When writing**, that each value fits its data type:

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

!!! warning "Not checked"

    - Whether it is the *right* data type. Two registers with a float can also be read as a
      `u32` or two `u16`s, which gives a wrong number instead of an error.
    - Whether the value makes sense. This level does not know that the setpoint is stored in
      tenths of a degree, or that it is at most 80 °C.

### When to use it

- You explore a device, and try out which data type and word order give a sensible value.
- You write a short script, or read only a few values that are not scaled.
- The data is not a fixed list of values, such as text or a block of raw measurements.

Once you find yourself repeating addresses, or writing `/ 10` in several places, move to the
next level.

## Level 3: registers

A [`Register`](guide/registers.md) describes a single value: where it is, how it is stored, and
which values are allowed. After that, you only work with the real value:

```py
from aiomb import Register

SETPOINT = Register(address=0, gain=10, min=5, max=80)
ENERGY = Register(address=1, dtype="f32")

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
await client.write(Register(address=0, table="input"), 1)  # raises ValueError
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
await client.write_u16s(address=0, data=900)  # level 2 does not know the limits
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

## Level 4: specifications

A [`Specification`](guide/specifications.md) describes all the values of a device as a class.
You read and write them together, as normal attributes. To keep it short, this one only has the first two
values of the boiler:

```py
from typing import Annotated

from aiomb import Specification


class Boiler(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, min=5, max=80)]
    energy: Annotated[float, Register(address=1, dtype="f32")]


boiler = await client.read(Boiler)  # one request, for all 3 registers
print(boiler)  #> Boiler(setpoint=90.0, energy=1234.5)

boiler.setpoint = 21.5
await client.write(boiler, only=["setpoint"])
```

Values that are next to each other are combined into as few requests as possible. Fields can also
follow each other without repeating their address, and a specification can contain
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
boiler.energy = 0.0
await client.write(boiler)  # raises ValueError
print(await client.read(ENERGY))  #> 1234.5
```

It also checks that the names in `only` exist, that lists still have the right length, and that you
do not write read-only fields.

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

## Which level catches which mistake

| Mistake                                         | Level 1 | Level 2 | Level 3 | Level 4 |
| ----------------------------------------------- | ------- | ------- | ------- | ------- |
| Too many registers, or an impossible address    | Yes     | Yes     | Yes     | Yes     |
| A response that does not belong to the request  | Yes     | Yes     | Yes     | Yes     |
| A value that does not fit its data type         | No      | Yes     | Yes     | Yes     |
| Reading too few registers for a data type       | No      | Cannot happen | Cannot happen | Cannot happen |
| Writing a value outside the limits of the device | No     | No      | Yes     | Yes     |
| Writing the special value for "missing" by accident | No  | No      | Yes     | Yes     |
| A type hint that contradicts the register       | No      | No      | By a type checker | Yes |
| A wrong address, data type or scale in your code | No     | No      | No      | No      |

No level can catch the last one, as only the manual of the device has the answer. Levels 3 and 4
do help, since you describe each value once. To check a description, read a value that you can
also see on the display of the device.

## Combining levels

The levels share one client, so you can use a specification for most of your application, and a
lower level where it fits better. `registers()` gives you the level 3 registers of a specification,
for example to read one value more often than the others:

```py
registers = Boiler.registers()
print(await client.read(registers["energy"]))  #> 1234.5
```

Servers have the same choice. With [`AIOModbusServer`](guide/server.md) you handle the requests of
level 1 yourself, and `AIOModbusSpecificationServer` serves a specification of level 4, including
its limits.
