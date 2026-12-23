"""Tests of specifications in Pydantic, which is an optional dependency."""

import subprocess
import sys
from enum import Enum
from typing import Annotated, Any

import pytest

from aiomb import Base, Coil, Register, Specification

pydantic = pytest.importorskip("pydantic")


class Mode(Enum):
    OFF = 0
    ON = 1


class Room(Specification):
    setpoint: Annotated[float, Register(address=0, gain=10, max=80)]
    night_setpoint: float
    mode: Annotated[Mode, Register(address=2)]
    temperature: Annotated[float | None, Register(address=3, gain=10, nan=0xFFFF)]
    enabled: Annotated[bool, Coil(address=0)]


class House(Specification):
    rooms: Annotated[list[Room], Base(0, 100)]


class Report(pydantic.BaseModel):
    site: str
    house: House


def make_room(**changes: Any) -> dict[str, Any]:
    values = {
        "setpoint": 21.5,
        "night_setpoint": 18,
        "mode": 1,
        "temperature": None,
        "enabled": True,
    }
    return values | changes


def test_json_round_trip():
    report = Report.model_validate(
        {"site": "Office", "house": {"rooms": [make_room(), make_room(mode=0)]}}
    )
    assert isinstance(report.house, House)
    assert report.house.rooms[1] == Room(
        setpoint=21.5, night_setpoint=18, mode=Mode.OFF, temperature=None, enabled=True
    )
    assert Report.model_validate_json(report.model_dump_json()) == report


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"setpoint": 90}, "setpoint: Value 90.0 is higher than 80"),
        # Copied from the field before it
        ({"night_setpoint": 90}, "night_setpoint: Value 90.0 is higher than 80"),
        ({"temperature": 1e6}, "temperature: "),
        ({"mode": 5}, "Input should be 0 or 1"),
        ({"setpoint": "warm"}, "Input should be a valid number"),
    ],
)
def test_invalid_values(changes, message):
    adapter = pydantic.TypeAdapter(House)
    with pytest.raises(pydantic.ValidationError, match=message) as error:
        adapter.validate_python({"rooms": [make_room(), make_room(**changes)]})
    assert error.value.errors()[0]["loc"][:2] == ("rooms", 1)


def test_wrong_list_length():
    with pytest.raises(pydantic.ValidationError, match="should have 2 items"):
        pydantic.TypeAdapter(House).validate_python({"rooms": [make_room()]})


def test_existing_instance_is_checked():
    room = Room(**make_room(mode=Mode.ON, setpoint=90))
    with pytest.raises(pydantic.ValidationError, match="higher than 80"):
        Report(site="Office", house=House(rooms=[room, room]))


def test_json_schema():
    schema = pydantic.TypeAdapter(Room).json_schema()
    assert list(schema["properties"]) == list(make_room())


def test_pydantic_rules():
    class Stepped(Specification):
        value: Annotated[
            float, Register(address=0, gain=10), pydantic.Field(multiple_of=0.5)
        ]

    adapter = pydantic.TypeAdapter(Stepped)
    assert adapter.validate_python({"value": 1.5}) == Stepped(value=1.5)
    with pytest.raises(pydantic.ValidationError, match="multiple of 0.5"):
        adapter.validate_python({"value": 1.2})


def test_pydantic_is_not_imported():
    code = (
        "import aiomb, sys; sys.exit(any('pydantic' in name for name in sys.modules))"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
