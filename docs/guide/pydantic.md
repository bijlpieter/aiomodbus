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
