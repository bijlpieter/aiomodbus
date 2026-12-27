# Server

There are several ways to make a server:

| You want to | Use |
| ----------- | --- |
| Share registers and coils, without dealing with Modbus | [`AIOModbusMemoryServer`](#keeping-values-in-memory) |
| Share the values of a class that describes the device | [`AIOModbusSpecificationServer`](#serving-a-specification) |
| Answer each request yourself, for example from a database | [`AIOModbusServer`](#answering-requests-yourself) |
| Pass requests on to other devices | [`AIOModbusProxy`](proxy.md) |
| Have something to test a client with | [`AIOModbusDummy`](#testing-without-a-device) |

## Keeping values in memory

`AIOModbusMemoryServer` keeps all registers and coils in memory. Clients can read and write them, and so can your
own code:

```py
import asyncio

from aiomb import AIOModbusMemoryServer


async def main():
    server = AIOModbusMemoryServer(
        port=5020,
        holding=range(0, 100),
        input=[range(0, 20), range(100, 110)],
        coils=range(0, 8),
    )
    server.holding.write_f32(10, 20.0)  # a setpoint
    async with server:
        while True:
            setpoint = server.holding.read_f32(10)  # may be changed by a client
            server.input.write_f32(0, setpoint - 0.5)
            server.coils[0] = setpoint > 25
            await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
```

There is a memory for each table: `holding`, `input`, `coils` and `discrete`. You can change all of them, clients
can only write to `holding` and `coils`.

```py
from aiomb import Register

server = AIOModbusMemoryServer()

# Registers have the methods of the client, but you do not await them
server.input.write_f32(0, 21.5)
server.input.write_i16s(2, [-5, 7, 12])
print(server.input.read_i16s(2, count=3))  #> (-5, 7, 12)

# A single unsigned register
server.holding[5] = 215
print(server.holding[5])  #> 215

# With scaling and limits
SETPOINT = Register(address=5, gain=10, max=80)
print(server.holding.read(SETPOINT))  #> 21.5
server.holding.write(SETPOINT, 90)  # raises ValueError

# The bytes of register 5, as they are sent
print(bytes(server.holding.data[10:12]).hex(" "))  #> 00 d7

# Coils and discrete inputs work like a list
server.coils[3] = True
server.discrete[0:4] = [True, False, True, True]
print(server.discrete[2:4])  #> [True, True]
```

- **Ranges** limit what clients can use, other addresses raise an `IllegalDataAddressException`. If you give the
  ranges of any table, clients cannot use the tables without ranges. If you give none at all, they can use
  everything. Your own code can always use all addresses.
- **`byteorder`, `wordorder` and `addressing`** work as in the [client](client.md#byte-and-word-order). The
  `addressing` also applies to the ranges.
- **Values that belong together** should be written without an `await` in between. A client never sees a part of
  them then, if it reads them with one request. The memory is not meant to be changed from other threads.
- Everything starts at `0` or `False`, and is lost when your program stops. All unit IDs share the same memory.

### Bits in registers

`write_register_bits` changes some bits of a register, and `read_register_bits` returns all of them, as in the
[client](client.md#some-bits-of-a-register). There is no method to toggle a bit, but the operators of Python work too:

```py
server.holding[20] = 0b1010_0001
server.holding.write_register_bits(20, {3: True, 7: False})
print(server.holding.read_register_bits(20)[:4])  #> [True, False, False, True]

server.holding[20] ^= 1 << 0  # toggle bit 0
print(bin(server.holding[20]))  #> 0b101000

server.coils[3] = not server.coils[3]  # a coil is a single bit
```

If each bit has a meaning, use a `Flag` as [enum](registers.md#enums):

```py
from enum import Flag


class Status(Flag):
    RUNNING = 1
    ALARM = 8


STATUS = Register(address=21, enum=Status)

server.holding.write(STATUS, Status.RUNNING)
server.holding.write(STATUS, server.holding.read(STATUS) | Status.ALARM)
print(server.holding[21])  #> 9
```

### Responding to writes

Override `on_write_registers` or `on_write_coils` to do something when a client writes, or to refuse it:

```py
from aiomb.exception import IllegalDataValueException
from aiomb.memory import RegisterMemory


class Thermostat(AIOModbusMemoryServer):
    async def on_write_registers(
        self, addresses: range, new: RegisterMemory, uid: int
    ) -> None:
        old_setpoint, setpoint = self.holding.read_f32(10), new.read_f32(10)
        if setpoint > 80:
            raise IllegalDataValueException()
        if setpoint != old_setpoint:
            print(f"Setpoint changes from {old_setpoint} to {setpoint}")
```

Registers are written one at a time, so other clients wait until `on_write_registers` is done. Do not write to the
server itself with a client in there: it would wait for its own request, and fail after the `handle_timeout`. Change
`self.holding` instead.

These are called just before the values are stored. `new` is a copy of the memory that already has the new
values, while `self.holding` still has the old ones. If you raise a [Modbus exception](errors.md), nothing is
stored and the client gets that error.

`addresses` are all the addresses that the client wrote, also if they keep the same value. Compare `new` with the
memory to find out which ones change:

```py
from aiomb.memory import BitMemory


class ChangeLogger(AIOModbusMemoryServer):
    async def on_write_registers(
        self, addresses: range, new: RegisterMemory, uid: int
    ) -> None:
        changed = [a for a in addresses if new[a] != self.holding[a]]
        print(f"Changed registers: {changed}")

    async def on_write_coils(self, addresses: range, new: BitMemory, uid: int) -> None:
        changed = {a: new[a] for a in addresses if new[a] != self.coils[a]}
        print(f"Changed coils: {changed}")
```

For a value that takes up several registers, compare the value itself, as the thermostat does. Often only some of its
registers change, and a client can also write just one of them.

To work with names instead of addresses, [serve a specification](#serving-a-specification).

## Answering requests yourself

Subclass `AIOModbusServer`, and override the methods for the requests that you want to support:

```py
import asyncio
import struct

from aiomb import AIOModbusServer
from aiomb.exception import IllegalDataAddressException


class MyServer(AIOModbusServer):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.registers = bytearray(200)  # 100 registers of 2 bytes

    async def read_holding_registers_request(
        self, address: int, quantity: int, uid: int
    ) -> bytes:
        if address + quantity > 100:
            raise IllegalDataAddressException()
        return bytes(self.registers[2 * address : 2 * (address + quantity)])

    async def write_multiple_registers_request(
        self, address: int, values: bytes, uid: int
    ) -> None:
        if 2 * address + len(values) > 200:
            raise IllegalDataAddressException()
        self.registers[2 * address : 2 * address + len(values)] = values

    async def read_input_registers_request(
        self, address: int, quantity: int, uid: int
    ) -> bytes:
        if (address, quantity) != (0, 2):
            raise IllegalDataAddressException()
        return struct.pack(">f", 21.5)  # A temperature


if __name__ == "__main__":
    asyncio.run(MyServer(host="127.0.0.1", port=5020).serve_forever())
```

There is a method for each function code. They all have `_request` at the end of their name, and also receive
the unit ID as `uid`:

| Code | Method                             | Arguments             | Returns      |
| ---- | ---------------------------------- | --------------------- | ------------ |
| 1    | `read_coils_request`               | `address`, `quantity` | `list[bool]` |
| 2    | `read_discrete_inputs_request`     | `address`, `quantity` | `list[bool]` |
| 3    | `read_holding_registers_request`   | `address`, `quantity` | `bytes`      |
| 4    | `read_input_registers_request`     | `address`, `quantity` | `bytes`      |
| 5    | `write_single_coil_request`        | `address`, `value`: a `bool` | `None` |
| 6    | `write_single_register_request`    | `address`, `value`: 2 `bytes` | `None` |
| 15   | `write_multiple_coils_request`     | `address`, `values`: a `list[bool]` | `None` |
| 16   | `write_multiple_registers_request` | `address`, `values`: `bytes` | `None` |
| 22   | `mask_write_register_request`      | `address`, `and_mask`, `or_mask` | `None` |

- Return exactly `quantity` values, or 2 bytes for each register.
- The methods to write a single value call the ones for multiple values, so you normally only need the latter.
- `mask_write_register_request` changes some bits of a register. By default it reads the register and writes the result
  with the other methods, so you normally do not need it. If your methods `await` something, another client can
  write in between; override it if your storage can change bits in one step.
- Addresses are zero-based, as they are sent.
- Raise a [Modbus exception](errors.md) to send that error to the client. Any other exception,
  a result with the wrong length or a timeout is sent as `ServerDeviceFailureException`.
- Invalid requests and unsupported function codes are answered for you.

Methods that you do not override raise an `IllegalDataAddressException`. Use `unimplemented="zeros"` to return
`0` or `False` instead, and to confirm but ignore writes:

```py
from aiomb import AIOModbusClient

async with AIOModbusServer(port=0, unimplemented="zeros") as server:
    async with AIOModbusClient(host="127.0.0.1", port=server.port) as client:
        print(await client.read_u16s(address=0, count=3))  #> (0, 0, 0)
```

## Running a server

Use `serve_forever()` to run until cancelled, `async with server:` to run it alongside other
code, or `serve()` and `close()` for manual control.

While it runs, `server.clients` lists the IP address and port of each connected client, and
`server.port` is the port that it listens on. The latter is useful in tests: with `port=0`, the system picks
a free port.

```py
from aiomb import AIOModbusClient, AIOModbusDummy

async with AIOModbusDummy(port=0) as server:
    async with AIOModbusClient(host="127.0.0.1", port=server.port) as client:
        await client.read_coils(address=0)
        print(len(server.clients))  #> 1
```

| Argument         | Default       | Description                                            |
| ---------------- | ------------- | ------------------------------------------------------ |
| `host`           | `"127.0.0.1"` | Interface to listen on; `"0.0.0.0"` for all IPv4 interfaces |
| `port`           | `502`         | TCP port, or `0` for a free one; ports below 1024 may need elevated privileges |
| `read_timeout`   | `10.0`        | Seconds to wait for a request; also disconnects idle clients |
| `handle_timeout` | `10.0`        | Seconds `handle` may take                              |
| `write_timeout`  | `10.0`        | Seconds sending the response may take                  |
| `total_timeout`  | `20.0`        | Seconds for a whole request cycle, including waiting for it |
| `unimplemented`  | `"error"`     | What methods do that are not overridden, or `"zeros"`  |

Pass everything except `host` and `port` by name.

Modbus TCP has no authentication or encryption, so only expose a server on networks you
trust.

## Handling request objects

All requests go through `handle`, which calls the methods above. Override it to do something for every request,
such as checking the unit ID, and use `super().handle` to continue:

```py
from aiomb.exception import IllegalFunctionException
from aiomb.functions import ModbusRequest, ModbusResponse


class OneUnitServer(MyServer):
    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        if uid != 1:
            raise IllegalFunctionException()
        return await super().handle(request, uid)
```

For full control, create the response yourself. The [requests](requests.md) are objects with an address, and a
quantity or values:

```py
import struct

from aiomb import AIOModbusServer
from aiomb.exception import IllegalDataAddressException, IllegalFunctionException
from aiomb.functions import (
    ModbusRequest,
    ModbusResponse,
    ReadHoldingRegisters,
    WriteSingleRegister,
)


class CustomServer(AIOModbusServer):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.registers = [0] * 100

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        match request:
            case ReadHoldingRegisters():
                if request.address + request.quantity > len(self.registers):
                    raise IllegalDataAddressException()
                values = [self.registers[address] for address in request.range()]
                return request.make_response(struct.pack(f">{len(values)}H", *values))
            case WriteSingleRegister():
                if request.address >= len(self.registers):
                    raise IllegalDataAddressException()
                self.registers[request.address] = request.to_int()
                return request.expected_response()
        raise IllegalFunctionException()
```

- For reads, `request.make_response(values)` builds the matching response and checks its
  length. Pass a list of `bool` for coils and discrete inputs, or `bytes` for registers.
- For writes, `request.expected_response()` builds the confirmation.
- Errors work in the same way as above.

## Serving a specification

`AIOModbusSpecificationServer` serves the values of a [specification](specifications.md),
including the scaling:

```py
import asyncio
from typing import Annotated, Any

from aiomb import AIOModbusSpecificationServer, Register, Specification
from aiomb.exception import IllegalDataValueException


class Heater(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, max=80)]
    temperature: Annotated[float, Register(address=0, gain=10, table="input")]


class HeaterServer(AIOModbusSpecificationServer[Heater]):
    async def on_write(self, changes: dict[str, Any], uid: int) -> None:
        if changes["setpoint"] < self.values.temperature:
            raise IllegalDataValueException(message="This heater cannot cool")


async def main():
    heater = Heater(setpoint=20.0, temperature=18.5)
    async with HeaterServer(heater, port=5020) as server:
        while True:
            # Clients see changes right away, and what they write ends up in `values`
            difference = server.values.setpoint - server.values.temperature
            server.values.temperature += difference * 0.1
            await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
```

Pass the same `byteorder`, `wordorder` and `addressing` as the client uses. Orders that are set in the
specification itself apply to both. The other arguments are the timeouts of `AIOModbusServer`.

Overriding `on_write` is optional. It receives the new values by name, such as `"phases.0.voltage"`, before they
are stored. Raise a [Modbus exception](errors.md) to refuse them all.

| A client...                                      | Result                                     |
| ------------------------------------------------ | ------------------------------------------ |
| Reads part of a value, such as half of an `f32`  | Gets the registers it asked for            |
| Writes part of a value                           | `IllegalDataAddressException`              |
| Reads or writes an address that is not described | `IllegalDataAddressException`              |
| Writes a value outside of the limits or enum, or invalid text | `IllegalDataValueException`   |
| Reads a gap of at most the `max_gap` of the class | Gets `0` or `False` for the gap           |

A refused write changes nothing, also if only one of its values is the problem. If your
code sets a value that does not fit its register or is outside of its limits, clients that read it get a
`ServerDeviceFailureException` and the server logs the error.

## Testing without a device

`AIOModbusDummy` is an [`AIOModbusMemoryServer`](#keeping-values-in-memory) that already has some values. Input
registers contain their own address, and discrete inputs are `True` for odd addresses. Holding registers and coils
start at `0` and `False`. Change `holding`, `input`, `coils` and `discrete` to get other values.

## Logging

The server logs to the standard `aiomb.server` logger:

```py
import logging

logging.basicConfig(level=logging.INFO)
```
