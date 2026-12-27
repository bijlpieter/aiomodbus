"""Messages that do not follow the Modbus specification."""

import asyncio
import random
import struct
from typing import Any

import pytest

from aiomb import AIOModbusClient, AIOModbusDummy, AIOModbusServer
from aiomb.exception import (
    IllegalDataValueException,
    ModbusException,
    ServerDeviceFailureException,
    ServerResponseError,
)
from aiomb.functions import (
    FC_TO_CLS,
    MaskWriteRegister,
    ModbusRequest,
    ReadCoils,
    ReadHoldingRegisters,
    WriteMultipleCoils,
    WriteMultipleRegisters,
    WriteSingleCoil,
    WriteSingleRegister,
)
from aiomb.util import encode

HOST = "127.0.0.1"


@pytest.mark.parametrize(
    "pdu, message",
    [
        ("03 0000 00", "length should be 4"),
        ("05 0000 FF", "4 bytes"),
        ("05 0000 0001", "coil value"),
        ("06 0000 000000", "4 bytes"),
        ("0F 0000 0001", "at least 5 bytes"),
        ("0F 0000 0009 01 FF", "byte count"),
        ("0F 0000 0009 02 FF", "byte count"),
        ("0F 0000 0000 00", "quantity 0"),
        ("10 0000 0001", "at least 5 bytes"),
        ("10 0000 0002 02 0000", "byte count"),
        ("10 0000 0001 02 00", "byte count"),
        ("10 0000 0000 00", "quantity 0"),
        ("16 0004 00F2 00", "6 bytes"),
        ("16 0004 00F2 0025 00", "6 bytes"),
    ],
)
def test_requests(pdu, message):
    data = bytes.fromhex(pdu)
    with pytest.raises(IllegalDataValueException, match=message) as error:
        ModbusRequest.parse_request(data)
    assert error.value.to_bytes() == bytes([data[0] | 0x80, 3])


def test_random_requests_only_raise_modbus_exceptions():
    rng = random.Random(1)
    parsed = 0
    for _ in range(20_000):
        fc = rng.choice([*FC_TO_CLS, rng.randrange(256)])
        size = rng.choice([0, 1, 3, 4, 5, 6, 7, 8, 20])
        body = [rng.choice([0, 1, 2, rng.randrange(256)]) for _ in range(size)]
        data = bytes([fc, *body])
        try:
            request = ModbusRequest.parse_request(data)
        except ModbusException:
            continue
        parsed += 1
        # What is accepted has the same meaning after encoding it again
        again = ModbusRequest.parse_request(request.to_bytes())
        assert type(again) is type(request)
        assert vars(again) == vars(request)
    assert parsed > 500  # Enough of them were valid


@pytest.mark.parametrize(
    "request_, pdu, message",
    [
        (ReadHoldingRegisters(0, 1), "", "no bytes received"),
        (ReadHoldingRegisters(0, 1), "04 02 0000", "Function code mismatch"),
        (ReadHoldingRegisters(0, 1), "03", "no bytes received"),
        (ReadHoldingRegisters(0, 1), "03 02 00", "byte count mismatch"),
        (ReadHoldingRegisters(0, 1), "03 04 00000000", "does not match request"),
        (ReadHoldingRegisters(0, 1), "83", "length should be 2"),
        (ReadCoils(0, 1), "01", "no bytes received"),
        (ReadCoils(0, 1), "01 01", "byte count mismatch"),
        (WriteSingleCoil(3, True), "05 0003", "length should be 4"),
        (WriteSingleCoil(3, True), "05 0003 0000", "does not match expected"),
        (WriteSingleRegister(3, b"\0\1"), "06 0004 0001", "does not match expected"),
        (WriteMultipleCoils(3, [True]), "0F 0003 0002", "does not match expected"),
        (WriteMultipleRegisters(3, b"\0\1"), "10 0003", "length should be 4"),
        (
            WriteMultipleRegisters(3, b"\0\1"),
            "10 0004 0001",
            "does not match expected",
        ),
        (MaskWriteRegister(4, 0xF2, 0x25), "16 0004 00F2", "length should be 6"),
        (
            MaskWriteRegister(4, 0xF2, 0x25),
            "16 0004 00F2 0024",
            "does not match expected",
        ),
    ],
)
def test_responses(request_, pdu, message):
    with pytest.raises(ServerResponseError, match=message):
        request_.decode_response(bytes.fromhex(pdu))


def test_values_that_are_not_whole_registers():
    with pytest.raises(IllegalDataValueException):
        WriteSingleRegister(0, b"a")
    with pytest.raises(IllegalDataValueException):
        WriteMultipleRegisters(0, b"abc")


async def test_server_continues_after_other_protocols():
    async with asyncio.timeout(10), AIOModbusDummy(port=0) as server:
        for data in (b"GET / HTTP/1.1\r\n\r\n", bytes(6) + b"\1"):
            reader, writer = await asyncio.open_connection(HOST, server.port)
            writer.write(data)
            with pytest.raises((asyncio.IncompleteReadError, ConnectionError)):
                await reader.readexactly(1)  # Closed without a response
            writer.close()
        async with AIOModbusClient(HOST, server.port) as client:
            assert await client.read_u16(7, table="input") == 7


async def test_server_does_not_send_the_wrong_type_of_response():
    class Wrong(AIOModbusServer):
        async def handle(self, request: Any, uid: int) -> Any:
            return ReadHoldingRegisters(0, 1).make_response(b"ab")

    async with (
        asyncio.timeout(10),
        Wrong(port=0) as server,
        AIOModbusClient(HOST, server.port) as client,
    ):
        assert await client.read_bytes(0) == b"ab"
        with pytest.raises(ServerDeviceFailureException):
            await client.read_coils(0)


def test_values_that_are_not_complex_numbers():
    for value in ("1+2j", None):
        with pytest.raises(struct.error, match="not a complex"):
            encode("F", [value], ">", ">")
    assert encode("F", [1], ">", ">") == struct.pack(">ff", 1, 0)
