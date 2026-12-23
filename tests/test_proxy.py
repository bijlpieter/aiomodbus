import asyncio
import struct
from typing import Any

import pytest

from helpers import DictServer

from aiomb import AIOModbusClient, AIOModbusProxy, AIOModbusServer
from aiomb.exception import (
    GatewayPathUnavailableException,
    GatewayTargetDeviceFailedToRespondException,
    IllegalDataAddressException,
    IllegalFunctionException,
    ModbusException,
)
from aiomb.functions import ModbusRequest, ModbusResponse, WriteRequest

HOST = "127.0.0.1"


@pytest.fixture(autouse=True)
async def limit_duration():
    async with asyncio.timeout(15):
        yield


def connect(server: AIOModbusServer, **kwargs: Any) -> AIOModbusClient:
    return AIOModbusClient(HOST, server.port, **kwargs)


class Device(DictServer):
    """Records the unit IDs of requests, and can be slow or return an error."""

    def __init__(self, delay: float = 0, error: ModbusException | None = None):
        super().__init__(port=0)
        self.delay = delay
        self.error = error
        self.uids: list[int] = []

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        self.uids.append(uid)
        await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return await super().handle(request, uid)


async def exchange(port: int, pdu: bytes) -> bytes:
    reader, writer = await asyncio.open_connection(HOST, port)
    try:
        writer.write(struct.pack(">HHHB", 7, 0, len(pdu) + 1, 3) + pdu)
        header = await reader.readexactly(7)
        length = struct.unpack(">H", header[4:6])[0]
        return header + await reader.readexactly(length - 1)
    finally:
        writer.close()
        await writer.wait_closed()


async def test_responses_are_the_same_as_without_a_proxy():
    pdus = [
        "0f 0003 000a 02 cd01",
        "05 0004 ff00",
        "10 0001 0002 04 000a0102",
        "06 0009 abcd",
        "01 0000 0013",
        "02 0000 0009",
        "03 0000 000a",
        "04 0005 0003",
        "03 ffff 0002",  # Invalid address
        "03 0000 0000",  # Invalid quantity
        "2b 0e 01 00",  # Unsupported function code
    ]
    async with Device() as device, Device() as reference:
        # Options of the client should not affect what is passed on
        options: dict[str, Any] = {"byteorder": "<", "wordorder": "<", "uid": 9}
        client = connect(device, addressing="one-based", **options)
        async with AIOModbusProxy(client, port=0) as proxy:
            for pdu in pdus:
                data = bytes.fromhex(pdu)
                expected = await exchange(reference.port, data)
                assert await exchange(proxy.port, data) == expected, pdu
        assert device.registers == reference.registers != {}
        assert device.coils == reference.coils != {}
        assert device.uids == reference.uids == [3] * 8


async def test_unit_ids():
    async with Device() as a, Device() as b:
        client_b = connect(b)
        targets = {1: connect(a), 2: client_b, 3: (client_b, 1)}
        async with (
            AIOModbusProxy(targets, port=0) as proxy,
            connect(proxy) as client,
        ):
            for uid in (1, 2, 3):
                await client.write_u16(uid, uid, uid=uid)
            assert (a.registers, a.uids) == ({1: 1}, [1])
            assert (b.registers, b.uids) == ({2: 2, 3: 3}, [2, 1])
            with pytest.raises(GatewayPathUnavailableException):
                await client.read_u16(0, uid=4)


async def test_custom_route():
    class Proxy(AIOModbusProxy):
        def __init__(self, low: AIOModbusClient, high: AIOModbusClient):
            super().__init__(low, port=0)
            self.high = high

        async def route(self, request, uid):
            if isinstance(request, WriteRequest):
                raise IllegalFunctionException(0)
            if request.range().start >= 100:
                return self.high, 5
            return await super().route(request, uid)

    async with Device() as low, Device() as high:
        low.registers[1] = 1
        high.registers[100] = 2
        high_client = connect(high)
        async with Proxy(connect(low), high_client) as proxy, connect(proxy) as client:
            assert await client.read_u16(1) == 1
            assert await client.read_u16(100) == 2
            assert (low.uids, high.uids) == ([1], [5])
            with pytest.raises(IllegalFunctionException) as info:
                await client.write_u16(0, 1)
            assert info.value.fc() == 16
        assert not high_client.is_connected()


@pytest.mark.parametrize("code", [2, 6, 99])
async def test_errors_of_the_device_are_passed_on(code):
    async with Device(error=ModbusException(3, exception_code=code)) as device:
        async with (
            AIOModbusProxy(connect(device), port=0) as proxy,
            connect(proxy) as client,
        ):
            with pytest.raises(ModbusException) as info:
                await client.read_u16(0)
            assert info.value.exception_code == code
            assert isinstance(info.value, IllegalDataAddressException) == (code == 2)


async def test_device_that_goes_offline():
    async with Device() as device:
        port = device.port
        target = connect(device)
    # It is not needed to start the proxy
    async with AIOModbusProxy(target, port=0) as proxy, connect(proxy) as client:
        with pytest.raises(GatewayPathUnavailableException):
            await client.read_u16(0)

        device._port = port
        async with device:
            assert await client.read_u16(0) == 0
        with pytest.raises(GatewayPathUnavailableException):
            await client.read_u16(0)


@pytest.mark.parametrize(
    "timeout, handle_timeout",
    [(0.1, 5), (5, 0.1)],
)
async def test_slow_device(timeout, handle_timeout):
    async with Device(delay=0.3) as device:
        proxy = AIOModbusProxy(
            connect(device, timeout=timeout), port=0, handle_timeout=handle_timeout
        )
        async with proxy, connect(proxy) as client:
            with pytest.raises(GatewayTargetDeviceFailedToRespondException):
                await client.read_u16(0)


@pytest.mark.parametrize(
    "respond",
    [
        b"",  # Closes the connection
        bytes.fromhex("0001 0000 0005 01 04 02 0000"),  # Wrong function code
        bytes.fromhex("0001 0009 0005 01 03 02 0000"),  # Not Modbus
    ],
)
async def test_invalid_response(respond):
    async def on_connect(reader, writer):
        await reader.readexactly(12)
        writer.write(respond)
        writer.close()

    async with await asyncio.start_server(on_connect, HOST, 0) as server:
        target = AIOModbusClient(HOST, server.sockets[0].getsockname()[1])
        async with AIOModbusProxy(target, port=0) as proxy, connect(proxy) as client:
            with pytest.raises(GatewayTargetDeviceFailedToRespondException):
                await client.read_u16(0)


async def test_default_timeouts_let_the_client_notice_a_dead_connection():
    target = AIOModbusClient(HOST)
    proxy = AIOModbusProxy(target)
    assert target.timeout is not None
    assert target.timeout < proxy.handle_timeout
    assert proxy.handle_timeout + proxy.read_timeout < proxy.total_timeout


@pytest.mark.parametrize("max_concurrent", [1, 2])
async def test_max_concurrent(max_concurrent):
    active = highest = 0

    class CountingClient(AIOModbusClient):
        async def request(self, request, *, uid=None):
            nonlocal active, highest
            active += 1
            highest = max(highest, active)
            try:
                return await super().request(request, uid=uid)
            finally:
                active -= 1

    async with Device(delay=0.02) as device:
        target = CountingClient(HOST, device.port)
        proxy = AIOModbusProxy(target, port=0, max_concurrent=max_concurrent)
        async with proxy:

            async def read(address: int) -> int:
                async with connect(proxy) as client:
                    return await client.read_u16(address, table="input")

            values = await asyncio.gather(*(read(i) for i in range(6)))
            assert values == list(range(6))
            assert len(device.clients) == 1
        assert highest == max_concurrent
        assert not target.is_connected()

    with pytest.raises(ValueError):
        AIOModbusProxy(target, max_concurrent=0)


async def test_waiting_requests_time_out():
    async with Device(delay=0.4) as device:
        proxy = AIOModbusProxy(connect(device), port=0, handle_timeout=0.5)
        async with proxy, connect(proxy) as a, connect(proxy) as b:
            first = asyncio.create_task(a.read_u16(0))
            await asyncio.sleep(0.05)
            with pytest.raises(GatewayTargetDeviceFailedToRespondException):
                await b.read_u16(0)
            assert await first == 0
            await asyncio.sleep(0.4)  # Until the device handled the abandoned request
            assert await b.read_u16(0) == 0
