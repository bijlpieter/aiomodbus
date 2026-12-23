"""An in-memory server to try the client with."""

import asyncio
import logging

from aiomb import AIOModbusDummy

logging.basicConfig(level=logging.INFO)

try:
    asyncio.run(AIOModbusDummy(port=5020).serve_forever())
except KeyboardInterrupt:
    pass
