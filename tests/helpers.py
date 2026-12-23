"""Shared by several tests."""

import struct

from aiomb import AIOModbusServer
from aiomb.functions import ReadBits, ReadRegisters, WriteRequest


def generate_response(request):
    """A valid response, reads return the address of each value."""
    match request:
        case ReadBits():
            return request.make_response([bool(i % 2) for i in request.range()])
        case ReadRegisters(quantity=quantity):
            return request.make_response(struct.pack(f">{quantity}H", *request.range()))
        case WriteRequest():
            return request.expected_response()
    raise NotImplementedError


class DictServer(AIOModbusServer):
    """
    Stores coils and holding registers in dictionaries, without addresses that were
    never written.

    Values that are not set read as False or 0. Input registers return their own address
    and discrete inputs are True for odd addresses.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.coils: dict[int, bool] = {}
        self.registers: dict[int, int] = {}

    async def read_coils_request(
        self, address: int, quantity: int, uid: int
    ) -> list[bool]:
        return [self.coils.get(address + i, False) for i in range(quantity)]

    async def read_discrete_inputs_request(
        self, address: int, quantity: int, uid: int
    ) -> list[bool]:
        return [bool((address + i) & 1) for i in range(quantity)]

    async def read_holding_registers_request(
        self, address: int, quantity: int, uid: int
    ) -> bytes:
        values = [self.registers.get(address + i, 0) for i in range(quantity)]
        return struct.pack(f">{quantity}H", *values)

    async def read_input_registers_request(
        self, address: int, quantity: int, uid: int
    ) -> bytes:
        return struct.pack(f">{quantity}H", *range(address, address + quantity))

    async def write_multiple_coils_request(
        self, address: int, values: list[bool], uid: int
    ) -> None:
        self.coils.update(enumerate(values, start=address))

    async def write_multiple_registers_request(
        self, address: int, values: bytes, uid: int
    ) -> None:
        registers = struct.unpack(f">{len(values) // 2}H", values)
        self.registers.update(enumerate(registers, start=address))
