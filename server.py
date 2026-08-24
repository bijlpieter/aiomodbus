import asyncio
import logging

from aiomb.server import AIOModbusServer

logging.basicConfig(level=logging.INFO)

try:
    asyncio.run(AIOModbusServer().serve_forever())
except KeyboardInterrupt:
    pass
