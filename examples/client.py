"""Run `examples/server.py` first, then this script."""

import asyncio

from aiomb import AIOModbusClient


async def main():
    async with AIOModbusClient(host="127.0.0.1", port=5020) as client:
        tasks = [
            client.read_coils(address=75, quantity=10),
            client.read_discrete_inputs(address=78, quantity=10),
            client.read_holding_registers(address=123, quantity=10),
            client.read_input_registers(address=75, quantity=10),
            client.write_single_coil(address=75, value=True),
            client.write_single_register(address=123, value=42),
            client.write_multiple_coils(address=75, values=[True] * 10),
            client.write_multiple_registers(address=69, values=b"abcdefgh"),
        ]

        async for result in asyncio.as_completed(tasks):
            print(await result)


asyncio.run(main())
