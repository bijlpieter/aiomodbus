import struct

import pytest

from aiomb import AIOModbusClient, AIOModbusSimpleServer
from aiomb.exception import (
    IllegalDataAddressException,
    IllegalDataValueException,
    ServerDeviceFailureException,
)


def client_of(server: AIOModbusSimpleServer) -> AIOModbusClient:
    return AIOModbusClient("127.0.0.1", server.port, uid=7, timeout=5)


class Recorder(AIOModbusSimpleServer):
    """Implements everything, and stores how each method is called."""

    def __init__(self, **kwargs):
        super().__init__(port=0, **kwargs)
        self.calls = []

    async def read_coils_request(self, address, quantity, uid):
        self.calls.append(("read_coils", address, quantity, uid))
        return [True] * quantity

    async def read_discrete_inputs_request(self, address, quantity, uid):
        self.calls.append(("read_discrete", address, quantity, uid))
        return [False, True]

    async def read_holding_registers_request(self, address, quantity, uid):
        self.calls.append(("read_holding", address, quantity, uid))
        return struct.pack(">f", 21.5)

    async def read_input_registers_request(self, address, quantity, uid):
        self.calls.append(("read_input", address, quantity, uid))
        return b"\0\5"

    async def write_single_coil_request(self, address, value, uid):
        self.calls.append(("write_coil", address, value, uid))

    async def write_single_register_request(self, address, value, uid):
        self.calls.append(("write_register", address, value, uid))

    async def write_multiple_coils_request(self, address, values, uid):
        self.calls.append(("write_coils", address, values, uid))

    async def write_multiple_registers_request(self, address, values, uid):
        self.calls.append(("write_registers", address, values, uid))


async def test_calls_the_method_of_each_request():
    async with Recorder() as server, client_of(server) as client:
        assert (await client.read_coils(1, 3)).values == [True] * 3
        assert (await client.read_discrete_inputs(2, 2)).values == [False, True]
        assert await client.read_f32(3) == 21.5
        assert await client.read_u16(4, table="input", uid=9) == 5
        await client.write_single_coil(5, True)
        await client.write_single_register(6, 258)
        await client.write_multiple_coils(7, [True, False])
        await client.write_u16s(8, [1, 2])
    assert server.calls == [
        ("read_coils", 1, 3, 7),
        ("read_discrete", 2, 2, 7),
        ("read_holding", 3, 2, 7),
        ("read_input", 4, 1, 9),
        ("write_coil", 5, True, 7),
        ("write_register", 6, b"\1\2", 7),
        ("write_coils", 7, [True, False], 7),
        ("write_registers", 8, b"\0\1\0\2", 7),
    ]


async def test_single_writes_use_the_methods_for_multiple():
    class Server(Recorder):
        write_single_coil_request = AIOModbusSimpleServer.write_single_coil_request
        write_single_register_request = (
            AIOModbusSimpleServer.write_single_register_request
        )

    async with Server() as server, client_of(server) as client:
        await client.write_single_coil(5, True)
        await client.write_single_register(6, 258)
    assert server.calls == [
        ("write_coils", 5, [True], 7),
        ("write_registers", 6, b"\1\2", 7),
    ]


def requests(client: AIOModbusClient):
    return [
        client.read_coils(0, 9),
        client.read_discrete_inputs(0, 2),
        client.read_holding_registers(0, 2),
        client.read_input_registers(0),
        client.write_single_coil(0, True),
        client.write_single_register(0, 1),
        client.write_multiple_coils(0, [True]),
        client.write_multiple_registers(0, b"ab"),
    ]


async def test_unimplemented_error():
    async with AIOModbusSimpleServer(port=0) as server, client_of(server) as client:
        for request, code in zip(
            requests(client), [1, 2, 3, 4, 5, 6, 15, 16], strict=True
        ):
            with pytest.raises(IllegalDataAddressException) as info:
                await request
            assert info.value.fc() == code


async def test_unimplemented_zeros():
    server = AIOModbusSimpleServer(port=0, unimplemented="zeros")
    async with server, client_of(server) as client:
        responses = [await request for request in requests(client)]
    values = [response.values for response in responses[:4]]
    assert values == [[False] * 9, [False] * 2, bytes(4), bytes(2)]


def test_unimplemented_is_checked():
    with pytest.raises(ValueError, match="zeros"):
        AIOModbusSimpleServer(unimplemented="zero")  # pyright: ignore


async def test_errors():
    error = IllegalDataValueException()

    class Server(AIOModbusSimpleServer):
        async def read_coils_request(self, address, quantity, uid):
            raise error

        async def write_multiple_coils_request(self, address, values, uid):
            raise error

        async def read_holding_registers_request(self, address, quantity, uid):
            return b"\0"  # Too short

    async with Server(port=0) as server, client_of(server) as client:
        # The same exception for several function codes, it does not have one itself
        with pytest.raises(IllegalDataValueException, match="function code 1,"):
            await client.read_coils(0)
        with pytest.raises(IllegalDataValueException, match="function code 5,"):
            await client.write_single_coil(0, True)
        with pytest.raises(ServerDeviceFailureException):
            await client.read_u16(0)
    assert str(error) == "IllegalDataValueException (exception code 3)"
