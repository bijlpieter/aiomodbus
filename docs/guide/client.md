# Client

This page covers the connection, its options, and reading and writing simple data types. For values
that are scaled or have limits, continue with [registers](registers.md) and
[specifications](specifications.md).

The snippets assume that they run in an `async` function with a connected `client`.

## Options

| Argument     | Default        | Description                                                     |
| ------------ | -------------- | --------------------------------------------------------------- |
| `host`       | *(required)*   | Hostname or IP address of the server                            |
| `port`       | `502`          | TCP port                                                        |
| `uid`        | `1`            | Default unit ID; override it per request with `uid=...`         |
| `byteorder`  | `">"`          | See [byte and word order](#byte-and-word-order)                 |
| `wordorder`  | `">"`          | See [byte and word order](#byte-and-word-order)                 |
| `addressing` | `"zero-based"` | See [addressing](#addressing)                                   |
| `timeout`    | `10.0`         | Seconds a request may take, see [timeouts](#timeouts)           |

## Connection

`async with` connects on entry and closes on exit. You can also manage the connection
yourself with `connect()`, `close()`, `reconnect()` and `is_connected()`:

```py
from aiomb import AIOModbusClient

client = AIOModbusClient(host="127.0.0.1", port=5020)
await client.connect()
try:
    await client.read_coils(address=0)
finally:
    await client.close()
```

If the connection was closed, by you or by the server, the next request opens a new one.

## Reading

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
print(coils.values)  #> [False, False, False]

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

## Writing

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

## Byte and word order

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

## Addressing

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

## Concurrent requests

Requests can run concurrently on one client:

```py
coils, registers = await asyncio.gather(
    client.read_coils(address=0, quantity=8),
    client.read_holding_registers(address=0, quantity=4),
)
```

The bundled server handles the requests of each connection one at a time.

## Timeouts

A request that takes longer than the client's `timeout`, including the time to connect if
needed, raises a `TimeoutError`. Pass `timeout=None` to wait forever. For a shorter limit on
specific requests, use `asyncio.timeout`:

```py
async with asyncio.timeout(3):
    response = await client.read_holding_registers(address=0)
```

A request that times out or is cancelled does not affect other requests, and the connection
stays open. If a device stops responding altogether, `reconnect()` forces a new connection.
