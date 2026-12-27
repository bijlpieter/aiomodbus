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
| `uid`        | `1`            | Default unit ID, see below                                      |
| `byteorder`  | `">"`          | See [byte and word order](#byte-and-word-order)                 |
| `wordorder`  | `">"`          | See [byte and word order](#byte-and-word-order)                 |
| `addressing` | `"zero-based"` | See [addressing](#addressing)                                   |
| `timeout`    | `10.0`         | Seconds a request may take, see [timeouts](#timeouts)           |
| `idle_timeout` | `300.0`      | Seconds without requests after which the connection is closed   |
| `max_concurrent` | `1`        | Requests at the same time, a higher number can be faster. See [concurrent requests](#concurrent-requests) |

All options after `port` should be passed by name. Every method that sends a request also takes a `uid`, to use
another unit ID than the default: `await client.read_u16(0, uid=2)`.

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

The connection is closed after 5 minutes without requests, since many devices only accept a few connections
at the same time. Use `idle_timeout` to change this, or `idle_timeout=None` to keep it open.

If the connection was closed, for any reason, the next request opens a new one.

## Reading

To read typed values from registers, use the method of the data type. The singular one returns one
value, and the plural one a tuple of `count` values:

| Type             | One value                                  | Several values                                 |
| ---------------- | ------------------------------------------ | ---------------------------------------------- |
| Signed integer   | `read_i16` `read_i32` `read_i64`           | `read_i8s` `read_i16s` `read_i32s` `read_i64s` |
| Unsigned integer | `read_u16` `read_u32` `read_u64`           | `read_u8s` `read_u16s` `read_u32s` `read_u64s` |
| Float            | `read_f16` `read_f32` `read_f64`           | `read_f16s` `read_f32s` `read_f64s`            |
| Complex          | `read_c64` `read_c128`                     | `read_c64s` `read_c128s`                       |

```py
await client.read_f32(address=20)             # a float, from 2 registers
await client.read_f32s(address=20, count=3)   # a tuple of 3 floats, from 6 registers
await client.read_u16(address=7, table="input")  # from an input register
```

They read holding registers, unless you pass `table="input"`. One request reads at most 125 registers,
so for example 62 values of 32 bits. `read_i8s` and `read_u8s` need an even `count`, since each
register holds two values.

### Values of different types

`read_struct` reads values of different types with one request, and returns them as a tuple. Describe them with the
[format characters](https://docs.python.org/3/library/struct.html#format-characters) of Python's `struct` module:

```py
# Two u32s, 4 bytes to skip, a u16 and two f32s
await client.write_struct(address=300, format="2I 4x H 2f", values=[1, 2, 3, 21.5, 30.0])
print(await client.read_struct(address=300, format="2I 4x H 2f"))  #> (1, 2, 3, 21.5, 30.0)
```

| Character         | Type                  | Registers      |
| ----------------- | --------------------- | -------------- |
| `h` `i` `q`       | `i16` `i32` `i64`     | 1, 2 and 4     |
| `H` `I` `Q`       | `u16` `u32` `u64`     | 1, 2 and 4     |
| `e` `f` `d`       | `f16` `f32` `f64`     | 1, 2 and 4     |
| `F` `D`           | `c64` `c128`          | 4 and 8        |
| `b` `B`           | `i8` `u8`             | Half           |
| `10s`             | `bytes` of length 10  | Half for each byte |
| `x`               | Skips a byte          | Half           |

- The number of registers follows from the format. It should be a whole number, and values of 16 bits or more should
  start at a whole register. Otherwise you get a `ValueError`; add an `x` to skip a byte.
- The byte and word order of the client apply to each value, so the format cannot start with `<` or `>`. As
  for other raw bytes, they do not apply to `s`.
- It reads from input registers with `table="input"`.
- `write_struct` writes zeros to the bytes that you skip with `x`.

If you use the values in more than one place, a [specification](specifications.md) gives them names.

### Coils and discrete inputs

`read_bit` returns the value of one coil, and `read_bits` a `list[bool]` of up to 2000. Pass `table="discrete"` for
discrete inputs:

```py
print(await client.read_bit(address=75))  #> False
print(await client.read_bits(address=75, count=3))  #> [False, False, False]
print(await client.read_bit(address=75, table="discrete"))  #> True
```

### Text, bytes and bits of registers

These take a `quantity` of registers (1 by default), and also accept `table="input"`:

| Method                         | Result                                                              |
| ------------------------------ | ------------------------------------------------------------------- |
| `read_str(address, quantity)`   | A `str` of up to 2 bytes for each register, without the null characters at the end |
| `read_bytes(address, quantity)` | The `bytes` exactly as received, 2 for each register                |
| `read_register_bits(address, quantity)` | A `list[bool]` with 16 bits for each register               |

```py
await client.write_multiple_registers(address=200, values=b"AB-123\0\0")
print(await client.read_str(address=200, quantity=4))  #> AB-123

await client.write_u16(address=210, value=0b1001)
bits = await client.read_register_bits(address=210)
print(bits[:4])  #> [True, False, False, True]
```

- `read_str` decodes UTF-8, use `encoding` and `errors` to change that, as for `bytes.decode`.
- The bits of each register start at the least significant one, so `bits[3]` is bit 3 of the first
  register, and `bits[16]` is bit 0 of the second. If each bit has a meaning, a `Flag` is often
  [more convenient](registers.md#enums).
- The byte and word order of the client do not apply to `read_str` and `read_bytes`. If the two bytes of each
  register are swapped, use `read_str(..., byteorder="<")`.
- To write text, or to use it in a specification, describe it with a
  [`String`](registers.md#text-and-bytes).

### Function codes and responses

There is also a method for each function code, which returns the response instead of only the values:

| Method                                        | Reads             | Max quantity | `response.values` |
| --------------------------------------------- | ----------------- | ------------ | ----------------- |
| `read_coils(address, quantity=1)`             | Coils             | 2000         | `list[bool]`      |
| `read_discrete_inputs(address, quantity=1)`   | Discrete inputs   | 2000         | `list[bool]`      |
| `read_holding_registers(address, quantity=1)` | Holding registers | 125          | `bytes`           |
| `read_input_registers(address, quantity=1)`   | Input registers   | 125          | `bytes`           |

```py
coils = await client.read_coils(address=75, quantity=3)
print(coils.values)  #> [False, False, False]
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

To write typed values to holding registers, use the method of the data type. As for reading, the singular one
takes one value, and the plural one a sequence:

| Type             | One value                           | Several values                                     |
| ---------------- | ----------------------------------- | -------------------------------------------------- |
| Signed integer   | `write_i16` `write_i32` `write_i64` | `write_i8s` `write_i16s` `write_i32s` `write_i64s` |
| Unsigned integer | `write_u16` `write_u32` `write_u64` | `write_u8s` `write_u16s` `write_u32s` `write_u64s` |
| Float            | `write_f16` `write_f32` `write_f64` | `write_f16s` `write_f32s` `write_f64s`             |
| Complex          | `write_c64` `write_c128`            | `write_c64s` `write_c128s`                         |

```py
await client.write_u32(address=10, value=123456)
await client.write_f32s(address=20, values=[1.5, 2.5, 3.5])
```

These always use function code 16, also for a single register. Use `write_single_register` for devices that only
support function code 6. `write_i8s` and `write_u8s` need an even number of
values, since each register holds two.

### Some bits of a register

`write_register_bits` changes only the bits that you give, and leaves the others as they are:

```py
await client.write_u16(address=210, value=0b1010_0001)
await client.write_register_bits(address=210, bits={3: True, 7: False})
print(bin(await client.read_u16(address=210)))  #> 0b101001
```

Bit 0 is the least significant one, as for `read_register_bits`. The device makes the change in one step (function code
22). If you read the register, change it and write it back yourself, you can overwrite what another program changed
in the meantime.

Not all devices support this, others raise an `IllegalFunctionException`.

`mask_write_register(address, and_mask, or_mask)` is the direct version, with the masks of the protocol. Bits that are 1
in `and_mask` stay the same, and the others get the value that they have in `or_mask`. This does the same as above:

```py
await client.mask_write_register(address=210, and_mask=~0b1000_1000, or_mask=0b0000_1000)
```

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

A [`Register`](registers.md#byte-and-word-order) or [specification](specifications.md#byte-and-word-order) can have
its own order, for devices that do not use the same one for all values.

### Where it applies

The order only applies if `aiomb` converts the value for you. Methods that work with raw bytes send and return
them exactly as they are on the wire:

| Method                                                            | `byteorder`   | `wordorder` |
| ----------------------------------------------------------------- | ------------- | ----------- |
| Data types, such as `read_f32`, `write_u32s` and `read_struct`    | Yes           | Yes         |
| A `Register`, on its own or in a specification                    | Yes           | Yes         |
| `read_register_bits`, `write_register_bits`, `mask_write_register` | Yes          | No          |
| `write_single_register`                                           | Not for `bytes` | No        |
| `read_holding_registers`, `read_input_registers`, `write_multiple_registers` | No | No          |
| `client.request`, with your own [requests](requests.md)           | No            | No          |
| Text and bytes: `read_str`, `read_bytes`, `String` and `Bytes`    | No, `read_str`, `String` and `Bytes` have their own | No |

Types of 16 bits only have a byte order, as they fit in one register. 8-bit values have neither: the first one
is always the high byte of the register. Coils and discrete inputs are single bits, so they have no order.

```py
client = AIOModbusClient(host="127.0.0.1", port=5020, wordorder="<")

await client.write_u32(address=40, value=0xAABBCCDD)
print(hex(await client.read_u32(address=40)))  #> 0xaabbccdd

# The raw bytes still have their words swapped
response = await client.read_holding_registers(address=40, quantity=2)
print(response.values.hex(" "))  #> cc dd aa bb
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

You can make several requests at the same time on one client:

```py
coils, registers = await asyncio.gather(
    client.read_coils(address=0, quantity=8),
    client.read_holding_registers(address=0, quantity=4),
)
```

By default, the client sends them one at a time, as many devices support only one and ignore or refuse the others.

**If your device supports more, raising `max_concurrent` can make this much faster:**

```py
client = AIOModbusClient(host="127.0.0.1", port=5020, max_concurrent=4)
```

!!! tip "Finding the right number"

    With 4, four requests that take 100 ms each take about 100 ms together, instead of 400 ms. The manual of the device
    may tell how many it supports, often as "transactions". Otherwise, try 2, 4 or 8. If you get a `TimeoutError`
    or a `ServerDeviceBusyException`, it is too high. Use `None` for no limit.

This helps if you make requests at the same time, such as with `asyncio.gather`, or read a
[specification](specifications.md#requests) that takes several requests. Reading one value after the other takes just as
long, and a specification is always written with one request at a time.

The other requests wait for their turn, in the order in which they were made:

- The `timeout` of a request starts when it is its turn. Waiting does not count.
- If you close the client, requests that are still waiting fail with a `ConnectionError`.
- The limit is for one client. If several programs use the same device, a [proxy](proxy.md) can share it.

### One connection

A client sends all its requests over a single connection. Modbus TCP gives each request a transaction ID, which the
server repeats in its response. That way, the client knows which response belongs to which request, also if they arrive
in another order.

Another approach is a connection pool, which spreads the requests over several connections. `aiomb` does not do this, as
many devices only accept a few connections, and other programs may need those too. If your device handles requests
of different connections at the same time, but not those of a single one, you can create several clients yourself. Each
has its own connection and its own `max_concurrent`.

### If the server handles one request at a time

A higher `max_concurrent` also helps with servers that accept several requests, but handle them one by one, such as the
[server](server.md) of `aiomb`. The next request has then already arrived when the previous one is done, which saves
waiting for the network. For example, 8 requests over a network with a round trip of 100 ms:

| The server needs   | `max_concurrent=1` | `max_concurrent=4` |
| ------------------ | ------------------ | ------------------ |
| Almost no time     | 1.0 s              | 0.25 s             |
| 50 ms per request  | 1.5 s              | 0.6 s              |

On a fast local network there is little to save, so the time that the server needs is what remains. Requests that wait
in the server do count towards the `timeout`, as the client cannot tell the difference.

## Timeouts

A request that takes longer than the client's `timeout`, including the time to connect if
needed, raises a `TimeoutError`. Pass `timeout=None` to wait forever. For a shorter limit on
specific requests, use `asyncio.timeout`:

```py
async with asyncio.timeout(3):
    response = await client.read_holding_registers(address=0)
```

A request that times out or is cancelled does not affect other requests.

If a request exceeds the `timeout` of the client and nothing was received in the meantime, the connection may
be dead. The next request then opens a new one. This does not happen if you use `asyncio.timeout`, as you can
stop waiting for any reason. Call `reconnect()` to force a new connection yourself.

## Logging

If a value looks wrong or a request fails, you can see what is sent and received. The client logs this to the standard
`aiomb.client` logger, at the `DEBUG` level:

```py
import logging

logging.basicConfig(format="%(asctime)s %(message)s")
logging.getLogger("aiomb.client").setLevel(logging.DEBUG)
```

Reading an `f32` from address 100, and then a register that does not exist, looks like this:

```
12:30:01,412 192.168.1.50:502 connected
12:30:01,413 192.168.1.50:502 unit 1 #1 > 03 00 64 00 02
12:30:01,425 192.168.1.50:502 unit 1 #1 < 03 04 41 ac 00 00 (12.1 ms)
12:30:01,426 192.168.1.50:502 unit 1 #2 > 03 23 28 00 01
12:30:01,437 192.168.1.50:502 unit 1 #2 < 83 02 (11.3 ms)
12:30:01,438 192.168.1.50:502 disconnected: closed by the client
```

- `>` is a request and `<` a response. The number after `#` is the transaction ID, which shows what belongs together if
  requests run concurrently.
- The bytes are hexadecimal and start with the function code. The first request reads (`03`) from address 100 (`00 64`)
  2 registers (`00 02`). The response has 4 bytes (`04`) with the value.
- A response that starts with `8` or `9` is an error, followed by its [code](errors.md). Here `83 02` is error 2 for
  function code 3.
- Addresses are shown as they are sent, so after subtracting the offset of [addressing](#addressing).

The [command line](cli.md) shows the same with `aiomb read --verbose`.
