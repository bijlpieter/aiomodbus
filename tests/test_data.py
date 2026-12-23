"""Tests of `String` and `Bytes`, by themselves and in specifications."""

import asyncio
from typing import Annotated, Any

import pytest

from dict_server import DictServer

from aiomb import (
    AIOModbusClient,
    AIOModbusServer,
    AIOModbusSpecificationServer,
    Base,
    Bytes,
    Register,
    Specification,
    String,
)
from aiomb.exception import IllegalDataAddressException, IllegalDataValueException

HOST = "127.0.0.1"
NAME = String(address=0, quantity=4)


def connect(server: AIOModbusServer, **kwargs: Any) -> AIOModbusClient:
    return AIOModbusClient(HOST, server.port, **kwargs)


@pytest.fixture
async def server():
    async with asyncio.timeout(10), DictServer(port=0) as server:
        yield server


class Identity(Specification):
    status: Annotated[int, Register(address=0)]
    model: Annotated[str, String(address=1, quantity=3)]
    serial: str
    mac: Annotated[bytes, Bytes(address=7, quantity=3)]
    energy: Annotated[float, Register(address=10, dtype="f32")]


def make_identity(**changes: Any) -> Identity:
    values: dict[str, Any] = {
        "status": 1,
        "model": "AB-1",
        "serial": "é2",
        "mac": b"\0\x01\x02\x03\x04\0",
        "energy": 1.5,
    }
    return Identity(**(values | changes))


def test_invalid_definitions():
    invalid: list[dict[str, Any]] = [
        {"quantity": 0},
        {"quantity": 124},
        {"quantity": 1, "table": "coil"},
        {"quantity": 1, "encoding": "nope"},
    ]
    for kwargs in invalid:
        with pytest.raises(ValueError):
            String(address=0, **kwargs)
    with pytest.raises(ValueError):
        Bytes(address=0, quantity=0)


def test_string_conversion():
    assert NAME.to_raw("abc") == b"abc\0\0\0\0\0"
    assert NAME.to_raw("") == bytes(8)
    assert NAME.to_raw("éééé") == "éééé".encode()
    assert NAME.from_raw(b"a\0b \0\0\0\0") == "a\0b "
    for value in ("123456789", "ééééé", "a\ufffd", b"abc", None, 5):
        with pytest.raises(ValueError):
            NAME.to_raw(value)  # type: ignore

    ascii_name = String(address=0, quantity=1, encoding="ascii")
    with pytest.raises(ValueError):
        ascii_name.to_raw("é")
    assert ascii_name.from_raw(b"a\xff") == "a\ufffd"

    wide = String(address=0, quantity=3, encoding="utf-16-be")
    assert wide.to_raw("ab") == b"\0a\0b\0\0"
    assert wide.from_raw(b"\0a\0b\0\0") == "ab"


def test_bytes_conversion():
    data = Bytes(address=0, quantity=2)
    assert data.to_raw(b"\0ab\0") == b"\0ab\0"
    assert data.from_raw(b"\0ab\0") == b"\0ab\0"
    for value in (b"abc", b"abcde", "abcd", None):
        with pytest.raises(ValueError):
            data.to_raw(value)  # type: ignore


@pytest.mark.parametrize("order", ["<", ">"])
async def test_single_values(server, order):
    async with connect(server, byteorder=order, wordorder=order) as client:
        await client.write(NAME, "abcdefg")
        assert await client.read_bytes(0, 4) == b"abcdefg\0"
        assert await client.read(NAME) == "abcdefg"
        await client.write(NAME, "x")
        assert await client.read(NAME) == "x"

        await client.write(NAME, ["one", "two"])
        assert await client.read_block(NAME, count=2) == ("one", "two")

        data = Bytes(address=20, quantity=2)
        await client.write(data, b"abcd")
        assert await client.read(data) == b"abcd"
        await client.write(data, [b"abcd", b"efgh"])
        assert await client.read_block(data, count=2) == (b"abcd", b"efgh")


async def test_nothing_is_sent_if_invalid(server):
    async with connect(server) as client:
        with pytest.raises(ValueError, match="too long"):
            await client.write(NAME, "123456789")
        with pytest.raises(ValueError, match="too long"):
            await client.write(NAME, ["ok", "123456789"])
        with pytest.raises(ValueError, match="read-only"):
            await client.write(String(address=0, quantity=1, table="input"), "a")
        with pytest.raises(ValueError, match="model: .*too long"):
            await client.write(make_identity(model="1234567"))
        assert server.registers == {}


@pytest.mark.parametrize("byteorder", ["<", ">"])
@pytest.mark.parametrize("wordorder", ["<", ">"])
async def test_specification(server, byteorder, wordorder):
    assert len(Identity._read_blocks()) == 1
    async with connect(server, byteorder=byteorder, wordorder=wordorder) as client:
        await client.write(make_identity())
        assert await client.read_bytes(1, 6) == b"AB-1\0\0" + "é2".encode() + b"\0\0\0"
        assert await client.read(Identity) == make_identity()

        locations = Identity.registers()
        assert locations["serial"] == String(address=4, quantity=3)
        assert await client.read(locations["serial"]) == "é2"


async def test_invalid_text_does_not_lose_other_values(server):
    async with connect(server) as client:
        await client.write(make_identity())
        await client.write_multiple_registers(1, b"\xff\xffA\0\0\0")
        identity = await client.read(Identity)
        assert identity == make_identity(model="\ufffd\ufffdA")
        with pytest.raises(ValueError, match="model: .*not valid text"):
            identity.validate()
        with pytest.raises(ValueError, match="not valid text"):
            await client.write(identity)
        await client.write(identity, only=["serial"])


async def test_nested(server):
    class Rack(Specification):
        modules: Annotated[list[Identity], Base(100, count=2)]

    rack = Rack(modules=[make_identity(), make_identity(model="other")])
    async with connect(server) as client:
        await client.write(rack)
        assert await client.read(Rack) == rack
        assert await client.read_str(113, 3) == "other"


def test_types_are_checked():
    text, data = String(address=0, quantity=1), Bytes(address=0, quantity=1)
    register = Register(address=0)

    with pytest.raises(TypeError, match="should be str, as it is a String"):

        class A(Specification):
            a: Annotated[int, text]

    with pytest.raises(TypeError, match="should be bytes, as it is a Bytes"):

        class B(Specification):
            a: Annotated[str, data]

    with pytest.raises(TypeError, match="should be annotated with, or follow, a Str"):

        class C(Specification):
            a: Annotated[int, register]
            b: str

    with pytest.raises(TypeError, match="can only be None"):

        class D(Specification):
            a: Annotated[str | None, text]

    with pytest.raises(TypeError, match="should come in pairs"):

        class E(Specification):
            a: Annotated[int, Register(address=5, dtype="u8")]
            b: Annotated[str, text]


async def test_server():
    values = make_identity()
    server = AIOModbusSpecificationServer(values, port=0, wordorder="<")
    async with asyncio.timeout(5), server, connect(server, wordorder="<") as client:
        assert await client.read(Identity) == values

        await client.write(make_identity(model="new", mac=b"abcdef"))
        assert (values.model, values.mac) == ("new", b"abcdef")

        with pytest.raises(IllegalDataValueException):
            await client.write_multiple_registers(1, b"\xff\xff\0\0\0\0")
        with pytest.raises(IllegalDataAddressException):  # Part of a value
            await client.write_multiple_registers(1, b"ab")
        assert values.model == "new"

    with pytest.raises(ValueError, match="too long"):
        AIOModbusSpecificationServer(make_identity(model="1234567"), port=0)


async def test_pydantic():
    pydantic = pytest.importorskip("pydantic")
    adapter = pydantic.TypeAdapter(Identity)
    text = adapter.dump_json(make_identity())
    assert adapter.validate_json(text) == make_identity()
    with pytest.raises(pydantic.ValidationError, match="too long"):
        adapter.validate_python(
            {"status": 1, "model": "1234567", "serial": "", "mac": b"abcdef"}
            | {"energy": 0}
        )


async def test_pymodbus_reads_the_same_text(server):
    client_module = pytest.importorskip("pymodbus.client")
    async with connect(server) as client:
        await client.write(NAME, "AB-123")
    registers = [server.registers[address] for address in range(4)]
    other = client_module.AsyncModbusTcpClient
    text = other.convert_from_registers(registers, other.DATATYPE.STRING)
    assert text.rstrip("\0") == "AB-123"
