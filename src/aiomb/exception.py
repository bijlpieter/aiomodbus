import struct

from aiomb.util import PrettyRepr, subclasses_exc


class ModbusException(PrettyRepr, Exception):
    EXCEPTION_CODE = 0

    def __init__(self, function_code: int, message: str | None = None) -> None:
        super().__init__(message)
        self.function_code = function_code | 0x80

    def fc(self) -> int:
        return self.function_code & ~0x80

    def to_response_bytes(self) -> bytes:
        return struct.pack(">BB", self.function_code, self.EXCEPTION_CODE)

    @staticmethod
    def from_bytes(data: bytes) -> ModbusException:
        function_code, exception_code = struct.unpack(">BB", data)
        if not (function_code & 0x80):
            raise ValueError("Not an exception response")
        return EC_TO_CLS.get(exception_code, ModbusException)(function_code)


class IllegalFunctionException(ModbusException):
    EXCEPTION_CODE = 1


class IllegalDataAddressException(ModbusException):
    EXCEPTION_CODE = 2


class IllegalDataValueException(ModbusException):
    EXCEPTION_CODE = 3


class ServerDeviceFailureException(ModbusException):
    EXCEPTION_CODE = 4


class AcknowledgeException(ModbusException):
    EXCEPTION_CODE = 5


class ServerDeviceBusyException(ModbusException):
    EXCEPTION_CODE = 6


class MemoryParityException(ModbusException):
    EXCEPTION_CODE = 8


class GatewayPathUnavailableException(ModbusException):
    EXCEPTION_CODE = 10


class GatewayTargetDeviceFailedToRespondException(ModbusException):
    EXCEPTION_CODE = 11


EC_TO_CLS = {cls.EXCEPTION_CODE: cls for cls in subclasses_exc(ModbusException)}
