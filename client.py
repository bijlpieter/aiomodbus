import asyncio

from aiomb.client import AIOModbusClient


async def main():
    async with AIOModbusClient(host="127.0.0.1", wordorder="<") as client:
        print("[READ COILS]")
        response = await client.read_coils(address=75, quantity=10)
        print(response.values)

        print("[READ DISCRETE INPUTS]")
        response = await client.read_discrete_inputs(address=78, quantity=10)
        print(response.values)

        print("[READ HOLDING REGISTERS]")
        response = await client.read_holding_registers(address=123, quantity=10)
        print(response.decode.to_u16s())

        print("[READ INPUT REGISTERS]")
        response = await client.read_input_registers(address=75, quantity=10)
        print(response.decode.to_u16s())

        print("[WRITE SINGLE COIL]")
        response = await client.write_single_coil(address=75, value=True)
        print(response)

        print("[WRITE SINGLE REGISTER]")
        response = await client.write_single_register(
            address=123, value=(42).to_bytes(2, "big")
        )
        print(response)

        print("[WRITE MULTIPLE COILS]")
        response = await client.write_multiple_coils(address=75, values=[True] * 10)
        print(response)

        print("[WRITE MULTIPLE REGISTERS]")
        response = await client.write_multiple_registers(address=69, values=b"abcdefgh")
        print(response)


asyncio.run(main())
