"""How clients and servers are called, connect and close."""

import asyncio
import gc
import inspect
import socket
from typing import Any

import pytest

from aiomb import (
    AIOModbusClient,
    AIOModbusDummy,
    AIOModbusMemoryServer,
    AIOModbusProxy,
    AIOModbusServer,
    AIOModbusSpecificationServer,
)
from aiomb.exception import IllegalDataAddressException, IllegalDataValueException
from aiomb.memory import RegisterMemory

HOST = "127.0.0.1"


async def test_transaction_ids_start_again_and_skip_pending_ones():
    async with (
        AIOModbusDummy(port=0) as server,
        AIOModbusClient(HOST, server.port) as client,
    ):
        connection = await client._conn()
        connection._last_transaction_id = 0xFFFE
        assert connection._next_transaction_id() == 0xFFFF
        future = asyncio.get_running_loop().create_future()
        connection._pending[1] = future  # Still waits for a response
        assert connection._next_transaction_id() == 2
        del connection._pending[1]

        connection._pending = dict.fromkeys(range(1, 0x10000), future)
        with pytest.raises(ConnectionError, match="Too many requests"):
            await client.read_u16(0)
        connection._pending = {}
        assert await client.read_u16(5, table="input") == 5


async def test_no_new_clients_while_closing():
    started = asyncio.Event()

    class SlowToStop(AIOModbusServer):
        async def read_coils_request(self, address, quantity, uid):
            started.set()
            try:
                await asyncio.sleep(10)
            finally:
                await asyncio.sleep(0.2)
            return [False]

    server = SlowToStop(port=0)
    await server.serve()
    port = server.port
    async with AIOModbusClient(HOST, port) as client:
        request = asyncio.create_task(client.read_coils(0))
        await started.wait()
        closing = asyncio.create_task(server.close())
        await asyncio.sleep(0.05)
        assert not closing.done()
        with pytest.raises(OSError):
            async with asyncio.timeout(5):
                await asyncio.open_connection(HOST, port)
        await closing
        with pytest.raises((OSError, EOFError)):
            await request


# If asyncio accepts a client but did not pass it on yet, it warns about this itself
@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
@pytest.mark.parametrize("steps", range(10))
async def test_client_that_connects_just_before_closing(steps):
    """Its handler can be cancelled before it has started."""
    server = AIOModbusServer(port=0)
    await server.serve()
    with socket.create_connection((HOST, server.port)):
        for _ in range(steps):  # Of the event loop, one of them is the wrong moment
            await asyncio.sleep(0)
        async with asyncio.timeout(2):
            await server.close()
        assert not server.clients
        await asyncio.sleep(0.05)
    gc.collect()  # Causes the warnings now, instead of during another test


async def test_the_same_error_can_be_raised_for_all_requests():
    error = IllegalDataAddressException(3)

    class Refuse(AIOModbusServer):
        async def handle(self, request, uid):
            raise error

    async with (
        Refuse(port=0) as server,
        AIOModbusClient(HOST, server.port) as client,
    ):
        for request in (client.read_coils(0), client.write_u16(0, 1)):
            with pytest.raises(IllegalDataAddressException):
                await request
    assert error.fc() == 3


@pytest.mark.parametrize("option", ["byteorder", "wordorder", "addressing"])
def test_invalid_options(option):
    options: dict[str, Any] = {option: "big"}
    with pytest.raises(ValueError, match="big"):
        AIOModbusClient(HOST, **options)


async def test_invalid_quantities_are_not_sent():
    client = AIOModbusClient(HOST, 1)
    with pytest.raises(IllegalDataValueException, match="should be 1 to 123"):
        await client.write_u16s(0, [0] * 124)
    with pytest.raises(IllegalDataValueException, match="should be 1 to 1968"):
        await client.write_multiple_coils(0, [])


async def test_reconnect():
    async with AIOModbusDummy(port=0) as server:
        client = AIOModbusClient(HOST, server.port)
        await client.reconnect()  # Also works without a connection
        assert await client.read_u16(5, table="input") == 5
        first = client._connection
        await client.reconnect()
        assert first is not None and first.is_closing()
        assert client.is_connected() and client._connection is not first
        assert await client.read_u16(5, table="input") == 5
        await client.close()


async def test_serve_forever():
    server = AIOModbusDummy(port=0)
    async with asyncio.timeout(10):
        task = asyncio.create_task(server.serve_forever())
        while server.port == 0:
            await asyncio.sleep(0.01)
        port = server.port
        async with AIOModbusClient(HOST, port) as client:
            assert await client.read_u16(5, table="input") == 5
            assert not task.done()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        with pytest.raises(OSError):
            await asyncio.open_connection(HOST, port)


@pytest.mark.parametrize("byteorder", ["<", ">"])
async def test_write_single_register(byteorder):
    async with (
        AIOModbusDummy(port=0, byteorder=byteorder) as server,
        AIOModbusClient(HOST, server.port, byteorder=byteorder) as client,
    ):
        await client.write_single_register(0, 1.5)
        assert server.holding.read_f16(0) == 1.5
        await client.write_single_register(0, -2)
        assert server.holding.read_i16(0) == -2
        await client.write_single_register(0, 0xFFFF)
        assert server.holding.read_u16(0) == 0xFFFF
        await client.write_single_register(0, b"ab")
        assert server.holding.read_bytes(0) == b"ab"
        for value in (-0x8001, 0x10000):
            with pytest.raises(ValueError, match="between -32768 and 65535"):
                await client.write_single_register(0, value)
        assert server.holding.read_bytes(0) == b"ab"


def get_positional(function: Any) -> list[str]:
    parameters = inspect.signature(function).parameters.values()
    return [p.name for p in parameters if p.kind is p.POSITIONAL_OR_KEYWORD]


def test_options_are_keyword_only():
    assert get_positional(AIOModbusClient) == ["host", "port"]
    assert get_positional(AIOModbusServer) == ["host", "port"]
    assert get_positional(AIOModbusMemoryServer) == ["host", "port"]
    assert get_positional(AIOModbusDummy) == ["host", "port"]
    assert get_positional(AIOModbusProxy) == ["target", "host", "port"]
    assert get_positional(AIOModbusSpecificationServer) == ["values", "host", "port"]
    checked = 0
    for name, method in inspect.getmembers(AIOModbusClient, inspect.isfunction):
        if not name.startswith("_") and "uid" in inspect.signature(method).parameters:
            assert "uid" not in get_positional(method), name
            checked += 1
    assert checked > 40


def test_client_and_memory_have_the_same_methods():
    def get_methods(cls: type) -> dict[str, list[str]]:
        return {
            name: get_positional(method)
            for name, method in inspect.getmembers(cls, inspect.isfunction)
            if name.startswith(("read_", "write_")) and name[-1] != "_"
        }

    client, memory = get_methods(AIOModbusClient), get_methods(RegisterMemory)
    # The memory can also write bytes, and has no methods of its own for the others
    assert memory.keys() - client.keys() == {"write_bytes"}
    for name in memory.keys() & client.keys():
        assert memory[name] == client[name], name


async def test_methods_for_several_values_need_a_sequence():
    client = AIOModbusClient(HOST, 1)
    with pytest.raises(TypeError, match="Should be a sequence of values, not 5"):
        await client.write_u16s(0, 5)  # type: ignore
    with pytest.raises(TypeError, match="Should be a sequence of values, not 1.5"):
        RegisterMemory().write_f32s(0, 1.5)  # type: ignore
