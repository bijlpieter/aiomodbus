# aiomb

A lightweight, asyncio-native Modbus TCP client and server for Python.

- **Typed reads and writes**, instead of manual `struct` juggling.
- **Device specifications**: describe registers once as a class, with scaling, limits and enums.
- **Concurrent requests** over a single connection.
- **Configurable** byte order, word order and address offsets.
- **Servers** by overriding a single method, or directly from a specification.
- **A proxy** to share one or more devices, with routing by unit ID or your own rules.
- **No dependencies** and fully type hinted.

Function codes `1`, `2`, `3`, `4`, `5`, `6`, `15` and `16` are supported. Modbus RTU is not (yet)
supported.

## Installation

Requires Python 3.14 or newer.

```
pip install aiomb
```

## Quick start

This runs a small in-memory server and talks to it, so you can try it without a device:

```py
import asyncio
from typing import Annotated

from aiomb import AIOModbusClient, AIOModbusDummy, Register, Specification


class Boiler(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, min=5, max=80)]
    energy: Annotated[float, Register(address=1, dtype="f32")]


async def main():
    async with (
        AIOModbusDummy(port=5020),
        AIOModbusClient(host="127.0.0.1", port=5020) as client,
    ):
        # Simple data types
        await client.write_f32s(address=1, data=1234.5)
        print(await client.read_f32(address=1))  # 1234.5

        # A whole device, 21.5 is stored as 215
        await client.write(Boiler(setpoint=21.5, energy=0.0), only=["setpoint"])
        print(await client.read(Boiler))  # Boiler(setpoint=21.5, energy=1234.5)


asyncio.run(main())
```

There is also a small command line tool, for a quick test without writing code:

```
aiomb serve
aiomb read 127.0.0.1:5020 100 --type f32
```

## Documentation

Start with [levels of abstraction](https://github.com/bijlpieter/aiomodbus/blob/main/docs/levels.md),
which compares the ways to read and write values and when to use each. The guides cover the details:

- [Client](https://github.com/bijlpieter/aiomodbus/blob/main/docs/guide/client.md): connection, data
  types, byte order, addressing and timeouts
- [Registers](https://github.com/bijlpieter/aiomodbus/blob/main/docs/guide/registers.md): scaling,
  limits, missing values and enums
- [Specifications](https://github.com/bijlpieter/aiomodbus/blob/main/docs/guide/specifications.md):
  describing a device, also [with Pydantic](https://github.com/bijlpieter/aiomodbus/blob/main/docs/guide/pydantic.md)
- [Server](https://github.com/bijlpieter/aiomodbus/blob/main/docs/guide/server.md): your own server,
  or one to test with
- [Proxy](https://github.com/bijlpieter/aiomodbus/blob/main/docs/guide/proxy.md): passing requests on
  to one or more devices
- [Errors](https://github.com/bijlpieter/aiomodbus/blob/main/docs/guide/errors.md): what can be raised,
  and when
- [Command line](https://github.com/bijlpieter/aiomodbus/blob/main/docs/guide/cli.md): reading, writing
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
