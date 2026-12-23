# Using Pydantic

[Specifications](specifications.md) work with [Pydantic](https://docs.pydantic.dev), for example to convert them to
and from JSON or to use them in a `BaseModel`. It is not a dependency of `aiomb`, so install it
yourself if you need it:

```py
from typing import Annotated

from pydantic import BaseModel, TypeAdapter

from aiomb import Register, Specification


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

JSON has no type for bytes, so Pydantic can only convert [`Bytes`](registers.md#text-and-bytes) that
happen to be valid UTF-8. To store them as hexadecimal text, tell Pydantic how to convert them:

```py
from pydantic import BeforeValidator, PlainSerializer

from aiomb import Bytes


def from_hex(value: str | bytes) -> bytes:
    return bytes.fromhex(value) if isinstance(value, str) else value


class Gateway(Specification):
    mac_address: Annotated[
        bytes,
        Bytes(address=210, quantity=3),
        BeforeValidator(from_hex),
        PlainSerializer(bytes.hex, when_used="json"),
    ]


adapter = TypeAdapter(Gateway)
gateway = adapter.validate_json('{"mac_address": "0123456789ab"}')
await client.write(gateway)
print(adapter.dump_json(gateway).decode())  #> {"mac_address":"0123456789ab"}
```
