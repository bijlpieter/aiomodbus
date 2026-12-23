"""The byte and word order of a `Register` and `Specification`."""

import struct
from itertools import product
from typing import Annotated, Any

import pytest

from dict_server import DictServer

from aiomb import (
    AIOModbusClient,
    AIOModbusSpecificationServer,
    Base,
    Bytes,
    Coil,
    Register,
    Specification,
    String,
)

ORDERS: list[tuple[Any, Any]] = list(product("><", "><"))
VALUE = 0xAABBCCDD
STORED = {
    (">", ">"): "aabbccdd",
    (">", "<"): "ccddaabb",
    ("<", ">"): "ddccbbaa",
    ("<", "<"): "bbaaddcc",
}


@pytest.fixture
async def dummy():
    async with DictServer(port=0) as server:
        yield server


def connect(server, **kwargs) -> AIOModbusClient:
    return AIOModbusClient("127.0.0.1", server.port, timeout=5, **kwargs)


def stored(server: DictServer, address: int, quantity: int = 2) -> str:
    values = [server.registers[address + i] for i in range(quantity)]
    return struct.pack(f">{quantity}H", *values).hex()


@pytest.mark.parametrize("client_orders", ORDERS)
@pytest.mark.parametrize("orders", [*ORDERS, (None, None), ("<", None), (None, "<")])
async def test_register(dummy, client_orders, orders):
    """Each order that is not set is that of the client."""
    byteorder, wordorder = orders
    register = Register(
        address=0, dtype="u32", byteorder=byteorder, wordorder=wordorder
    )
    expected = STORED[byteorder or client_orders[0], wordorder or client_orders[1]]
    options = {"byteorder": client_orders[0], "wordorder": client_orders[1]}
    async with connect(dummy, **options) as client:
        await client.write(register, VALUE)
        assert stored(dummy, 0) == expected
        assert await client.read(register) == VALUE
        await client.write(register, [1, VALUE])
        assert stored(dummy, 2) == expected
        assert await client.read_block(register, 2) == (1, VALUE)


class Inner(Specification, wordorder="<"):
    a: Annotated[int, Register(address=0, dtype="u32")]
    b: Annotated[int, Register(address=2, dtype="u32", wordorder=">")]


class Plain(Specification):
    a: Annotated[int, Register(address=0, dtype="u32")]


class Mixed(Specification, byteorder="<", max_gap=1):
    default: Annotated[int, Register(address=0, dtype="u32")]
    swapped: Annotated[int, Register(address=2, dtype="u32", wordorder="<")]
    follows: int
    big: Annotated[int, Register(address=7, dtype="u32", byteorder=">")]
    high: Annotated[int, Register(address=9, dtype="u8")]
    low: int
    text: Annotated[str, String(address=10, quantity=1)]
    data: Annotated[bytes, Bytes(address=11, quantity=1)]
    inner: Annotated[Inner, Base(12)]
    plains: Annotated[list[Plain], Base(16, count=2)]
    coil: Annotated[bool, Coil(address=0)]


MIXED = Mixed(
    default=VALUE,
    swapped=VALUE,
    follows=VALUE,
    big=VALUE,
    high=1,
    low=2,
    text="ab",
    data=b"cd",
    inner=Inner(a=VALUE, b=VALUE),
    plains=[Plain(a=VALUE), Plain(a=VALUE)],
    coil=True,
)


def expected_registers(wordorder: Any) -> dict[int, str]:
    """The registers of `MIXED` by address, for the word order of the client."""
    return {
        0: STORED["<", wordorder],
        2: STORED["<", "<"],
        4: STORED["<", "<"],
        7: STORED[">", wordorder],
        9: "0102" + b"abcd".hex(),
        12: STORED["<", "<"],
        14: STORED["<", ">"],
        16: STORED["<", wordorder],
        18: STORED["<", wordorder],
    }


@pytest.mark.parametrize("wordorder", ["<", ">"])
async def test_specification(dummy, wordorder):
    async with connect(dummy, wordorder=wordorder) as client:
        await client.write(MIXED)
        for address, expected in expected_registers(wordorder).items():
            assert stored(dummy, address, len(expected) // 4) == expected
        dummy.registers[6] = 0xFFFF  # In the gap
        assert await client.read(Mixed) == MIXED
        # The registers know the orders of their specification
        for name, register in Mixed.registers().items():
            if name not in ("high", "low", "text", "data"):
                assert await client.read(register) == VALUE
    assert len(Mixed._read_blocks()) == 2  # Registers and coils


@pytest.mark.parametrize("wordorder", ["<", ">"])
async def test_specification_server(wordorder):
    server = AIOModbusSpecificationServer(MIXED, port=0, wordorder=wordorder)
    async with server, connect(server, wordorder=wordorder) as client:
        for address, expected in expected_registers(wordorder).items():
            data = await client.read_bytes(address, len(expected) // 4)
            assert data.hex() == expected
        assert await client.read(Mixed) == MIXED
        await client.write(Mixed.registers()["swapped"], 5)
        assert server.values.swapped == 5
        server.values.swapped = VALUE


def test_inheritance():
    class Child(Inner):
        c: Annotated[int, Register(address=4, dtype="u32")]

    class Other(Inner, wordorder=">", byteorder="<"):
        pass

    def orders(cls: type[Specification]) -> list[tuple[Any, Any]]:
        registers: list[Any] = list(cls.registers().values())
        return [(r.byteorder, r.wordorder) for r in registers]

    assert orders(Inner) == [(None, "<"), (None, ">")]
    assert orders(Child) == [(None, "<"), (None, ">"), (None, "<")]
    assert orders(Other) == [("<", ">"), ("<", ">")]


@pytest.mark.parametrize("name", ["byteorder", "wordorder"])
def test_invalid_order(name):
    options: dict[str, Any] = {name: "little"}
    with pytest.raises(ValueError, match=f"{name} should be"):
        Register(address=0, **options)
    with pytest.raises(ValueError, match=f"{name} should be"):

        class _(Specification, **options):
            pass


class Swapped(Specification, wordorder="<"):
    name: Annotated[str, String(address=0, quantity=2, byteorder="<")]
    follows: str
    normal: Annotated[str, String(address=4, quantity=2)]
    mac: Annotated[bytes, Bytes(address=6, quantity=1, byteorder="<")]


@pytest.mark.parametrize("byteorder, wordorder", ORDERS)
async def test_swapped_text_and_bytes(dummy, byteorder, wordorder):
    """Only their own byte order applies, not those of the client or class."""
    values = Swapped(name="abc", follows="defg", normal="hijk", mac=b"\1\2")
    expected = b"ba\0c" + b"edgf" + b"hijk" + b"\2\1"
    options: dict[str, Any] = {"byteorder": byteorder, "wordorder": wordorder}
    async with connect(dummy, **options) as client:
        await client.write(values)
        assert stored(dummy, 0, 7) == expected.hex()
        assert await client.read(Swapped) == values

        name = String(address=0, quantity=2, byteorder="<")
        assert await client.read_block(name, 2) == ("abc", "defg")
        await client.write(name, ["x", "yz"])
        assert stored(dummy, 0, 4) == b"\0x\0\0zy\0\0".hex()
        assert await client.read_str(2, 2, byteorder="<") == "yz"
        assert await client.read_str(4, 2) == "hijk"

    server = AIOModbusSpecificationServer(values, port=0, **options)
    async with server, connect(server, **options) as client:
        assert await client.read_bytes(0, 7) == expected
        await client.write(name, "new")
        assert server.values.name == "new"


async def test_invalid_byteorder_of_text(dummy):
    order: Any = "little"
    for cls in (String, Bytes):
        with pytest.raises(ValueError, match="byteorder should be"):
            cls(address=0, quantity=1, byteorder=order)
    async with connect(dummy) as client:
        with pytest.raises(ValueError, match="byteorder should be"):
            await client.read_str(0, byteorder=order)
