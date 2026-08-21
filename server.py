import asyncio

from aiomb.server import AIOModbusServer

try:
    asyncio.run(AIOModbusServer().serve())
except KeyboardInterrupt:
    pass
