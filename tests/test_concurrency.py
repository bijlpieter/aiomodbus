"""Tests of the limit on how many requests a client sends at the same time."""

import asyncio

import pytest

from aiomb import AIOModbusClient, AIOModbusProxy
from aiomb.exception import IllegalDataAddressException
from aiomb.functions import ModbusRequest, ReadHoldingRegisters
from aiomb.mbap import MBAPHeader

HOST = "127.0.0.1"


class Device:
    """
    Handles requests at the same time, and remembers the most there were at once.
    Address 100 is not answered, and address 200 gives an error.
    """

    def __init__(self, delay: float = 0.02):
        self.delay = delay
        self.active = self.most = self.connections = 0
        self.addresses: list[int] = []

    async def __aenter__(self):
        self._server = await asyncio.start_server(self._serve, HOST, 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *args):
        self._server.close()

    async def _serve(self, reader, writer):
        self.connections += 1
        tasks = set()
        try:
            while True:
                header = MBAPHeader.from_bytes(await reader.readexactly(7))
                pdu = await reader.readexactly(header.length - 1)
                tasks.add(asyncio.create_task(self._answer(writer, header, pdu)))
        except (asyncio.IncompleteReadError, ConnectionError):
            for task in tasks:
                task.cancel()
            writer.close()

    async def _answer(self, writer, header, pdu):
        request = ModbusRequest.parse_request(pdu)
        assert isinstance(request, ReadHoldingRegisters)
        self.addresses.append(request.address)
        self.active += 1
        self.most = max(self.most, self.active)
        await asyncio.sleep(self.delay)
        self.active -= 1
        if request.address == 100:
            return
        response = b"\x83\x02"
        if request.address != 200:
            response = request.make_response(bytes(2 * request.quantity)).to_bytes()
        header = MBAPHeader(header.transaction_id, 0, 1 + len(response), header.unit_id)
        writer.write(header.to_bytes() + response)


@pytest.mark.parametrize(("limit", "most"), [(1, 1), (3, 3), (None, 12)])
async def test_limit(limit, most):
    async with (
        asyncio.timeout(10),
        Device() as device,
        AIOModbusClient(HOST, device.port, max_concurrent=limit) as client,
    ):
        await asyncio.gather(*(client.read_u16(i) for i in range(12)))
        assert device.most == most
        assert device.addresses == list(range(12))
        assert device.connections == 1


async def test_waiting_does_not_count_towards_timeout():
    async with (
        asyncio.timeout(10),
        Device(delay=0.1) as device,
        AIOModbusClient(HOST, device.port, timeout=0.4, max_concurrent=1) as client,
    ):
        await asyncio.gather(*(client.read_u16(i) for i in range(8)))  # 0.8 seconds


async def test_next_request_is_sent_after_a_failed_one():
    async with (
        asyncio.timeout(10),
        Device() as device,
        AIOModbusClient(HOST, device.port, timeout=0.3, max_concurrent=1) as client,
    ):
        results = await asyncio.gather(
            *(client.read_u16(address) for address in (1, 200, 2, 100, 3)),
            return_exceptions=True,
        )
        assert [results[i] for i in (0, 2, 4)] == [0, 0, 0]
        assert isinstance(results[1], IllegalDataAddressException)
        assert isinstance(results[3], TimeoutError)


async def test_cancelled_requests_do_not_use_a_turn():
    async with (
        asyncio.timeout(10),
        Device(delay=0.1) as device,
        AIOModbusClient(HOST, device.port, max_concurrent=1) as client,
    ):
        tasks = [asyncio.create_task(client.read_u16(i)) for i in range(4)]
        await asyncio.sleep(0.05)
        tasks[0].cancel()  # In progress
        tasks[2].cancel()  # Waits for its turn
        results = await asyncio.gather(*tasks, return_exceptions=True)
        assert [results[1], results[3]] == [0, 0]
        assert device.addresses == [0, 1, 3]


@pytest.mark.parametrize("reconnect", [False, True])
async def test_waiting_requests_fail_when_closed(reconnect):
    async with asyncio.timeout(10), Device(delay=0.1) as device:
        client = AIOModbusClient(HOST, device.port, max_concurrent=1)
        tasks = [asyncio.create_task(client.read_u16(i)) for i in range(5)]
        await asyncio.sleep(0.05)
        await (client.reconnect() if reconnect else client.close())
        results = await asyncio.gather(*tasks, return_exceptions=True)
        assert all(isinstance(result, ConnectionError) for result in results)
        assert device.addresses == [0]
        assert client.is_connected() == reconnect

        assert await client.read_u16(7) == 0  # Can still be used
        assert device.connections == 2
        await client.close()


async def test_one_at_a_time_by_default():
    async with (
        asyncio.timeout(10),
        Device() as device,
        AIOModbusClient(HOST, device.port) as client,
    ):
        await asyncio.gather(*(client.read_u16(i) for i in range(4)))
        assert device.most == 1


async def test_proxy_uses_the_limit_of_its_client():
    async with asyncio.timeout(10), Device() as device:
        target = AIOModbusClient(HOST, device.port, max_concurrent=2)
        async with AIOModbusProxy(target, port=0) as proxy:
            clients = [AIOModbusClient(HOST, proxy.port) for _ in range(6)]
            await asyncio.gather(*(client.read_u16(0) for client in clients))
            for client in clients:
                await client.close()
        assert device.most == 2


@pytest.mark.parametrize("limit", [0, -1])
def test_invalid_limit(limit):
    with pytest.raises(ValueError, match="at least 1"):
        AIOModbusClient(HOST, max_concurrent=limit)
