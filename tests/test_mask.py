"""Tests of changing some of the bits of a register, with function code 22."""

import asyncio
import random
from typing import Annotated, Any

import pytest

from aiomb import (
    AIOModbusClient,
    AIOModbusDummy,
    AIOModbusMemoryServer,
    AIOModbusProxy,
    AIOModbusServer,
    AIOModbusSpecificationServer,
    Register,
    Specification,
)
from aiomb.exception import (
    IllegalDataAddressException,
    IllegalDataValueException,
    IllegalFunctionException,
)
from aiomb.functions import (
    MaskWriteRegister,
    MaskWriteRegisterResponse,
    ModbusRequest,
    WriteRequest,
)
from aiomb.memory import RegisterMemory

HOST = "127.0.0.1"


def connect(server: AIOModbusServer, **kwargs: Any) -> AIOModbusClient:
    return AIOModbusClient(HOST, server.port, **kwargs)


def test_example_of_the_modbus_specification():
    request = MaskWriteRegister(4, 0x00F2, 0x0025)
    pdu = bytes.fromhex("16 0004 00F2 0025")
    assert request.to_bytes() == pdu
    assert request.apply(0x12) == 0x17
    assert request.range() == range(4, 5)
    decoded = ModbusRequest.parse_request(pdu)
    assert isinstance(decoded, MaskWriteRegister) and vars(decoded) == vars(request)
    response = request.decode_response(pdu)
    assert response == MaskWriteRegisterResponse(4, 0x00F2, 0x0025)
    assert response.to_bytes() == pdu


def test_invalid_requests():
    with pytest.raises(IllegalDataAddressException):
        MaskWriteRegister(0x10000, 0, 0)
    for masks in ((-1, 0), (0, 0x10000)):
        with pytest.raises(IllegalDataValueException, match="between 0 and 65535"):
            MaskWriteRegister(0, *masks)


async def test_each_combination_of_masks():
    async with AIOModbusDummy(port=0) as server, connect(server) as client:
        server.holding[5] = 0b01010101
        # From the left, two bits each of: keep, keep, turn on, turn off
        await client.mask_write_register(5, and_mask=0b11110000, or_mask=0b00111100)
        assert server.holding[5] == 0b01011100
        await client.mask_write_register(5, and_mask=~0b100, or_mask=0)
        assert server.holding[5] == 0b01011000
        for mask in (-0x8001, 0x10000):
            with pytest.raises(ValueError, match="Masks must be between"):
                await client.mask_write_register(5, mask, 0)


@pytest.mark.parametrize("byteorder", ["<", ">"])
async def test_write_register_bits(byteorder):
    rng = random.Random(1)
    async with (
        AIOModbusDummy(port=0, byteorder=byteorder) as server,
        connect(server, byteorder=byteorder) as client,
    ):
        for _ in range(50):
            value = rng.randrange(0x10000)
            await client.write_u16(7, value)
            expected = await client.read_register_bits(7)
            bits = {bit: rng.random() < 0.5 for bit in rng.sample(range(16), 5)}
            await client.write_register_bits(7, bits)
            for bit, on in bits.items():
                expected[bit] = on
            assert await client.read_register_bits(7) == expected
            assert server.holding[7] == sum(on << i for i, on in enumerate(expected))
            assert server.holding.read_register_bits(7) == expected

            # The memory makes the same change
            server.holding[8] = value
            server.holding.write_register_bits(8, bits)
            assert server.holding.read_bytes(8) == server.holding.read_bytes(7)


@pytest.mark.parametrize("bits", [{}, {16: True}, {-1: True}, {3: True, 20: False}])
async def test_invalid_bits(bits):
    client = AIOModbusClient(HOST, 1)
    with pytest.raises(ValueError, match="at least one bit|should be 0 to 15"):
        await client.write_register_bits(0, bits)
    memory = RegisterMemory()
    with pytest.raises(ValueError, match="at least one bit|should be 0 to 15"):
        memory.write_register_bits(0, bits)
    assert memory[0] == 0


def test_memory_bits():
    memory = RegisterMemory(offset=40001)
    memory.write_register_bits(40001, {0: True, 15: True})
    memory.write_register_bits(40002, {1: True})
    assert memory.read_u16s(40001, 2) == (0x8001, 2)
    bits = memory.read_register_bits(40001, 2)
    assert [i for i, on in enumerate(bits) if on] == [0, 15, 17]
    for address in (40000, 40001 + 0x10000):
        with pytest.raises(IndexError):
            memory.write_register_bits(address, {0: True})
        with pytest.raises(IndexError):
            memory.read_register_bits(address)


async def test_addressing():
    async with (
        AIOModbusDummy(port=0) as server,
        connect(server, addressing="prefix-convention") as client,
    ):
        await client.write_register_bits(40006, {0: True})
        assert server.holding[5] == 1
        with pytest.raises(IllegalDataAddressException, match="start at 40001"):
            await client.write_register_bits(5, {0: True})


async def test_memory_server():
    class Server(AIOModbusMemoryServer):
        async def on_write_registers(self, addresses, new, uid):
            calls.append((addresses, self.holding[addresses[0]], new[addresses[0]]))
            if new[addresses[0]] > 100:
                raise IllegalDataValueException()

    calls = []
    async with Server(port=0, holding=range(10)) as server, connect(server) as client:
        server.holding[3] = 5
        await client.write_register_bits(3, {1: True})
        with pytest.raises(IllegalDataValueException, match="function code 22"):
            await client.write_register_bits(3, {8: True})
        assert server.holding[3] == 7
        with pytest.raises(IllegalDataAddressException):
            await client.write_register_bits(10, {1: True})
    assert calls == [(range(3, 4), 5, 7), (range(3, 4), 7, 263)]


async def test_changes_of_other_clients_are_not_lost():
    class Server(AIOModbusMemoryServer):
        async def on_write_registers(self, addresses, new, uid):
            await asyncio.sleep(0.01)

    async with asyncio.timeout(10), Server(port=0) as server:
        clients = [connect(server) for _ in range(16)]
        await asyncio.gather(
            *(c.write_register_bits(0, {i: True}) for i, c in enumerate(clients))
        )
        assert server.holding[0] == 0xFFFF

        # A normal write in the meantime is not overwritten with the old value either
        first = asyncio.create_task(clients[0].write_u16(0, 0x00F0))
        await asyncio.sleep(0.005)
        await clients[1].write_register_bits(0, {0: True})
        await first
        assert server.holding[0] == 0x00F1
        for client in clients:
            await client.close()


class Pump(Specification):
    state: Annotated[int, Register(address=0, max=7)]
    flow: Annotated[float, Register(address=1, dtype="f32")]


async def test_specification_server():
    class Server(AIOModbusSpecificationServer[Pump]):
        async def on_write(self, changes, uid):
            calls.append(changes)

    calls = []
    async with Server(Pump(state=1, flow=2.5), port=0) as s, connect(s) as client:
        await client.write_register_bits(0, {0: False, 2: True})
        assert s.values.state == 4
        with pytest.raises(IllegalDataValueException):  # More than the maximum
            await client.write_register_bits(0, {3: True})
        with pytest.raises(IllegalDataAddressException):  # Half of a value
            await client.write_register_bits(1, {3: True})
        assert s.values == Pump(state=4, flow=2.5)
    assert calls == [{"state": 4}]


async def test_server_with_its_own_methods():
    class Server(AIOModbusServer):
        value = b"\0\x05"

        async def read_holding_registers_request(self, address, quantity, uid):
            return self.value

        async def write_multiple_registers_request(self, address, values, uid):
            self.value = values

    async with Server(port=0) as server, connect(server) as client:
        await client.write_register_bits(3, {1: True})
        assert server.value == b"\0\x07"
    async with AIOModbusServer(port=0) as server, connect(server) as client:
        with pytest.raises(IllegalDataAddressException):
            await client.write_register_bits(3, {1: True})
    async with (
        AIOModbusServer(port=0, unimplemented="zeros") as server,
        connect(server) as client,
    ):
        await client.write_register_bits(3, {1: True})


async def test_proxy():
    class ReadOnly(AIOModbusProxy):
        async def route(self, request, uid):
            if isinstance(request, WriteRequest):
                raise IllegalFunctionException()
            return await super().route(request, uid)

    async with AIOModbusDummy(port=0) as server:
        async with (
            AIOModbusProxy(connect(server), port=0) as proxy,
            connect(proxy) as client,
        ):
            await client.write_register_bits(3, {1: True})
        assert server.holding[3] == 2
        async with (
            ReadOnly(connect(server), port=0) as proxy,
            connect(proxy) as client,
        ):
            with pytest.raises(IllegalFunctionException):
                await client.write_register_bits(3, {2: True})
        assert server.holding[3] == 2
