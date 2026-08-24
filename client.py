import asyncio

from aiomb.client import AIOModbusClient


async def main():
    async with AIOModbusClient(host="127.0.0.1") as client:
        tasks = [
            client.read_coils(address=75, quantity=10),
            client.read_discrete_inputs(address=78, quantity=10),
            client.read_holding_registers(address=123, quantity=10),
            client.read_input_registers(address=75, quantity=10),
            client.write_single_coil(address=75, value=True),
            client.write_single_register(address=123, value=(42).to_bytes(2, "big")),
            client.write_multiple_coils(address=75, values=[True] * 10),
            client.write_multiple_registers(address=69, values=b"abcdefgh"),
        ]

        async for result in asyncio.as_completed(tasks):
            print(await result)

        # print("[READ COILS (addresses: 75 .. 84)]")
        # response = await client.read_coils(address=75, quantity=10)
        # print(response.values)

        # print("[READ DISCRETE INPUTS (addresses: 78 .. 87)]")
        # response = await client.read_discrete_inputs(address=78, quantity=10)
        # print(response.values)

        # print("[READ HOLDING REGISTERS (addresses: 123 .. 132)]")
        # response = await client.read_holding_registers(address=123, quantity=10)
        # print(response.decode.to_u16s())

        # print("[READ INPUT REGISTERS (addresses: 75 .. 84)]")
        # response = await client.read_input_registers(address=75, quantity=10)
        # print(response.decode.to_u16s())

        # print("[WRITE SINGLE COIL (address=75, value=True)]")
        # response = await client.write_single_coil(address=75, value=True)
        # print(response)

        # print("[WRITE SINGLE REGISTER (address=123, value=42)]")
        # response = await client.write_single_register(
        #     address=123, value=(42).to_bytes(2, "big")
        # )
        # print(response)

        # print("[WRITE MULTIPLE COILS (addresses: 75 .. 84)]")
        # response = await client.write_multiple_coils(address=75, values=[True] * 10)
        # print(response)

        # print("[WRITE MULTIPLE REGISTERS (addresses: 69 .. 73)]")
        # response = await client.write_multiple_registers(address=69, values=b"abcdefgh")
        # print(response)


asyncio.run(main())
