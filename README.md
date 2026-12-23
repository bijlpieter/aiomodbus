# aiomb

A lightweight, asyncio-native Modbus TCP client and server for Python.

- **Typed reads and writes**: `write_f32s(...)` and `response.decode.to_f32()` instead of
  manual `struct` juggling.
- **Scaled values**: describe a register once, then read and write `230.56` while the
  device stores `23056`.
- **Device specifications**: describe a register map as a class, and read it in one call.
- **Concurrent requests** over a single connection, matched by transaction ID.
- **Configurable** byte order, word order and address offsets, set once on the client.
- **Servers** by overriding a single method, using the same request classes as the client.
- **No dependencies** and fully type hinted.

Function codes `1`, `2`, `3`, `4`, `5`, `6`, `15` and `16` are supported, which covers all
the common read and write operations. Modbus RTU is not (yet) supported.

**Contents:** [Installation](#installation) · [Quick start](#quick-start) ·
[Client](#client) · [Server](#server) · [Errors](#errors) ·
[Requests and responses](#requests-and-responses) ·
[Development](#development)

## Installation

Requires Python 3.14 or newer.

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

            response = await client.read_holding_registers(address=100, quantity=4)
            print(response.decode.to_f32s())  # (21.5, 48.0)


asyncio.run(main())
```

## Client

The snippets below assume they run inside an `async` function with a connected `client`.

### Options

| Argument     | Default        | Description                                                     |
| ------------ | -------------- | --------------------------------------------------------------- |
| `host`       | *(required)*   | Hostname or IP address of the server                            |
| `port`       | `502`          | TCP port                                                        |
| `uid`        | `1`            | Default unit ID; override it per request with `uid=...`         |
| `byteorder`  | `">"`          | See [byte and word order](#byte-and-word-order)                 |
| `wordorder`  | `">"`          | See [byte and word order](#byte-and-word-order)                 |
| `addressing` | `"zero-based"` | See [addressing](#addressing)                                   |
| `timeout`    | `10.0`         | Seconds a request may take, see [timeouts](#timeouts)           |

### Connection

`async with` connects on entry and closes on exit. You can also manage the connection
yourself with `connect()`, `close()`, `reconnect()` and `is_connected()`:

```py
client = AIOModbusClient(host="127.0.0.1", port=5020)
await client.connect()
try:
    await client.read_coils(address=0)
finally:
    await client.close()
```

If the connection was closed, by you or by the server, the next request opens a new one.

### Reading

| Method                                      | Reads             | Max quantity | Result            |
| ------------------------------------------- | ----------------- | ------------ | ----------------- |
| `read_coils(address, quantity=1)`             | Coils             | 2000         | `response.values` |
| `read_discrete_inputs(address, quantity=1)`   | Discrete inputs   | 2000         | `response.values` |
| `read_holding_registers(address, quantity=1)` | Holding registers | 125          | `response.decode` |
| `read_input_registers(address, quantity=1)`   | Input registers   | 125          | `response.decode` |

For coils and discrete inputs, `values` is a `list[bool]`. For registers, `values` holds
the raw `bytes` and `decode` converts them:

```py
coils = await client.read_coils(address=75, quantity=3)
print(coils.values)  # [False, False, False]

response = await client.read_holding_registers(address=100, quantity=2)
response.decode.to_f32()   # the 2 registers as one 32-bit float
response.decode.to_u16s()  # the same 2 registers as a tuple of 16-bit integers
```

The decoder has these methods:

| Type             | Single value                           | Tuple of values                            |
| ---------------- | -------------------------------------- | ------------------------------------------ |
| Signed integer   | `to_i8` `to_i16` `to_i32` `to_i64`     | `to_i8s` `to_i16s` `to_i32s` `to_i64s`     |
| Unsigned integer | `to_u8` `to_u16` `to_u32` `to_u64`     | `to_u8s` `to_u16s` `to_u32s` `to_u64s`     |
| Float            | `to_f16` `to_f32` `to_f64`             | `to_f16s` `to_f32s` `to_f64s`              |
| Complex          | `to_c64` `to_c128`                     | `to_c64s` `to_c128s`                       |
| Other            | `to_bytes` `to_str`                    | `to_bits` (a list)                         |

The data must match the type exactly. A register is 16 bits, so read 1 register for
`to_u16`, 2 for `to_f32`, 4 for `to_f64`, and so on. A mismatch raises an error.

For mixed types, use `like` with a [`struct` format](https://docs.python.org/3/library/struct.html#format-characters),
without a byte order prefix:

```py
response = await client.read_holding_registers(address=0, quantity=3)
status, temperature = response.decode.like("Hf")
```

### Writing

| Method                                      | Writes                                  | Max quantity  |
| ------------------------------------------- | --------------------------------------- | ------------- |
| `write_single_coil(address, value)`         | One `bool`                              | 1             |
| `write_multiple_coils(address, values)`     | A list of `bool`                        | 1968          |
| `write_single_register(address, value)`     | An `int`, a `float` (16-bit) or 2 `bytes` | 1           |
| `write_multiple_registers(address, values)` | Raw `bytes`, sent exactly as given      | 123 registers |

```py
await client.write_single_coil(address=75, value=True)
await client.write_multiple_coils(address=75, values=[True, False, True])
await client.write_single_register(address=123, value=42)
await client.write_multiple_registers(address=69, values=b"abcdefgh")
```

To write typed values to holding registers, pass one value or a sequence to:

| Type             | Methods                                            |
| ---------------- | -------------------------------------------------- |
| Signed integer   | `write_i8s` `write_i16s` `write_i32s` `write_i64s` |
| Unsigned integer | `write_u8s` `write_u16s` `write_u32s` `write_u64s` |
| Float            | `write_f16s` `write_f32s` `write_f64s`             |
| Complex          | `write_c64s` `write_c128s`                         |

```py
await client.write_u32s(address=10, data=123456)
await client.write_f32s(address=20, data=[1.5, 2.5, 3.5])
```

These always use function code 16. `write_i8s` and `write_u8s` need an even number of
values, since each register holds two.

### Scaled values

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
| `address` | *(required)* | Address of the first register, subject to [addressing](#addressing) |
| `dtype`   | `"u16"`      | `i8` `i16` `i32` `i64` `u8` `u16` `u32` `u64` `f16` `f32` `f64` `c64` `c128` |
| `gain`    | `1`          | The stored value is divided by this when reading                   |
| `offset`  | `0`          | Added after dividing when reading                                  |
| `table`   | `"holding"`  | `"holding"`, or `"input"` for (read-only) input registers          |
| `min`, `max`, `allowed` | `None` | See [limits](#limits-and-missing-values)                |
| `nan`     | `None`       | See [missing values](#limits-and-missing-values)                   |
| `enum`    | `None`       | See [enums](#enums)                                                |

In short, `value = raw / gain + offset`, and the reverse when writing. If the manual lists a
scale of `0.01`, use `gain=100`.

- Integer types are rounded to the nearest raw value when writing.
- Without a `gain` or `offset`, integer types are returned as an exact `int`.
- `i8` and `u8` need an even number of values, since each register holds two. Use
  `read_block`, and write a sequence.
- Writes always use function code 16.

### Limits and missing values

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
  [specification](#device-specifications), all values) if a device exceeds them.

### Enums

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

### Device specifications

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
`int` or an [enum](#enums) for integer dtypes without a `gain` or `offset`. A mistake in the specification raises
a `TypeError` when the class is defined.

`i8` and `u8` fields should come in pairs, since each register holds two.

**Limits and missing values.** These are copied to the following fields as well. If a register
has a `nan`, its fields should be typed as `float | None` or `int | None`:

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

**Coils and discrete inputs.** Annotate a `bool` with a `Coil` or `DiscreteInput`. The `bool`
fields after it follow directly, in the same way as registers:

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

**Writing.** Without `only`, `client.write(meter)` writes every field, including values that
may have changed on the device since you read them. Input registers and discrete inputs are
read-only, so a specification that contains any can only be written with `only`.

**Nesting.** A field can be another specification, to give the data structure. Annotate it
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

**Repeated blocks.** Instead of nesting, you can also pass a `base` when reading or writing,
which is added to every address:

```py
phases = [await client.read(Phase, base=base) for base in (100, 200, 300)]
await client.write(phases[1], base=200)
```

To use another offset for coils and discrete inputs, pass `base=Base(200, bits=8)`. The result
does not remember its `base` or `uid`, so pass the same ones when writing it back.

**Requests.** Adjacent values are read or written in one request of up to 123 registers, or
1968 coils or discrete inputs.
Any others take several requests, sent one after the other, so the device may change values in
between. If your device allows reading the unused addresses in between, set `max_gap` to read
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

**Single fields.** `Meter.registers()` returns the `Register` of each field by name, for use
with `client.read` and `client.write`. Nested fields have names like `"phase_1.voltage"`
or `"phases.0.voltage"`. `Pump.bits()` does the same for coils and discrete inputs.

### Using Pydantic

Specifications work with [Pydantic](https://docs.pydantic.dev), for example to convert them to
and from JSON or to use them in a `BaseModel`. It is not a dependency of `aiomb`, so install it
yourself if you need it:

```py
from pydantic import BaseModel, TypeAdapter


class Room(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, max=80)]
    temperature: Annotated[float | None, Register(address=1, gain=10, nan=0xFFFF)]


class Report(BaseModel):
    site: str
    room: Room


room = await client.read(Room)
print(Report(site="Office", room=room).model_dump_json())

adapter = TypeAdapter(Room)
room = adapter.validate_json('{"setpoint": 21.5, "temperature": null}')
await client.write(room)
```

Pydantic then also checks the limits of each `Register`, and raises its own `ValidationError`.
This includes values that you read from a device, which `client.read` itself does not check.
Limits are not part of the JSON schema that Pydantic generates.

You can add Pydantic's own rules, such as
`Annotated[float, Register(address=0), Field(multiple_of=0.5)]`. Unlike the settings of a
`Register`, these only apply to that field, and only when Pydantic validates it.

### Byte and word order

Modbus sends each register big-endian, but does not define how larger values are spread
over registers, so devices differ. Pick the combination that matches your device. For the
32-bit value `0xAABBCCDD`:

| `byteorder` | `wordorder` | Bytes on the wire | Commonly called          |
| ----------- | ----------- | ----------------- | ------------------------ |
| `">"`       | `">"`       | `AA BB CC DD`     | Big-endian (default)     |
| `">"`       | `"<"`       | `CC DD AA BB`     | Word-swapped             |
| `"<"`       | `">"`       | `DD CC BB AA`     | Little-endian            |
| `"<"`       | `"<"`       | `BB AA DD CC`     | Byte-swapped             |

Note that `wordorder="<"` swaps the words *relative to* `byteorder`.

```py
client = AIOModbusClient(host="127.0.0.1", port=5020, wordorder="<")
```

### Addressing

Device manuals number their registers in different ways. `addressing` sets the offset that
is subtracted from every address you pass:

| `addressing`          | Coils | Discrete inputs | Holding registers | Input registers |
| --------------------- | ----- | --------------- | ----------------- | --------------- |
| `"zero-based"`        | 0     | 0               | 0                 | 0               |
| `"one-based"`         | 1     | 1               | 1                 | 1               |
| `"prefix-convention"` | 1     | 10001           | 40001             | 30001           |

You can also pass your own offsets, in the same order as the columns above:

```py
client = AIOModbusClient(host="127.0.0.1", port=5020, addressing=(0, 0, 40001, 30001))
await client.read_holding_registers(address=40001)  # sent as address 0
```

### Concurrent requests

Requests can run concurrently on one client:

```py
coils, registers = await asyncio.gather(
    client.read_coils(address=0, quantity=8),
    client.read_holding_registers(address=0, quantity=4),
)
```

The bundled server handles the requests of each connection one at a time.

### Timeouts

A request that takes longer than the client's `timeout`, including the time to connect if
needed, raises a `TimeoutError`. Pass `timeout=None` to wait forever. For a shorter limit on
specific requests, use `asyncio.timeout`:

```py
async with asyncio.timeout(3):
    response = await client.read_holding_registers(address=0)
```

A request that times out or is cancelled does not affect other requests, and the connection
stays open. If a device stops responding altogether, `reconnect()` forces a new connection.

## Server

Subclass `AIOModbusServer` and override `handle`. It receives the parsed request and the
unit ID, and returns a response:

```py
import asyncio
import struct

from aiomb import AIOModbusServer
from aiomb.exception import IllegalDataAddressException, IllegalFunctionException
from aiomb.functions import (
    ModbusRequest,
    ModbusResponse,
    ReadHoldingRegisters,
    WriteSingleRegister,
)


class MyServer(AIOModbusServer):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.registers = [0] * 100

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        match request:
            case ReadHoldingRegisters():
                if request.address + request.quantity > len(self.registers):
                    raise IllegalDataAddressException(request.FUNCTION_CODE)
                values = [self.registers[address] for address in request.range()]
                return request.make_response(struct.pack(f">{len(values)}H", *values))
            case WriteSingleRegister():
                if request.address >= len(self.registers):
                    raise IllegalDataAddressException(request.FUNCTION_CODE)
                self.registers[request.address] = request.to_int()
                return request.expected_response()
        raise IllegalFunctionException(request.FUNCTION_CODE)


if __name__ == "__main__":
    asyncio.run(MyServer(host="127.0.0.1", port=5020).serve_forever())
```

- For reads, `request.make_response(values)` builds the matching response and checks its
  length. Pass a list of `bool` for coils and discrete inputs, or `bytes` for registers.
- For writes, `request.expected_response()` builds the confirmation.
- Raise a [Modbus exception](#errors) to send that error to the client. Any other exception,
  or a handler timeout, is sent as `ServerDeviceFailureException`.
- Invalid requests and unsupported function codes are answered for you, without calling
  `handle`.

Use `serve_forever()` to run until cancelled, `async with server:` to run it alongside other
code, or `serve()` and `close()` for manual control.

| Argument         | Default       | Description                                            |
| ---------------- | ------------- | ------------------------------------------------------ |
| `host`           | `"127.0.0.1"` | Interface to listen on; `"0.0.0.0"` for all IPv4 interfaces |
| `port`           | `502`         | TCP port; ports below 1024 may need elevated privileges |
| `read_timeout`   | `10.0`        | Seconds to wait for a request; also disconnects idle clients |
| `handle_timeout` | `10.0`        | Seconds `handle` may take                              |
| `write_timeout`  | `10.0`        | Seconds sending the response may take                  |
| `total_timeout`  | `20.0`        | Seconds for a whole request cycle, including waiting for it |

Modbus TCP has no authentication or encryption, so only expose a server on networks you
trust.

### Serving a specification

`AIOModbusSpecificationServer` serves the values of a [specification](#device-specifications),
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
            raise IllegalDataValueException(16, "This heater cannot cool")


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

Pass the same `byteorder`, `wordorder` and `addressing` as the client uses. The other
arguments are those of `AIOModbusServer`. Overriding `on_write` is optional. It receives the
new values by name, such as `"phases.0.voltage"`, before they are stored. Raise a
[Modbus exception](#errors) to refuse them all; its function code is replaced by that of the
request, so any value will do.

| A client...                                      | Result                                     |
| ------------------------------------------------ | ------------------------------------------ |
| Reads part of a value, such as half of an `f32`  | Gets the registers it asked for            |
| Writes part of a value                           | `IllegalDataAddressException`              |
| Reads or writes an address that is not described | `IllegalDataAddressException`              |
| Writes a value outside of the limits or enum     | `IllegalDataValueException`                |
| Reads a gap of at most the `max_gap` of the class | Gets `0` or `False` for the gap           |

A refused write changes nothing, also if only one of its values is the problem. If your
code sets a value that does not fit its register or is outside of its limits, clients that read it get a
`ServerDeviceFailureException` and the server logs the error.

### Testing without a device

`AIOModbusDummy` stores coils and holding registers in memory, in its `coils` and
`registers` dictionaries. Unset values read as `False` or `0`. Input registers return their
own address, and discrete inputs are `True` for odd addresses.

An `AIOModbusServer` that is not subclassed answers every request with generated data and
stores nothing.

### Logging

The server logs to the standard `aiomb.server` logger:

```py
import logging

logging.basicConfig(level=logging.INFO)
```

## Errors

```py
from aiomb.exception import IllegalDataAddressException, ModbusException

try:
    response = await client.read_holding_registers(address=9000)
except IllegalDataAddressException:
    print("The device has no such register")
except ModbusException as exc:
    print(f"The device returned an error: {exc}")
```

| Exception                     | Raised when                                                    |
| ----------------------------- | -------------------------------------------------------------- |
| A `ModbusException` subclass  | The server returned an error, or the request itself is invalid |
| `ServerResponseError`         | The response is malformed or does not match the request        |
| `ValueError`, `struct.error`, `OverflowError` | A value does not fit its type or limits        |
| `TimeoutError`                | The request took longer than `timeout`                         |
| `OSError`                     | Connecting failed or the connection was lost                   |
| `asyncio.IncompleteReadError` | The server closed the connection during a request              |

Requests are validated before they are sent, so an invalid address or quantity raises a
`ModbusException` subclass without contacting the server.

The codes are available as `exc.fc()` and `exc.exception_code`. An error code that is not
listed below is raised as a plain `ModbusException`. These are its subclasses in
`aiomb.exception`:

| Code | Exception                                     |
| ---- | --------------------------------------------- |
| 1    | `IllegalFunctionException`                    |
| 2    | `IllegalDataAddressException`                 |
| 3    | `IllegalDataValueException`                   |
| 4    | `ServerDeviceFailureException`                |
| 5    | `AcknowledgeException`                        |
| 6    | `ServerDeviceBusyException`                   |
| 8    | `MemoryParityException`                       |
| 10   | `GatewayPathUnavailableException`             |
| 11   | `GatewayTargetDeviceFailedToRespondException` |

## Requests and responses

Each function code has a request and a response class in `aiomb.functions`:

| Code | Request                  | Response                         |
| ---- | ------------------------ | -------------------------------- |
| 1    | `ReadCoils`              | `ReadCoilsResponse`              |
| 2    | `ReadDiscreteInputs`     | `ReadDiscreteInputsResponse`     |
| 3    | `ReadHoldingRegisters`   | `ReadHoldingRegistersResponse`   |
| 4    | `ReadInputRegisters`     | `ReadInputRegistersResponse`     |
| 5    | `WriteSingleCoil`        | `WriteSingleCoilResponse`        |
| 6    | `WriteSingleRegister`    | `WriteSingleRegisterResponse`    |
| 15   | `WriteMultipleCoils`     | `WriteMultipleCoilsResponse`     |
| 16   | `WriteMultipleRegisters` | `WriteMultipleRegistersResponse` |

The client methods create these for you. You can also send one directly with
`client.request`, in which case the address is used as is, without the `addressing` offset:

```py
from aiomb.functions import ReadHoldingRegisters

response = await client.request(ReadHoldingRegisters(address=0, quantity=2), uid=5)
```

## Development

```
pip install -e . --group dev
pytest
```

The `--group` option needs pip 25.1 or newer. See [`examples`](examples) for a runnable
server and client; start the server first.

## License

[MIT](LICENSE)
