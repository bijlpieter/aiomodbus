"""Tests of what the client logs."""

import asyncio
import logging
import re
import subprocess
import sys

import pytest

from aiomb import AIOModbusClient, AIOModbusDummy, AIOModbusMemoryServer
from aiomb.exception import IllegalDataAddressException

HOST = "127.0.0.1"


@pytest.fixture
def lines(caplog):
    """Returns the logged lines, without the port and with 0 for each duration."""
    caplog.set_level(logging.DEBUG, logger="aiomb.client")

    def lines() -> list[str]:
        messages = [r.getMessage() for r in caplog.records if r.name == "aiomb.client"]
        assert all(m.startswith(f"{HOST}:") for m in messages)
        messages = [m.partition(" ")[2] for m in messages]
        return [re.sub(r"[\d.]+ ms", "0 ms", m) for m in messages]

    return lines


async def test_requests(lines):
    async with AIOModbusMemoryServer(port=0, holding=range(10)) as server:
        server.holding[1], server.holding[2] = 1, 2
        async with AIOModbusClient(HOST, server.port) as client:
            assert await client.read_u16s(1, 2) == (1, 2)
            await client.write_single_register(3, 0x1234, uid=7)
            with pytest.raises(IllegalDataAddressException):
                await client.read_u16(10)
    assert lines() == [
        "connected",
        "unit 1 #1 > 03 00 01 00 02",
        "unit 1 #1 < 03 04 00 01 00 02 (0 ms)",
        "unit 7 #2 > 06 00 03 12 34",
        "unit 7 #2 < 06 00 03 12 34 (0 ms)",
        "unit 1 #3 > 03 00 0a 00 01",
        "unit 1 #3 < 83 02 (0 ms)",
        "disconnected: closed by the client",
    ]


async def test_nothing_is_logged_by_default(lines, caplog):
    caplog.set_level(logging.INFO, logger="aiomb.client")
    async with AIOModbusDummy(port=0) as server:
        async with AIOModbusClient(HOST, server.port) as client:
            await client.read_u16(0)
    assert lines() == []


class SlowServer(AIOModbusDummy):
    """Waits before it responds to a request for address 1."""

    async def handle(self, request, uid):
        if request.address == 1:
            await asyncio.sleep(0.2)
        return await super().handle(request, uid)


async def test_late_response(lines):
    async with (
        SlowServer(port=0) as server,
        AIOModbusClient(HOST, server.port) as client,
    ):
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.05):
                await client.read_u16(1)
        await client.read_u16(0)
    assert lines()[1:-1] == [
        "unit 1 #1 > 03 00 01 00 01",
        "unit 1 #1 no response after 0 ms: timeout or cancelled",
        "unit 1 #2 > 03 00 00 00 01",
        "unit 1 #1 < 03 02 00 00 (ignored, no request is waiting for this)",
        "unit 1 #2 < 03 02 00 00 (0 ms)",
    ]


async def test_timeout_replaces_the_connection(lines):
    async with (
        SlowServer(port=0) as server,
        AIOModbusClient(HOST, server.port, timeout=0.1) as client,
    ):
        with pytest.raises(TimeoutError):
            await client.read_u16(1)
        await client.read_u16(0)
    assert lines()[2:5] == [
        "unit 1 #1 no response after 0 ms: timeout or cancelled",
        "disconnected: replaced after a timeout",
        "connected",
    ]


async def test_reasons_of_disconnecting(lines):
    async def close(reader, writer):
        await reader.readexactly(12)
        writer.close()

    server = await asyncio.start_server(close, HOST, 0)
    async with server, AIOModbusClient(HOST, server.sockets[0].getsockname()[1]) as c:
        with pytest.raises(asyncio.IncompleteReadError):
            await c.read_u16(0)
    assert sorted(lines()[2:]) == [
        "disconnected: closed by the server",
        "unit 1 #1 no response after 0 ms: closed by the server",
    ]

    async with (
        AIOModbusDummy(port=0) as dummy,
        AIOModbusClient(HOST, dummy.port, idle_timeout=0.05) as client,
        asyncio.timeout(5),
    ):
        while client.is_connected():
            await asyncio.sleep(0.01)
    assert lines()[4:] == ["connected", "disconnected: no requests for 0.05 s"]


@pytest.mark.parametrize("command", [["read", "7"], ["write", "7", "1"]])
async def test_verbose_command(command):
    async with asyncio.timeout(20), AIOModbusDummy(port=0) as server:
        name, *args = command
        argv = [sys.executable, "-m", "aiomb", name, f"{HOST}:{server.port}", *args]
        for verbose in (False, True):
            process = await asyncio.create_subprocess_exec(
                *argv,
                *["-v"] * verbose,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            out, err = await process.communicate()
            assert process.returncode == 0
            assert out.split() == ([b"7:", b"0"] if name == "read" else [])
            code = b"03" if name == "read" else b"10"
            assert (b"unit 1 #1 > " + code + b" 00 07 00 01" in err) == verbose
            assert bool(err) == verbose
