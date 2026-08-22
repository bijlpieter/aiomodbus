import asyncio
import logging

from aiomb.server import AIOModbusServer

logging.basicConfig(level=logging.INFO)

try:
    asyncio.run(AIOModbusServer().serve())
except KeyboardInterrupt:
    pass
