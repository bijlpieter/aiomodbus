"""Tests that run a real client against a real server over a local TCP connection."""

import asyncio
import struct
from contextlib import suppress

import pytest

import aiomb
from helpers import DictServer, generate_response

from aiomb.client import AIOModbusClient
from aiomb.exception import (
    IllegalDataAddressException,
    IllegalDataValueException,
    IllegalFunctionException,
    ModbusException,
    ServerResponseError,
)
from aiomb.functions import (
    ModbusRequest,
    ModbusResponse,
    ReadCoils,
    WriteMultipleCoils,
    WriteMultipleRegisters,
    WriteSingleCoil,
    WriteSingleRegister,
)
from aiomb.server import AIOModbusServer

HOST = "127.0.0.1"


@pytest.fixture
async def server():
    server = DictServer(port=0)
    async with asyncio.timeout(10), server:
        yield server


class SlowServer(AIOModbusServer):
    """Takes 0.3 seconds to answer requests for address 1."""

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        if request.address == 1:
            await asyncio.sleep(0.3)
        return generate_response(request)


def test_main_classes_are_exported():
    assert aiomb.AIOModbusClient is AIOModbusClient
    assert aiomb.AIOModbusServer is AIOModbusServer


async def test_server_context_manager_returns_server():
    server = DictServer(port=0)
    async with server as entered:
        assert entered is server


async def test_port():
    server = DictServer(port=0)
    assert server.port == 0
    async with server:
        port = server.port
        assert port != 0
        async with AIOModbusClient(HOST, port) as client:
            assert await client.read_u16(0) == 0
    assert server.port == 0


async def test_clients(server):
    async def wait_for(count: int) -> None:
        while len(server.clients) != count:
            await asyncio.sleep(0.01)

    assert server.clients == []
    async with AIOModbusClient(HOST, server.port) as client:
        await client.read_coils(0)
        assert client._connection is not None
        address = client._connection._writer.get_extra_info("sockname")
        assert server.clients == [address]
        async with AIOModbusClient(HOST, server.port):
            await wait_for(2)
        await wait_for(1)
        assert server.clients == [address]
    await wait_for(0)

    async with AIOModbusClient(HOST, server.port) as client:
        await client.read_coils(0)
        await server.close()
        assert server.clients == []


def test_request_range():
    assert WriteSingleCoil(5, True).range() == range(5, 6)
    assert WriteSingleRegister(5, b"ab").range() == range(5, 6)
    assert WriteMultipleRegisters(5, b"abcd").range() == range(5, 7)
    assert WriteMultipleCoils(5, [True] * 3).range() == range(5, 8)
    assert ReadCoils(5, 4).range() == range(5, 9)


async def test_prefix_convention_maps_to_the_right_registers(server):
    server.registers[0] = 42
    server.coils[0] = True
    async with AIOModbusClient(
        HOST, server.port, addressing="prefix-convention"
    ) as client:
        assert (await client.read_coils(1)).values == [True]
        assert (await client.read_discrete_inputs(10002)).values == [True]
        assert await client.read_u16(40001) == 42
        assert await client.read_u16(30008, table="input") == 7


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
        HOST, server.port, byteorder=byteorder, wordorder=wordorder
    ) as client:
        await getattr(client, f"write_{dtype}s")(10, value)
        read = getattr(client, f"read_{dtype}s")
        assert await read(10, len(value)) == tuple(value)
        assert len(server.registers) == quantity
        if dtype not in ("i8", "u8"):
            assert await getattr(client, f"read_{dtype}")(10) == value[0]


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
        HOST, server.port, byteorder=byteorder, wordorder=wordorder
    ) as client:
        await client.write_u32(0, 0xAABBCCDD)
        assert (await client.read_holding_registers(0, 2)).values.hex() == expected


async def test_read_input_table(server):
    async with AIOModbusClient(
        HOST, server.port, addressing="prefix-convention"
    ) as client:
        # Input registers return their own address
        assert await client.read_u16s(30006, 2, table="input") == (5, 6)
        assert await client.read_u32(30002, table="input") == 0x00010002
        assert await client.read_bytes(30002, 2, table="input") == b"\0\x01\0\x02"
        with pytest.raises(ValueError, match="Unknown table"):
            await client.read_u16(1, table="inputs")  # type: ignore


async def test_read_uid_is_keyword_only(server):
    # Otherwise, a quantity would be mistaken for a unit ID
    async with AIOModbusClient(HOST, server.port) as client:
        assert await client.read_u16(0, uid=2) == 0
        with pytest.raises(TypeError):
            await client.read_u32(0, 2)  # type: ignore


async def test_read_count_limits(server):
    async with AIOModbusClient(HOST, server.port) as client:
        assert len(await client.read_f32s(0, 62)) == 62
        with pytest.raises(IllegalDataValueException):
            await client.read_f32s(0, 63)
        for count in (0, -1):
            with pytest.raises(IllegalDataValueException):
                await client.read_f32s(0, count)
        with pytest.raises(ValueError, match="even numbers"):
            await client.read_u8s(0, 3)


@pytest.mark.parametrize("wordorder", ["<", ">"])
async def test_read_str_and_bytes(server, wordorder):
    async with AIOModbusClient(
        HOST, server.port, byteorder="<", wordorder=wordorder
    ) as client:
        await client.write_multiple_registers(0, b"AB C1 \0\0\0\0")
        assert await client.read_str(0, 5) == "AB C1 "
        assert await client.read_bytes(0, 5) == b"AB C1 \0\0\0\0"
        assert await client.read_str(3, 2) == ""

        await client.write_multiple_registers(0, "é1\0".encode("utf-16-be"))
        assert await client.read_str(0, 3, encoding="utf-16-be") == "é1"

        await client.write_multiple_registers(0, b"A\xff")
        with pytest.raises(UnicodeDecodeError):
            await client.read_str(0)
        assert await client.read_str(0, errors="replace") == "A\ufffd"


@pytest.mark.parametrize("byteorder", ["<", ">"])
async def test_read_register_bits(server, byteorder):
    async with AIOModbusClient(HOST, server.port, byteorder=byteorder) as client:
        await client.write_u16s(0, [0b1001, 0x8000])
        bits = await client.read_register_bits(0, 2)
        assert len(bits) == 32
        assert [i for i, bit in enumerate(bits) if bit] == [0, 3, 31]
        assert await client.read_register_bits(0) == bits[:16]


async def test_read_bits(server):
    # Every table has an offset of its own
    async with AIOModbusClient(HOST, server.port, addressing=(1, 11, 0, 0)) as client:
        await client.write_multiple_coils(1, [True, False, True])
        assert await client.read_bits(1, 3) == [True, False, True]
        assert await client.read_bit(2) is False
        assert await client.read_bit(3) is True
        # Discrete inputs are True for odd addresses
        assert await client.read_bits(11, 3, table="discrete") == [False, True, False]
        assert await client.read_bit(12, table="discrete") is True
        for table in ("holding", "coils"):
            with pytest.raises(ValueError, match=f"Unknown table: '{table}'"):
                await client.read_bit(1, table=table)  # type: ignore


async def test_last_address_is_usable(server):
    async with AIOModbusClient(HOST, server.port) as client:
        await client.write_multiple_coils(0xFFFF, [True])
        await client.write_u16(0xFFFF, 9)
        assert (await client.read_coils(0xFFFF)).values == [True]
        assert await client.read_u16(0xFFFF) == 9
        with pytest.raises(IllegalDataAddressException):
            await client.read_coils(0xFFFF, 2)


async def test_address_errors_show_the_sent_address():
    """Requests are refused before connecting, so this does not need a server."""
    client = AIOModbusClient("127.0.0.1", 1, addressing="prefix-convention")
    message = r"Address -40000 is .* \(holding registers start at 40001 .* so 1 is sent"
    with pytest.raises(IllegalDataAddressException, match=message):
        await client.read_u16(1)
    with pytest.raises(IllegalDataAddressException, match=message):
        await client.write_u16(1, 5)
    with pytest.raises(IllegalDataAddressException, match=r"^Address 65536 is .*coils"):
        await client.write_multiple_coils(0x10000, [True, False])

    client = AIOModbusClient("127.0.0.1", 1)
    with pytest.raises(IllegalDataAddressException, match="should be 0 to 65535$"):
        await client.read_u16(-1)


async def test_reconnects_after_server_drops_idle_client():
    server = DictServer(port=0, read_timeout=0.1)
    async with asyncio.timeout(5), server:
        async with AIOModbusClient(HOST, server.port) as client:
            await client.read_coils(0)
            await asyncio.sleep(0.4)
            assert not client.is_connected()
            await client.read_coils(0)
            assert client.is_connected()


async def test_concurrent_requests_share_one_lazy_connection(server):
    client = AIOModbusClient(HOST, server.port, max_concurrent=None)
    try:
        values = await asyncio.gather(
            *(client.read_u16(i, table="input") for i in range(20))
        )
        assert values == list(range(20))
        assert len(server.clients) == 1
    finally:
        await client.close()


async def test_timeout_only_affects_its_own_request():
    server = SlowServer(port=0)
    async with asyncio.timeout(5), server:
        async with AIOModbusClient(HOST, server.port, max_concurrent=None) as client:
            await client.read_coils(0)
            connection = client._connection
            slow = asyncio.create_task(client.read_u16(1, table="input"))
            await asyncio.sleep(0.05)
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.05):
                    await client.read_input_registers(2)
            assert await slow == 1
            # The late response to the abandoned request is ignored
            assert await client.read_u16(3, table="input") == 3
            assert client._connection is connection


async def test_client_timeout_option():
    server = SlowServer(port=0)
    async with asyncio.timeout(5), server:
        async with AIOModbusClient(HOST, server.port, timeout=0.05) as client:
            with pytest.raises(TimeoutError):
                await client.read_coils(1)


async def wait_until(condition) -> None:
    async with asyncio.timeout(3):
        while not condition():
            await asyncio.sleep(0.01)


async def test_idle_timeout():
    server = SlowServer(port=0)
    async with asyncio.timeout(5), server:
        async with AIOModbusClient(HOST, server.port, idle_timeout=0.15) as client:
            # Requests postpone it, also if they take longer than the timeout
            await client.read_coils(1)
            for _ in range(4):
                await asyncio.sleep(0.08)
                assert client.is_connected()
                await client.read_coils(0)
            await wait_until(lambda: not client.is_connected())
            await wait_until(lambda: not server.clients)

            await client.read_coils(0)
            assert client.is_connected()

        # Also without any requests
        async with AIOModbusClient(HOST, server.port, idle_timeout=0.05) as client:
            await wait_until(lambda: not client.is_connected())

        async with AIOModbusClient(HOST, server.port, idle_timeout=None) as client:
            await client.read_coils(0)
            assert client._connection is not None
            assert client._connection._idle_timer is None


async def test_reconnects_if_nothing_is_received():
    connections = 0

    async def respond(reader, writer):
        """Only the second connection works."""
        nonlocal connections
        connections += 1
        is_working = connections > 1
        with suppress(asyncio.IncompleteReadError):
            while True:
                header = await reader.readexactly(12)
                if is_working:
                    writer.write(header[:2] + bytes.fromhex("0000 0004 01 01 01 01"))
        writer.close()

    async with asyncio.timeout(5), await asyncio.start_server(respond, HOST, 0) as s:
        port = s.sockets[0].getsockname()[1]
        async with AIOModbusClient(HOST, port, timeout=0.1) as client:
            with pytest.raises(TimeoutError):
                await client.read_coils(0)
            assert not client.is_connected()
            assert (await client.read_coils(0)).values == [True]
            assert connections == 2


async def test_timeout_keeps_a_working_connection():
    class Server(AIOModbusServer):
        async def _handle_client(self, reader, writer):
            """Responds to all but address 1."""
            header, pdu = await self._handle_client_read(reader)
            request = ModbusRequest.parse_request(pdu)
            if request.address != 1:
                await self._handle_client_write(
                    writer, header, generate_response(request)
                )

    server = Server(port=0)
    async with asyncio.timeout(5), server:
        async with AIOModbusClient(
            HOST, server.port, timeout=0.2, max_concurrent=None
        ) as client:
            connection = client._connection
            lost = asyncio.create_task(client.read_coils(1))
            await asyncio.sleep(0.05)
            await client.read_coils(0)
            with pytest.raises(TimeoutError):
                await lost
            assert client._connection is connection
            await client.read_coils(0)
            assert client.is_connected()


async def test_requests_in_progress_finish_if_another_times_out():
    # The first request times out after 0.25 s, before the server responds at 0.3 s.
    # The second one has to wait for that, and has until 0.4 s.
    server = SlowServer(port=0)
    async with asyncio.timeout(5), server:
        async with AIOModbusClient(
            HOST, server.port, timeout=0.25, max_concurrent=None
        ) as client:
            first = asyncio.create_task(client.read_coils(1))
            await asyncio.sleep(0.15)
            second = asyncio.create_task(client.read_coils(0))
            with pytest.raises(TimeoutError):
                await first
            await client.read_coils(0)  # On a new connection
            assert len(server.clients) == 2
            await second
            await wait_until(lambda: len(server.clients) == 1)

            # Closing the client also closes a replaced connection
            first = asyncio.create_task(client.read_coils(1))
            await asyncio.sleep(0.15)
            second = asyncio.create_task(client.read_coils(0))
            with pytest.raises(TimeoutError):
                await first
        with pytest.raises(ConnectionError):
            await second


async def test_close_fails_requests_in_progress():
    server = SlowServer(port=0)
    async with asyncio.timeout(5), server:
        client = AIOModbusClient(HOST, server.port)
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
    reader, writer = await asyncio.open_connection(HOST, server.port)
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
