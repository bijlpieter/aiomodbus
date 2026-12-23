# Requests and responses

This is an advanced way to use `aiomb` that gives you full control over what is sent. The methods in the
[overview](../overview.md) create these requests for you, so you normally do not need them yourself.

## When to use them

- You override `handle` of a [server](server.md#handling-request-objects), which receives these request objects.
- You pass requests on without knowing what they mean, as the [proxy](proxy.md) does.
- You test how a device responds to a specific request, or decode captured traffic.
- You need a specific function code, or data in a format that the other methods do not support.

The snippets assume that they run in an `async` function with a connected `client`. A comment such as
`# raises ValueError` marks a line that fails.

## Converting to and from bytes

Each function code has a request class and a response class in
[`aiomb.functions`](../reference/requests.md). They convert between Python objects and the bytes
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

## Sending requests

To send a request, pass it to `client.request`. The client adds the header, waits for the
response that belongs to it, and decodes it:

```py
# 21.5 degrees is stored as 215
await client.request(WriteMultipleRegisters(address=0, values=struct.pack(">H", 215)))

response = await client.request(ReadHoldingRegisters(address=0, quantity=1))
print(struct.unpack(">H", response.values))  #> (215,)
```

One request can read values of different types, here a `u16` followed by an `f32`:

```py
response = await client.request(ReadHoldingRegisters(address=0, quantity=3))
print(struct.unpack(">Hf", response.values))  #> (215, 0.0)
```

Coils are lists of `bool` instead of bytes:

```py
from aiomb.functions import ReadCoils, WriteSingleCoil

await client.request(WriteSingleCoil(address=0, value=True))
response = await client.request(ReadCoils(address=0, quantity=1))
print(response.values)  #> [True]
```

You do everything else yourself. The address is sent as it is, so the `addressing` of the
client does not apply, and neither do its `byteorder` and `wordorder`.

## What is checked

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

- Error responses are raised, as the exception that belongs to the [error code](errors.md).
- The function code, the length and the number of values match the request.
- A write is confirmed with the same address, and the same value or quantity.

**When you use `client.request`**, also that the response has the right transaction ID and unit
ID, and arrives within the `timeout`.

!!! warning "Not checked"

    What the bytes mean. Packing a value with the wrong type, scale or byte order gives a
    perfectly valid request.
