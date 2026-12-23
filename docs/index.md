# aiomb

A lightweight, asyncio-native Modbus TCP client and server for Python.

## Describe your device once

Write down the registers and coils of a device as a class. After that, you only work with names and Python types:

```py
from enum import Enum
from typing import Annotated

from aiomb import Coil, Register, Specification


class Mode(Enum):
    OFF = 0
    HEATING = 1
    COOLING = 2


class HeatPump(Specification):
    mode: Annotated[Mode, Register(address=0)]
    setpoint: Annotated[float, Register(address=1, dtype="f32", min=5, max=60)]
    power: Annotated[float, Register(address=10, dtype="f32")]
    energy: float  # directly after `power`, with the same settings
    fan: Annotated[bool, Coil(address=0)]


heat_pump = await client.read(HeatPump)
if heat_pump.mode is Mode.OFF:
    heat_pump.mode = Mode.HEATING
    heat_pump.setpoint = 21.5
    await client.write(heat_pump, only=["mode", "setpoint"])
```

- Values that are next to each other are read with one request.
- Invalid values, such as a setpoint of 90, are refused before anything is sent.
- Your editor and type checker know every field.
- A part that the device has several times is also [described only once](guide/specifications.md#repeated-blocks).
- The same class can also [run as a server](guide/server.md#serving-a-specification), to simulate the device.

## Or read and write values directly

There is a method for each data type, for scripts and for exploring a device:

```py
await client.read_f32(address=100)  # a float
await client.read_u16s(address=0, count=10)  # several integers
await client.read_i32(address=4, table="input")  # from input registers
await client.read_str(address=20, quantity=8)  # text
await client.read_bit(address=0)  # a coil

await client.write_f32(address=100, value=21.5)
await client.write_u16s(address=0, data=[1, 2, 3])
await client.write_single_coil(address=0, value=True)
```

The [client guide](guide/client.md) lists all of them.

## Features

- **Concurrent requests** over a single connection, which is opened again when needed.
- **Any byte order, word order and address numbering**, for a whole device or a single value.
- **Servers** that keep registers in memory, share a specification, or answer each request with your own code.
- **A proxy** to share one or more devices, with routing by unit ID or your own rules.
- **A command line tool** to read, write and simulate a device without writing code.
- **No dependencies** and fully type hinted.

Function codes `1`, `2`, `3`, `4`, `5`, `6`, `15` and `16` are supported, which covers all the common read and write
operations. Modbus RTU is not (yet) supported.

## Installation

Requires Python 3.12 or newer.

```
pip install aiomb
```

## Try it without a device

This complete program runs a small server in memory, and talks to it:

```py
import asyncio

from aiomb import AIOModbusClient, AIOModbusDummy


async def main():
    async with (
        AIOModbusDummy(port=5020),
        AIOModbusClient(host="127.0.0.1", port=5020) as client,
    ):
        await client.write_f32(address=100, value=21.5)
        print(await client.read_f32(address=100))  # 21.5


asyncio.run(main())
```

Or use the command line, with each command in its own terminal:

```
aiomb serve
aiomb read 127.0.0.1:5020 100 --type f32
```

## Low-level control

If you need to decide exactly what is sent, you can also work with the protocol itself. There is a method for each
function code, and you can create the requests yourself:

```py
from aiomb.functions import ReadHoldingRegisters

response = await client.read_holding_registers(address=0, quantity=2)
print(response.values.hex(" "))  #> 00 01 00 02

request = ReadHoldingRegisters(address=0, quantity=2)
print(request.to_bytes().hex(" "))  #> 03 00 00 00 02
response = await client.request(request)
```

Your own server or proxy can handle these same objects. See
[requests and responses](guide/requests.md).

## Where to go next

- The **[overview](overview.md)** compares the ways to read and write values, from simple data types to a
  class that describes your device. Start here to choose the one that fits.
- The guides cover each part in detail: the [client](guide/client.md),
  [registers](guide/registers.md), [specifications](guide/specifications.md),
  [servers](guide/server.md), the [proxy](guide/proxy.md),
  [errors](guide/errors.md) and the [command line](guide/cli.md).
- The [API reference](reference/client.md) lists every class and method.
