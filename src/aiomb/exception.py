import struct

from aiomb.util import PrettyRepr, subclasses


class AIOMBResponseException(PrettyRepr, Exception):
    """
    Raised when the AIOMB client receives an invalid response from the server.
    """


class ServerResponseError(AIOMBResponseException):
    """
    Raised when the server responds with an invalid modbus response that cannot be
    decoded according to the modbus specification.
    """


class ModbusException(AIOMBResponseException):
    EXCEPTION_CODE = 0

    def __init__(self, function_code: int, message: str | None = None) -> None:
        super().__init__(message)
        self.function_code = function_code | 0x80

    def fc(self) -> int:
        return self.function_code & ~0x80

    def to_bytes(self) -> bytes:
        return struct.pack(">BB", self.function_code, self.EXCEPTION_CODE)

    @staticmethod
    def from_bytes(data: bytes) -> ModbusException:
        function_code, exception_code = struct.unpack(">BB", data)
        if not (function_code & 0x80):
            raise ServerResponseError(
                f"Not an exception response (received fc = {function_code})"
            )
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


EC_TO_CLS = {
    cls.EXCEPTION_CODE: cls
    for cls in subclasses(ModbusException, based_on="EXCEPTION_CODE")
}
