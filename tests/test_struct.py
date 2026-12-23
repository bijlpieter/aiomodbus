"""Tests of reading and writing values of several types with a struct format."""

import struct

import pytest

from aiomb import AIOModbusClient, AIOModbusDummy
from aiomb.exception import IllegalDataValueException
from aiomb.functions import ReadHoldingRegisters, WriteMultipleRegisters
from aiomb.memory import RegisterMemory

HOST = "127.0.0.1"
FORMAT = "IIIIHH4x3f"
VALUES = (1, 2, 3, 0xAABBCCDD, 5, 6, 1.5, -2.5, 3.5)


async def test_default_orders_are_the_same_as_struct():
    async with (
        AIOModbusDummy(port=0) as server,
        AIOModbusClient(HOST, server.port) as client,
    ):
        await client.write_struct(10, FORMAT, VALUES)
        expected = struct.pack(f">{FORMAT}", *VALUES)
        assert await client.read_bytes(10, len(expected) // 2) == expected
        assert await client.read_struct(10, FORMAT) == VALUES


@pytest.mark.parametrize("byteorder", ["<", ">"])
@pytest.mark.parametrize("wordorder", ["<", ">"])
async def test_orders_apply_to_each_value(byteorder, wordorder):
    async with (
        AIOModbusDummy(port=0) as server,
        AIOModbusClient(
            HOST, server.port, byteorder=byteorder, wordorder=wordorder
        ) as client,
    ):
        await client.write_u32(0, 0xAABBCCDD)
        await client.write_u16(2, 0x1234)
        await client.write_f64(5, 1.25)
        await client.write_u8s(9, [1, 2])
        await client.write_multiple_registers(10, b"abcd")
        await client.write_c64(12, 1 + 2j)
        expected = (0xAABBCCDD, 0x1234, 1.25, 1, 2, b"abcd", 1 + 2j)
        fmt = "I H 4x d 2B 4s F"
        assert await client.read_struct(0, fmt) == expected

        before = await client.read_bytes(0, 16)
        await client.write_struct(0, fmt, expected)
        assert await client.read_bytes(0, 16) == before

        memory = RegisterMemory(byteorder=byteorder, wordorder=wordorder)
        memory.write_struct(0, fmt, expected)
        assert memory.read_bytes(0, 16) == before
        assert memory.read_struct(0, fmt) == expected


async def test_table_uid_and_addressing():
    async with (
        AIOModbusDummy(port=0) as server,
        AIOModbusClient(HOST, server.port, addressing="prefix-convention") as client,
    ):
        server.input.write_struct(3, "Hf", [7, 1.5])
        assert await client.read_struct(30004, "Hf", table="input", uid=1) == (7, 1.5)
        with pytest.raises(ValueError, match="Unknown table"):
            await client.read_struct(30004, "Hf", table="coil")  # type: ignore


def test_one_byte_types():
    memory = RegisterMemory()
    memory.write_struct(0, "bB?c3sx", [-1, 255, True, b"a", b"xy"])
    assert memory.read_bytes(0, 4) == b"\xff\xff\x01axy\0\0"
    assert memory.read_struct(0, "bB?c3sx") == (-1, 255, True, b"a", b"xy\0")
    assert memory.read_struct(0, "4x") == ()


@pytest.mark.parametrize(
    ("fmt", "message"),
    [
        ("", "is empty"),
        ("0H", "is empty"),
        ("HB", "is 3 bytes, .* Use .x."),
        ("BHB", "'H' .* does not start at a whole register"),
        ("B2f x", "'2f' .* does not start at a whole register"),
        (">H", "should not start with '>'"),
        ("@H", "should not start with '@'"),
        ("HP", "Invalid format 'HP' at 'P'"),
        ("H2", "Invalid format 'H2' at '2'"),
        ("2 H", "Invalid format '2 H' at '2'"),
        ("H>f", "Invalid format"),
    ],
)
async def test_invalid_formats(fmt, message):
    client = AIOModbusClient(HOST, 1)  # Nothing is sent, so it does not connect
    with pytest.raises(ValueError, match=message):
        await client.read_struct(0, fmt)
    with pytest.raises(ValueError, match=message):
        await client.write_struct(0, fmt, [1])


async def test_invalid_values():
    client = AIOModbusClient(HOST, 1)
    for values in ([], [1], [1, 2, 3]):
        with pytest.raises(ValueError, match=f"needs 2 values, not {len(values)}"):
            await client.write_struct(0, "H2xf", values)
    with pytest.raises(struct.error):
        await client.write_struct(0, "H", [70000])
    with pytest.raises(ValueError, match="does not fit in 2 bytes"):
        await client.write_struct(0, "2s", [b"abc"])


async def test_limits():
    client = AIOModbusClient(HOST, 1)
    with pytest.raises(IllegalDataValueException):
        await client.read_struct(0, f"{ReadHoldingRegisters.MAX_QUANTITY + 1}H")
    count = WriteMultipleRegisters.MAX_QUANTITY + 1
    with pytest.raises(IllegalDataValueException):
        await client.write_struct(0, f"{count}H", [0] * count)
