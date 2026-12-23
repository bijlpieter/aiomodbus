"""The errors that a Modbus server can return, and those of invalid responses."""

from __future__ import annotations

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
    """
    Base class of the errors in the Modbus specification.

    The client raises these if the server returns an error, or if a request is invalid.
    Raise them in a server to return an error to the client, the function code is then
    optional. An error code without a class of its own is raised as a plain
    `ModbusException`.
    """

    EXCEPTION_CODE = 0

    def __init__(
        self,
        function_code: int = 0,
        message: str | None = None,
        exception_code: int | None = None,
    ) -> None:
        self.function_code = function_code | 0x80
        self.exception_code = (
            self.EXCEPTION_CODE if exception_code is None else exception_code
        )
        if message is None:
            codes = f"exception code {self.exception_code}"
            if self.fc() != 0:
                codes = f"function code {self.fc()}, {codes}"
            message = f"{type(self).__name__} ({codes})"
        super().__init__(message)

    def fc(self) -> int:
        """The function code of the request that failed, or 0 if it is not known."""
        return self.function_code & ~0x80

    def to_bytes(self) -> bytes:
        """Encode as a response PDU."""
        return struct.pack(">BB", self.function_code, self.exception_code)

    @staticmethod
    def from_bytes(data: bytes) -> ModbusException:
        """Decode a response PDU to the class that belongs to its error code."""
        if len(data) != 2:
            raise ServerResponseError(
                f"Invalid exception response, length should be 2, but is: {len(data)}"
            )
        function_code, exception_code = struct.unpack(">BB", data)
        if not (function_code & 0x80):
            raise ServerResponseError(
                f"Not an exception response (received fc = {function_code})"
            )
        cls = EC_TO_CLS.get(exception_code, ModbusException)
        return cls(function_code, exception_code=exception_code)


class IllegalFunctionException(ModbusException):
    """The server does not support the function code."""

    EXCEPTION_CODE = 1


class IllegalDataAddressException(ModbusException):
    """The request uses an address that does not exist."""

    EXCEPTION_CODE = 2


class IllegalDataValueException(ModbusException):
    """The request contains a value or quantity that is not allowed."""

    EXCEPTION_CODE = 3


class ServerDeviceFailureException(ModbusException):
    """The server failed while handling the request."""

    EXCEPTION_CODE = 4


class AcknowledgeException(ModbusException):
    """The server accepted the request, but needs a long time to handle it."""

    EXCEPTION_CODE = 5


class ServerDeviceBusyException(ModbusException):
    """The server is busy, the client should try again later."""

    EXCEPTION_CODE = 6


class MemoryParityException(ModbusException):
    """The server found a parity error in its memory."""

    EXCEPTION_CODE = 8


class GatewayPathUnavailableException(ModbusException):
    """The gateway has no path to the device, it may be misconfigured or overloaded."""

    EXCEPTION_CODE = 10


class GatewayTargetDeviceFailedToRespondException(ModbusException):
    """The gateway got no response from the device, it may not be present."""

    EXCEPTION_CODE = 11


EC_TO_CLS = {
    cls.EXCEPTION_CODE: cls
    for cls in subclasses(ModbusException, based_on="EXCEPTION_CODE")
}
