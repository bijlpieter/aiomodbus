"""Tests that run a real client against a real server over a local TCP connection."""

import asyncio
import struct

import pytest

import aiomb
from aiomb.client import AIOModbusClient
from aiomb.exception import (
    IllegalDataAddressException,
    IllegalDataValueException,
    IllegalFunctionException,
    ModbusException,
    ServerResponseError,
)
from aiomb.functions import ModbusRequest, ModbusResponse
from aiomb.server import AIOModbusDummy, AIOModbusServer
from aiomb.util import Decoder

HOST = "127.0.0.1"


def port_of(server: AIOModbusServer) -> int:
    assert server._server is not None
    return server._server.sockets[0].getsockname()[1]


@pytest.fixture
async def server():
    server = AIOModbusDummy(port=0)
    async with asyncio.timeout(10), server:
        yield server


class SlowServer(AIOModbusServer):
    """Takes 0.3 seconds to answer requests for address 1."""

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        if request.address == 1:
            await asyncio.sleep(0.3)
        return request.dummy_response()


def test_main_classes_are_exported():
    assert aiomb.AIOModbusClient is AIOModbusClient
    assert aiomb.AIOModbusServer is AIOModbusServer


async def test_server_context_manager_returns_server():
    server = AIOModbusDummy(port=0)
    async with server as entered:
        assert entered is server


async def test_prefix_convention_maps_to_the_right_registers(server):
    server.registers[0] = 42
    server.coils[0] = True
    async with AIOModbusClient(
        HOST, port_of(server), addressing="prefix-convention"
    ) as client:
        assert (await client.read_coils(1)).values == [True]
        assert (await client.read_discrete_inputs(10002)).values == [True]
        assert (await client.read_holding_registers(40001)).decode.to_u16() == 42
        assert (await client.read_input_registers(30008)).decode.to_u16() == 7


@pytest.mark.parametrize("byteorder", ["<", ">"])
@pytest.mark.parametrize("wordorder", ["<", ">"])
@pytest.mark.parametrize(
    "dtype, value, quantity",
    [
        ("i8", [-1, 2], 1),
        ("u8", [1, 2], 1),
        ("i16", [-3], 1),
        ("u16", [7, 8], 2),
        ("f16", [1.5], 1),
        ("i32", [-5, 6], 4),
        ("u32", [123456], 2),
        ("f32", [1.5, -2.5], 4),
        ("i64", [-(2**40)], 4),
        ("u64", [2**40], 4),
        ("f64", [2.5], 4),
        ("c64", [1 + 2j], 4),
        ("c128", [1 + 2j], 8),
    ],
)
async def test_typed_round_trip(server, byteorder, wordorder, dtype, value, quantity):
    async with AIOModbusClient(
        HOST, port_of(server), byteorder=byteorder, wordorder=wordorder
    ) as client:
        await getattr(client, f"write_{dtype}s")(10, value)
        response = await client.read_holding_registers(10, quantity)
        assert getattr(response.decode, f"to_{dtype}s")() == tuple(value)


@pytest.mark.parametrize(
    "byteorder, wordorder, expected",
    [
        (">", ">", "aabbccdd"),
        (">", "<", "ccddaabb"),
        ("<", ">", "ddccbbaa"),
        ("<", "<", "bbaaddcc"),
    ],
)
async def test_order_on_the_wire(server, byteorder, wordorder, expected):
    async with AIOModbusClient(
        HOST, port_of(server), byteorder=byteorder, wordorder=wordorder
    ) as client:
        await client.write_u32s(0, 0xAABBCCDD)
        assert (await client.read_holding_registers(0, 2)).values.hex() == expected


def test_word_swapped_mixed_formats():
    # A u16 (1) followed by a word-swapped f32 (1.5), twice
    one_and_a_half = struct.pack(">f", 1.5)
    record = b"\x00\x01" + one_and_a_half[2:] + one_and_a_half[:2]
    assert Decoder(record, wordorder="<").like("Hf") == (1, 1.5)
    assert list(Decoder(record * 2, wordorder="<").iter_like("Hf")) == [(1, 1.5)] * 2


async def test_last_address_is_usable(server):
    async with AIOModbusClient(HOST, port_of(server)) as client:
        await client.write_multiple_coils(0xFFFF, [True])
        await client.write_u16s(0xFFFF, 9)
        assert (await client.read_coils(0xFFFF)).values == [True]
        assert (await client.read_holding_registers(0xFFFF)).decode.to_u16() == 9
        with pytest.raises(IllegalDataAddressException):
            await client.read_coils(0xFFFF, 2)


async def test_reconnects_after_server_drops_idle_client():
    server = AIOModbusDummy(port=0, read_timeout=0.1)
    async with asyncio.timeout(5), server:
        async with AIOModbusClient(HOST, port_of(server)) as client:
            await client.read_coils(0)
            await asyncio.sleep(0.4)
            assert not client.is_connected()
            await client.read_coils(0)
            assert client.is_connected()


async def test_concurrent_requests_share_one_lazy_connection(server):
    client = AIOModbusClient(HOST, port_of(server))
    try:
        responses = await asyncio.gather(
            *(client.read_input_registers(i) for i in range(20))
        )
        assert [r.decode.to_u16() for r in responses] == list(range(20))
        assert len(server._tasks) == 1
    finally:
        await client.close()


async def test_timeout_only_affects_its_own_request():
    server = SlowServer(port=0)
    async with asyncio.timeout(5), server:
        async with AIOModbusClient(HOST, port_of(server)) as client:
            await client.read_coils(0)
            connection = client._connection
            slow = asyncio.create_task(client.read_input_registers(1))
            await asyncio.sleep(0.05)
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.05):
                    await client.read_input_registers(2)
            assert (await slow).decode.to_u16() == 1
            # The late response to the abandoned request is ignored
            assert (await client.read_input_registers(3)).decode.to_u16() == 3
            assert client._connection is connection


async def test_client_timeout_option():
    server = SlowServer(port=0)
    async with asyncio.timeout(5), server:
        async with AIOModbusClient(HOST, port_of(server), timeout=0.05) as client:
            with pytest.raises(TimeoutError):
                await client.read_coils(1)


async def test_close_fails_requests_in_progress():
    server = SlowServer(port=0)
    async with asyncio.timeout(5), server:
        client = AIOModbusClient(HOST, port_of(server))
        await client.connect()
        task = asyncio.create_task(client.read_coils(1))
        await asyncio.sleep(0.05)
        await client.close()
        with pytest.raises(ConnectionError):
            await task


@pytest.mark.parametrize(
    "pdu, expected",
    [
        ("2b", "ab01"),  # Unsupported function code
        ("", "8001"),  # Empty request
        ("030000ffff", "8303"),  # Quantity too large
        ("0300000000", "8303"),  # Quantity too small
        ("030000", "8303"),  # Too short
        ("03ffff0002", "8302"),  # Past the last address
        ("0500001234", "8503"),  # Invalid coil value
    ],
)
async def test_server_answers_invalid_requests(server, pdu, expected):
    reader, writer = await asyncio.open_connection(HOST, port_of(server))
    try:
        data = bytes.fromhex(pdu)
        # Twice, as the connection should remain usable
        for transaction_id in (1, 2):
            writer.write(struct.pack(">HHHB", transaction_id, 0, len(data) + 1, 1))
            writer.write(data)
            async with asyncio.timeout(1):
                reply = await reader.readexactly(9)
            assert reply[:7] == struct.pack(">HHHB", transaction_id, 0, 3, 1)
            assert reply[7:].hex() == expected
    finally:
        writer.close()
        await writer.wait_closed()


async def test_unit_id_mismatch():
    async def respond(reader, writer):
        header = await reader.readexactly(12)
        writer.write(header[:2] + bytes.fromhex("0000 0004 63 01 01 00"))
        await reader.read()
        writer.close()

    async with await asyncio.start_server(respond, HOST, 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with AIOModbusClient(HOST, port) as client:
            with pytest.raises(ServerResponseError, match="Unit ID mismatch"):
                await client.read_coils(0)


def test_exception_messages_and_unknown_codes():
    known = ModbusException.from_bytes(b"\x83\x02")
    assert isinstance(known, IllegalDataAddressException)
    assert (
        str(known) == "IllegalDataAddressException (function code 3, exception code 2)"
    )

    unknown = ModbusException.from_bytes(b"\x83\x09")
    assert unknown.exception_code == 9
    assert unknown.to_bytes() == b"\x83\x09"
    assert "exception code 9" in str(unknown)

    assert str(IllegalFunctionException(3, "bad")) == "bad"
    assert IllegalDataValueException(3).exception_code == 3
    with pytest.raises(ServerResponseError, match="length should be 2"):
        ModbusException.from_bytes(b"\x83")
