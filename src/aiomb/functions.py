"""
The requests and responses of each function code.

A PDU (protocol data unit) is a function code followed by its data. It does not
include the header that Modbus TCP puts in front, see `aiomb.mbap`.
"""

from __future__ import annotations

import struct
from collections.abc import Sized
from typing import Self

from aiomb.exception import (
    IllegalDataAddressException,
    IllegalDataValueException,
    IllegalFunctionException,
    ModbusException,
    ServerResponseError,
)
from aiomb.util import PrettyRepr, pack_bits, subclasses, unpack_bits


def _check_addresses(function_code: int, address: int, quantity: int = 1) -> None:
    """Raise an error that shows the first address that does not exist."""
    last = address + quantity - 1
    if address < 0 or last > 0xFFFF:
        invalid = address if not (0 <= address <= 0xFFFF) else 0x10000
        raise IllegalDataAddressException(
            function_code, f"Address {invalid} is out of range, should be 0 to 65535"
        )


def _check_quantity(function_code: int, quantity: int, maximum: int) -> None:
    if not (1 <= quantity <= maximum):
        raise IllegalDataValueException(
            function_code, f"Invalid quantity {quantity}, should be 1 to {maximum}"
        )


def _split_byte_count(data: bytes) -> bytes:
    """Remove the byte count from the start of a response, and check it."""
    if not data:
        raise ServerResponseError(
            "Server sent invalid response data, no bytes received"
        )
    byte_count = data[0]
    if len(data) != 1 + byte_count:
        raise ServerResponseError(
            f"Server sent a byte count mismatch: len(data) != 1 + byte_count"
            f" ({len(data)} != 1 + {byte_count})"
        )
    return data[1:]


def _unpack_confirmation(data: bytes) -> tuple[int, int]:
    """The address and the value or quantity, from the response to a write."""
    if len(data) != 4:
        raise ServerResponseError(
            f"Server sent invalid response, length should be 4, but is: {len(data)}"
        )
    return struct.unpack(">HH", data)


class ModbusResponse(PrettyRepr):
    """Base class of all responses."""

    FUNCTION_CODE: int = 0

    def fc(self) -> int:
        """The function code."""
        return self.FUNCTION_CODE

    @classmethod
    def decode_response(cls, data: bytes) -> Self:
        """Decode a response PDU without its function code."""
        raise NotImplementedError

    def to_bytes(self) -> bytes:
        """Encode as a PDU."""
        raise NotImplementedError

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return self.__dict__ == other.__dict__


class ReadBitsResponse(ModbusResponse):
    """Base class of responses with coils or discrete inputs, as a list in `values`."""

    def __init__(self, values: list[bool]) -> None:
        self.values = values

    @classmethod
    def decode_response(cls, data: bytes, quantity: int = 1) -> Self:
        """
        Decode a response PDU without its function code. The `quantity` is needed as
        bits are sent in whole bytes, so there can be unused bits at the end.
        """
        return cls(values=unpack_bits(_split_byte_count(data), quantity))

    def to_bytes(self) -> bytes:
        bits = pack_bits(self.values)
        return struct.pack(">BB", self.FUNCTION_CODE, len(bits)) + bits


class ReadCoilsResponse(ReadBitsResponse):
    """The response to `ReadCoils`."""

    FUNCTION_CODE = 1


class ReadDiscreteInputsResponse(ReadBitsResponse):
    """The response to `ReadDiscreteInputs`."""

    FUNCTION_CODE = 2


class ReadRegistersResponse(ModbusResponse):
    """Base class of responses with registers, as the raw bytes in `values`."""

    def __init__(self, values: bytes) -> None:
        self.values = values

    @classmethod
    def decode_response(cls, data: bytes) -> Self:
        return cls(values=_split_byte_count(data))

    def to_bytes(self) -> bytes:
        return struct.pack(">BB", self.FUNCTION_CODE, len(self.values)) + self.values


class ReadHoldingRegistersResponse(ReadRegistersResponse):
    """The response to `ReadHoldingRegisters`."""

    FUNCTION_CODE = 3


class ReadInputRegistersResponse(ReadRegistersResponse):
    """The response to `ReadInputRegisters`."""

    FUNCTION_CODE = 4


class WriteSingleResponse(ModbusResponse):
    """Base class of responses that confirm a write of one value."""

    def __init__(self, address: int, value: int) -> None:
        self.address = address
        self.value = value

    @classmethod
    def decode_response(cls, data: bytes) -> Self:
        return cls(*_unpack_confirmation(data))

    def to_bytes(self) -> bytes:
        return struct.pack(">BHH", self.FUNCTION_CODE, self.address, self.value)


class WriteMultipleResponse(ModbusResponse):
    """Base class of responses that confirm a write of several values."""

    def __init__(self, address: int, quantity: int) -> None:
        self.address = address
        self.quantity = quantity

    @classmethod
    def decode_response(cls, data: bytes) -> Self:
        return cls(*_unpack_confirmation(data))

    def to_bytes(self) -> bytes:
        return struct.pack(">BHH", self.FUNCTION_CODE, self.address, self.quantity)


class WriteSingleCoilResponse(WriteSingleResponse):
    """The response to `WriteSingleCoil`."""

    FUNCTION_CODE = 5


class WriteSingleRegisterResponse(WriteSingleResponse):
    """The response to `WriteSingleRegister`."""

    FUNCTION_CODE = 6


class WriteMultipleCoilsResponse(WriteMultipleResponse):
    """The response to `WriteMultipleCoils`."""

    FUNCTION_CODE = 15


class WriteMultipleRegistersResponse(WriteMultipleResponse):
    """The response to `WriteMultipleRegisters`."""

    FUNCTION_CODE = 16


class MaskWriteRegisterResponse(ModbusResponse):
    """The response to `MaskWriteRegister`."""

    FUNCTION_CODE = 22

    def __init__(self, address: int, and_mask: int, or_mask: int) -> None:
        self.address = address
        self.and_mask = and_mask
        self.or_mask = or_mask

    @classmethod
    def decode_response(cls, data: bytes) -> Self:
        if len(data) != 6:
            raise ServerResponseError(
                f"Server sent invalid response, length should be 6, but is: {len(data)}"
            )
        return cls(*struct.unpack(">HHH", data))

    def to_bytes(self) -> bytes:
        return struct.pack(
            ">BHHH", self.FUNCTION_CODE, self.address, self.and_mask, self.or_mask
        )


class ModbusRequest[R: ModbusResponse](PrettyRepr):
    """Base class of all requests, `R` is the type of the response."""

    FUNCTION_CODE: int = 0
    RESPONSE: type[R]

    address: int

    def range(self) -> range:
        """The addresses to read or write, a single one unless overridden."""
        return range(self.address, self.address + 1)

    def decode_response(self, data: bytes) -> R:
        """
        Decode the response PDU to this request, and check that it matches.

        Raises:
            ModbusException: The response is an error.
            ServerResponseError: The response is invalid or does not match the request.
        """
        if len(data) == 0:
            raise ServerResponseError(
                "Server sent invalid response data, no bytes received"
            )
        fc = data[0]
        if fc & ~0x80 != self.FUNCTION_CODE:
            raise ServerResponseError(
                f"Function code mismatch: {fc} (received)"
                f" != {self.FUNCTION_CODE} (expected)"
            )
        if fc & 0x80:
            raise ModbusException.from_bytes(data)
        return self._decode_response(data[1:])

    def _decode_response(self, data: bytes) -> R:
        """Decode a response PDU without its function code."""
        return self.RESPONSE.decode_response(data)

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        """Decode a request PDU without its function code."""
        raise NotImplementedError

    def to_bytes(self) -> bytes:
        """Encode as a PDU."""
        raise NotImplementedError

    @staticmethod
    def parse_request(data: bytes) -> ModbusRequest:
        """
        Decode a request PDU to the class that belongs to its function code. Raises a
        `ModbusException` to return to the client if the request is invalid.
        """
        if len(data) == 0:
            raise IllegalFunctionException(
                0, "Client sent invalid request data, no bytes received"
            )
        fc = data[0]
        cls = FC_TO_CLS.get(fc)
        if not cls:
            raise IllegalFunctionException(fc, f"Unsupported function code: {fc}")
        return cls.decode_request(data[1:])


class ReadRequest[R: ReadBitsResponse | ReadRegistersResponse](ModbusRequest[R]):
    """Base class of requests that read a number of addresses."""

    MAX_QUANTITY: int
    LENGTH: int  # Of the values for each address: one boolean, or 2 bytes

    def __init__(self, address: int, quantity: int) -> None:
        _check_quantity(self.FUNCTION_CODE, quantity, self.MAX_QUANTITY)
        _check_addresses(self.FUNCTION_CODE, address, quantity)

        self.address = address
        self.quantity = quantity

    def range(self) -> range:
        """The addresses to read."""
        return range(self.address, self.address + self.quantity)

    def _check_length(self, values: Sized, error: type[Exception]) -> None:
        expected = self.quantity * self.LENGTH
        if len(values) != expected:
            raise error(
                f"Values length does not match request quantity "
                f"{len(values)} (received) != {expected} (expected)"
            )

    def decode_response(self, data: bytes) -> R:
        out = super().decode_response(data)
        self._check_length(out.values, ServerResponseError)
        return out

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) != 4:
            raise IllegalDataValueException(
                cls.FUNCTION_CODE,
                "Client sent invalid request data, length should be 4",
            )
        address, quantity = struct.unpack(">HH", data)
        return cls(address, quantity)

    def to_bytes(self) -> bytes:
        return struct.pack(">BHH", self.FUNCTION_CODE, self.address, self.quantity)


class ReadBits[R: ReadBitsResponse](ReadRequest[R]):
    """Base class of requests that read coils or discrete inputs."""

    MAX_QUANTITY = 2000
    LENGTH = 1

    def _decode_response(self, data: bytes) -> R:
        return self.RESPONSE.decode_response(data, self.quantity)

    def make_response(self, values: list[bool]) -> R:
        """Create the response, with one value for each requested address."""
        self._check_length(values, ValueError)
        return self.RESPONSE(values=values)


class ReadRegisters[R: ReadRegistersResponse](ReadRequest[R]):
    """Base class of requests that read registers."""

    MAX_QUANTITY = 125
    LENGTH = 2

    def make_response(self, values: bytes) -> R:
        """
        Create the response, with 2 bytes for each requested register. These are sent as
        is, and are normally big-endian.
        """
        self._check_length(values, ValueError)
        return self.RESPONSE(values=values)


class ReadCoils(ReadBits[ReadCoilsResponse]):
    """Reads 1 to 2000 coils (function code 1)."""

    FUNCTION_CODE = 1
    RESPONSE = ReadCoilsResponse


class ReadDiscreteInputs(ReadBits[ReadDiscreteInputsResponse]):
    """Reads 1 to 2000 discrete inputs (function code 2)."""

    FUNCTION_CODE = 2
    RESPONSE = ReadDiscreteInputsResponse


class ReadHoldingRegisters(ReadRegisters[ReadHoldingRegistersResponse]):
    """Reads 1 to 125 holding registers (function code 3)."""

    FUNCTION_CODE = 3
    RESPONSE = ReadHoldingRegistersResponse


class ReadInputRegisters(ReadRegisters[ReadInputRegistersResponse]):
    """Reads 1 to 125 input registers (function code 4)."""

    FUNCTION_CODE = 4
    RESPONSE = ReadInputRegistersResponse


class WriteRequest[R: ModbusResponse](ModbusRequest[R]):
    """Base class of requests that write values."""

    def expected_response(self) -> R:
        """Create the response that confirms this request."""
        raise NotImplementedError

    def decode_response(self, data: bytes) -> R:
        out = super().decode_response(data)
        expected = self.expected_response()
        if out != expected:
            msg = f"Response does not match expected reply ({out!r} != {expected!r})"
            raise ServerResponseError(msg)
        return out


class WriteSingleCoil(WriteRequest[WriteSingleCoilResponse]):
    """Writes one coil (function code 5)."""

    FUNCTION_CODE = 5
    RESPONSE = WriteSingleCoilResponse
    SET_COIL_VALUE = 0xFF00

    def __init__(self, address: int, value: bool) -> None:
        _check_addresses(self.FUNCTION_CODE, address)
        self.address = address
        self.value = value

    def expected_response(self) -> WriteSingleCoilResponse:
        return WriteSingleCoilResponse(
            self.address, self.SET_COIL_VALUE if self.value else 0x0000
        )

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) != 4:
            raise IllegalDataValueException(cls.FUNCTION_CODE, "Not exactly 4 bytes")
        address, value = struct.unpack(">HH", data)
        if value not in (0x0000, cls.SET_COIL_VALUE):
            raise IllegalDataValueException(cls.FUNCTION_CODE, "Invalid coil value")
        return cls(address, value == cls.SET_COIL_VALUE)

    def to_bytes(self) -> bytes:
        value = self.SET_COIL_VALUE if self.value else 0x0000
        return struct.pack(">BHH", self.FUNCTION_CODE, self.address, value)


class WriteSingleRegister(WriteRequest[WriteSingleRegisterResponse]):
    """Writes one holding register, `value` is 2 bytes (function code 6)."""

    FUNCTION_CODE = 6
    RESPONSE = WriteSingleRegisterResponse

    def __init__(self, address: int, value: bytes) -> None:
        _check_addresses(self.FUNCTION_CODE, address)
        if len(value) != 2:
            raise IllegalDataValueException(self.FUNCTION_CODE, "len(value) != 2")
        self.address = address
        self.value = value

    def to_int(self) -> int:
        """The value as an unsigned big-endian integer."""
        return self.value[0] << 8 | self.value[1]

    def expected_response(self) -> WriteSingleRegisterResponse:
        return WriteSingleRegisterResponse(self.address, self.to_int())

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) != 4:
            raise IllegalDataValueException(cls.FUNCTION_CODE, "Not exactly 4 bytes")
        address, value = struct.unpack(">H2s", data)
        return cls(address, value)

    def to_bytes(self) -> bytes:
        return struct.pack(">BH2s", self.FUNCTION_CODE, self.address, self.value)


class WriteMultipleCoils(WriteRequest[WriteMultipleCoilsResponse]):
    """Writes 1 to 1968 coils (function code 15)."""

    FUNCTION_CODE = 15
    RESPONSE = WriteMultipleCoilsResponse
    MAX_QUANTITY = 1968

    def __init__(self, address: int, values: list[bool]) -> None:
        quantity = len(values)
        _check_quantity(self.FUNCTION_CODE, quantity, self.MAX_QUANTITY)
        _check_addresses(self.FUNCTION_CODE, address, quantity)

        self.address = address
        self.values = values

    def range(self) -> range:
        """The addresses to write."""
        return range(self.address, self.address + len(self.values))

    def to_dict(self) -> dict[int, bool]:
        """The values by address."""
        return dict(enumerate(self.values, start=self.address))

    def expected_response(self) -> WriteMultipleCoilsResponse:
        return WriteMultipleCoilsResponse(self.address, len(self.values))

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) < 5:
            raise IllegalDataValueException(cls.FUNCTION_CODE, "Not at least 5 bytes")
        address, quantity, byte_count = struct.unpack(">HHB", data[:5])
        if byte_count != (quantity + 7) // 8:
            raise IllegalDataValueException(
                cls.FUNCTION_CODE,
                "Invalid byte count: byte_count != (quantity + 7) // 8",
            )
        values = data[5:]
        if len(values) != byte_count:
            raise IllegalDataValueException(
                cls.FUNCTION_CODE,
                "Invalid byte count: len(values) != byte_count",
            )
        values = unpack_bits(values, quantity)
        return cls(address, values)

    def to_bytes(self) -> bytes:
        quantity = len(self.values)
        values = pack_bits(self.values)
        start = struct.pack(
            ">BHHB",
            self.FUNCTION_CODE,
            self.address,
            quantity,
            len(values),
        )
        return start + values


class WriteMultipleRegisters(WriteRequest[WriteMultipleRegistersResponse]):
    """
    Writes 1 to 123 holding registers, `values` is 2 bytes for each (function code 16).
    """

    FUNCTION_CODE = 16
    RESPONSE = WriteMultipleRegistersResponse
    MAX_QUANTITY = 123

    def __init__(self, address: int, values: bytes) -> None:
        quantity, remainder = divmod(len(values), 2)
        _check_quantity(self.FUNCTION_CODE, quantity, self.MAX_QUANTITY)
        _check_addresses(self.FUNCTION_CODE, address, quantity)
        if remainder != 0:
            raise IllegalDataValueException(self.FUNCTION_CODE, "len(values) % 2 != 0")

        self.address = address
        self.values = values

    def range(self) -> range:
        """The addresses to write."""
        return range(self.address, self.address + len(self.values) // 2)

    def to_dict(self) -> dict[int, int]:
        """The values by address, as unsigned big-endian integers."""
        values = struct.unpack(">" + "H" * (len(self.values) // 2), self.values)
        return dict(enumerate(values, start=self.address))

    def expected_response(self) -> WriteMultipleRegistersResponse:
        return WriteMultipleRegistersResponse(self.address, len(self.values) // 2)

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) < 5:
            raise IllegalDataValueException(cls.FUNCTION_CODE, "Not at least 5 bytes")
        address, quantity, byte_count = struct.unpack(">HHB", data[:5])
        if byte_count != quantity * 2:
            raise IllegalDataValueException(
                cls.FUNCTION_CODE, "Invalid byte count: byte_count != quantity * 2"
            )
        values = data[5:]
        if len(values) != byte_count:
            raise IllegalDataValueException(
                cls.FUNCTION_CODE, "Invalid byte count: len(values) != byte_count"
            )
        return cls(address, values)

    def to_bytes(self) -> bytes:
        byte_count = len(self.values)
        quantity = byte_count // 2
        start = struct.pack(
            ">BHHB",
            self.FUNCTION_CODE,
            self.address,
            quantity,
            byte_count,
        )
        return start + self.values


class MaskWriteRegister(WriteRequest[MaskWriteRegisterResponse]):
    """
    Changes some of the bits of one holding register (function code 22). Bits that are 1
    in `and_mask` stay the same, the others get the value that they have in `or_mask`.
    """

    FUNCTION_CODE = 22
    RESPONSE = MaskWriteRegisterResponse

    def __init__(self, address: int, and_mask: int, or_mask: int) -> None:
        _check_addresses(self.FUNCTION_CODE, address)
        for mask in (and_mask, or_mask):
            if not (0 <= mask <= 0xFFFF):
                raise IllegalDataValueException(
                    self.FUNCTION_CODE, f"Mask {mask} should be between 0 and 65535"
                )
        self.address = address
        self.and_mask = and_mask
        self.or_mask = or_mask

    def apply(self, value: int) -> int:
        """The new value of a register, as an unsigned big-endian integer."""
        return (value & self.and_mask) | (self.or_mask & ~self.and_mask)

    def expected_response(self) -> MaskWriteRegisterResponse:
        return MaskWriteRegisterResponse(self.address, self.and_mask, self.or_mask)

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) != 6:
            raise IllegalDataValueException(cls.FUNCTION_CODE, "Not exactly 6 bytes")
        return cls(*struct.unpack(">HHH", data))

    def to_bytes(self) -> bytes:
        return struct.pack(
            ">BHHH", self.FUNCTION_CODE, self.address, self.and_mask, self.or_mask
        )


FC_TO_CLS = {
    cls.FUNCTION_CODE: cls
    for cls in subclasses(ModbusRequest, based_on="FUNCTION_CODE")
}
