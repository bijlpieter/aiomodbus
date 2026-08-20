import asyncio

from aiomb.server import AIOModbusServer

asyncio.run(AIOModbusServer().serve())
