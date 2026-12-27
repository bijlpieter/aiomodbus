# aiomb

A lightweight, asyncio-native Modbus TCP client and server for Python.

## Read and write values directly

There is a method for each data type:

```py
await client.read_f32(address=100)  # a float
await client.read_u16s(address=0, count=10)  # several integers
await client.read_i32(address=4, table="input")  # from input registers
await client.read_str(address=20, quantity=8)  # text
await client.read_bit(address=0)  # a coil
await client.read_struct(address=30, format="2I4xf")  # different types at once

await client.write_f32(address=100, value=21.5)
await client.write_u16s(address=0, values=[1, 2, 3])
await client.write_single_coil(address=0, value=True)
```

The [client guide](https://bijlpieter.github.io/aiomodbus/guide/client/) lists all of them.

## Or describe the whole device

With a specification, you write down the registers and coils of a device once, as a class. After that, you only work
with names and Python types. It can model nested data, such as the compressor below, and repeated data, such as the
zones:

```py
from enum import Enum
from typing import Annotated

from aiomb import Base, Coil, Register, Specification


class Mode(Enum):
    OFF = 0
    HEATING = 1
    COOLING = 2


class Compressor(Specification):
    speed: Annotated[int, Register(address=0, dtype="u16")]
    power: Annotated[float, Register(address=1, dtype="f32")]
    energy: float  # directly after `power`, with the same settings


class Zone(Specification):
    temperature: Annotated[float, Register(address=0, dtype="f32")]
    setpoint: Annotated[float, Register(address=2, dtype="f32", min=5, max=30)]


class HeatPump(Specification):
    mode: Annotated[Mode, Register(address=0)]
    fan: Annotated[bool, Coil(address=0)]
    compressor: Annotated[Compressor, Base(100)]
    # Four zones, at 200, 210, 220 and 230
    zones: Annotated[list[Zone], Base(200, count=4, stride=10)]


heat_pump = await client.read(HeatPump)
print(heat_pump.compressor.power)
for zone in heat_pump.zones:
    print(zone.temperature, zone.setpoint)

heat_pump.mode = Mode.HEATING
heat_pump.zones[1].setpoint = 21.5
await client.write(heat_pump, only=["mode", "zones.1.setpoint"])
```

- Values that are next to each other are read with one request.
- Invalid values, such as a setpoint of 90, are refused before anything is sent.
- Your editor and type checker know every field.
- The same class can also [run as a server](https://bijlpieter.github.io/aiomodbus/guide/server/#serving-a-specification), to simulate the device.

The [specification guide](https://bijlpieter.github.io/aiomodbus/guide/specifications/) explains all options, including
[nested and repeated data](https://bijlpieter.github.io/aiomodbus/guide/specifications/#nesting).

## Features

- **Concurrent requests** over a single connection. By default they are sent one at a time, which works with every
  device. If yours can handle more, [raise `max_concurrent`](https://bijlpieter.github.io/aiomodbus/guide/client/#concurrent-requests): it can be much faster.
- **Reconnects** when needed, with the next request.
- **Any byte order, word order and address numbering**, for a whole device or a single value.
- **Servers** that keep registers in memory, share a specification, or answer each request with your own code.
- **A proxy** to share one or more devices, with routing by unit ID or your own rules.
- **A command line tool** to read, write and simulate a device without writing code.
- **No dependencies** and fully type hinted.

Function codes `1`, `2`, `3`, `4`, `5`, `6`, `15`, `16` and `22` are supported, which covers all the common read and write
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

The client and the server are built on the same request and response classes, which makes it easy to let them work
together. What a server receives, a client can send, and the response goes back the same way:

```py
from aiomb import AIOModbusServer
from aiomb.functions import ModbusRequest, ModbusResponse


class ForwardingServer(AIOModbusServer):
    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        print(f"Unit {uid}: {request}")
        return await client.request(request, uid=uid)
```

See [requests and responses](https://bijlpieter.github.io/aiomodbus/guide/requests/) for the details.

## Documentation

Start with the [overview](https://bijlpieter.github.io/aiomodbus/overview/),
which compares the ways to read and write values and when to use each. The guides cover the details:

- [Client](https://bijlpieter.github.io/aiomodbus/guide/client/): connection, data
  types, byte order, addressing and timeouts
- [Registers](https://bijlpieter.github.io/aiomodbus/guide/registers/): single values,
  with limits, missing values and enums
- [Specifications](https://bijlpieter.github.io/aiomodbus/guide/specifications/):
  describing a device as a class
- [Server](https://bijlpieter.github.io/aiomodbus/guide/server/): your own server,
  or one to test with
- [Proxy](https://bijlpieter.github.io/aiomodbus/guide/proxy/): passing requests on
  to one or more devices
- [Errors](https://bijlpieter.github.io/aiomodbus/guide/errors/): what can be raised,
  and when
- [Command line](https://bijlpieter.github.io/aiomodbus/guide/cli/): reading, writing
  and serving without code

## Development

The `--group` option needs pip 25.1 or newer.

```
pip install -e . --group dev --group docs
pytest
zensical serve
```

The last command shows the documentation as a website, including an API reference that is generated
from the docstrings.

## License

[MIT](https://github.com/bijlpieter/aiomodbus/blob/main/LICENSE)
