"""How connections are numbered, checked and closed."""

import asyncio
from typing import Any

import pytest

from aiomb import AIOModbusClient, AIOModbusDummy, AIOModbusServer
from aiomb.exception import IllegalDataAddressException, IllegalDataValueException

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


async def test_the_same_error_can_be_raised_for_all_requests():
    error = IllegalDataAddressException(3)

    class Refuse(AIOModbusServer):
        async def handle(self, request, uid):
            raise error

    async with (
        Refuse(port=0) as server,
        AIOModbusClient(HOST, server.port) as client,
    ):
        for request in (client.read_coils(0), client.write_u16s(0, 1)):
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
