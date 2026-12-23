# aiomb

A lightweight, asyncio-native Modbus TCP client and server for Python.

- **Typed reads and writes**: `write_f32s(...)` and `response.decode.to_f32()` instead of
  manual `struct` juggling.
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
| `ValueError`, `struct.error`, `OverflowError` | A value does not fit its type                  |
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
