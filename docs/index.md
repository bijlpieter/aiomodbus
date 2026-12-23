# aiomb

A lightweight, asyncio-native Modbus TCP client and server for Python.

- **Typed reads and writes**: `write_f32s(...)` and `read_f32s(...)` instead of
  manual `struct` juggling.
- **Scaled values**: describe a register once, then read and write `230.56` while the
  device stores `23056`.
- **Device specifications**: describe a register map as a class, and read it in one call.
- **Concurrent requests** over a single connection, matched by transaction ID.
- **Configurable** byte order, word order and address offsets, set once on the client. Orders can also be set
  for a device or a single value.
- **Servers** that keep registers in memory, share a specification, or answer each request with your own code.
- **No dependencies** and fully type hinted.

Function codes `1`, `2`, `3`, `4`, `5`, `6`, `15` and `16` are supported, which covers all
the common read and write operations. Modbus RTU is not (yet) supported.

## Installation

Requires Python 3.12 or newer.

```
pip install aiomb
```

## Quick start

This runs a small in-memory server and talks to it, so you can try it without a device:

```py
import asyncio

from aiomb import AIOModbusClient, AIOModbusDummy


async def main():
    async with AIOModbusDummy(port=5020):
        async with AIOModbusClient(host="127.0.0.1", port=5020) as client:
            await client.write_f32s(address=100, data=[21.5, 48.0])

            print(await client.read_f32s(address=100, count=2))  # (21.5, 48.0)


asyncio.run(main())
```

## Where to go next

- The **[overview](overview.md)** compares the ways to read and write values, from simple data types to a
  class that describes your device. Start here to choose the one that fits.
- The guides cover each part in detail: the [client](guide/client.md),
  [registers](guide/registers.md), [specifications](guide/specifications.md),
  [servers](guide/server.md), the [proxy](guide/proxy.md),
  [errors](guide/errors.md) and the [command line](guide/cli.md).
- For full control over what is sent, use the [requests and responses](guide/requests.md) of the protocol.
- The [API reference](reference/client.md) lists every class and method.
