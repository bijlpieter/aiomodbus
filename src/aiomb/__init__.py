"""A lightweight, asyncio-native Modbus TCP client and server."""

from aiomb.client import AIOModbusClient
from aiomb.exception import ModbusException, ServerResponseError
from aiomb.register import Coil, DiscreteInput, Register
from aiomb.server import (
    AIOModbusDummy,
    AIOModbusServer,
    AIOModbusSpecificationServer,
)
from aiomb.specification import Base, Specification

__all__ = [
    "AIOModbusClient",
    "AIOModbusDummy",
    "AIOModbusServer",
    "AIOModbusSpecificationServer",
    "Base",
    "Coil",
    "DiscreteInput",
    "ModbusException",
    "Register",
    "ServerResponseError",
    "Specification",
]
