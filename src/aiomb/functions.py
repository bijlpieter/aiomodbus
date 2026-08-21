import struct
from typing import Literal, Self

from aiomb.exception import (
    IllegalDataAddressException,
    IllegalDataValueException,
    IllegalFunctionException,
    ModbusException,
    ServerResponseError,
)
from aiomb.util import Decoder, PrettyRepr, pack_bits, subclasses, unpack_bits


class ModbusResponse(PrettyRepr):
    FUNCTION_CODE: int = 0

    def fc(self) -> int:
        return self.FUNCTION_CODE

    @classmethod
    def decode_response(cls, data: bytes) -> Self:
        raise NotImplementedError

    def to_bytes(self) -> bytes:
        raise NotImplementedError


class ReadBitsResponse(ModbusResponse):
    def __init__(self, values: list[bool]) -> None:
        self.values = values

    @classmethod
    def decode_response(cls, data: bytes, quantity: int = 1) -> Self:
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
        values = unpack_bits(data[1:], quantity)
        return cls(values=values)

    def to_bytes(self) -> bytes:
        bits = pack_bits(self.values)
        byte_count = len(bits)
        start = struct.pack(
            ">BB",
            self.FUNCTION_CODE,
            byte_count,
        )

        return start + bits


class ReadCoilsResponse(ReadBitsResponse):
    FUNCTION_CODE = 1


class ReadDiscreteInputsResponse(ReadBitsResponse):
    FUNCTION_CODE = 2


class ReadRegistersResponse(ModbusResponse):
    def __init__(self, values: bytes) -> None:
        self.values = values
        self.byteorder: Literal["<", ">"] = ">"
        self.wordorder: Literal["<", ">"] = ">"

    @property
    def decode(self) -> Decoder:
        return Decoder(self.values, byteorder=self.byteorder, wordorder=self.wordorder)

    @classmethod
    def decode_response(cls, data: bytes) -> Self:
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
        return cls(values=data[1:])

    def to_bytes(self) -> bytes:
        byte_count = len(self.values)
        start = struct.pack(
            ">BB",
            self.FUNCTION_CODE,
            byte_count,
        )
        return start + self.values


class ReadHoldingRegistersResponse(ReadRegistersResponse):
    FUNCTION_CODE = 3


class ReadInputRegistersResponse(ReadRegistersResponse):
    FUNCTION_CODE = 4


class WriteSingleResponse(ModbusResponse):
    def __init__(self, address: int, value: int) -> None:
        self.address = address
        self.value = value

    @classmethod
    def decode_response(cls, data: bytes) -> Self:
        if len(data) != 4:
            raise ServerResponseError(
                f"Server sent invalid response, length should be 4, but is: {len(data)}"
            )
        address, value = struct.unpack(">HH", data)
        return cls(address, value)

    def to_bytes(self) -> bytes:
        return struct.pack(">BHH", self.FUNCTION_CODE, self.address, self.value)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, WriteSingleResponse):
            return NotImplemented
        return self.address == other.address and self.value == other.value


class WriteMultipleResponse(ModbusResponse):
    def __init__(self, address: int, quantity: int) -> None:
        self.address = address
        self.quantity = quantity

    @classmethod
    def decode_response(cls, data: bytes) -> Self:
        if len(data) != 4:
            raise ServerResponseError(
                f"Server sent invalid response, length should be 4, but is: {len(data)}"
            )
        address, quantity = struct.unpack(">HH", data)
        return cls(address, quantity)

    def to_bytes(self) -> bytes:
        return struct.pack(">BHH", self.FUNCTION_CODE, self.address, self.quantity)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, WriteMultipleResponse):
            return NotImplemented
        return self.address == other.address and self.quantity == other.quantity


class WriteSingleCoilResponse(WriteSingleResponse):
    FUNCTION_CODE = 5


class WriteSingleRegisterResponse(WriteSingleResponse):
    FUNCTION_CODE = 6


class WriteMultipleCoilsResponse(WriteMultipleResponse):
    FUNCTION_CODE = 15


class WriteMultipleRegistersResponse(WriteMultipleResponse):
    FUNCTION_CODE = 16


class ModbusRequest[R: ModbusResponse](PrettyRepr):
    FUNCTION_CODE: int = 0
    RESPONSE: type[R]

    def decode_response(self, data: bytes) -> R:
        if len(data) == 0:
            raise ServerResponseError(
                "Server sent invalid response data, no bytes received"
            )
        fc = data[0]
        if fc & ~0x80 != self.FUNCTION_CODE:
            raise ValueError(
                f"Function code mismatch: {fc} (received)"
                f" != {self.FUNCTION_CODE} (expected)"
            )
        if fc & 0x80:
            raise ModbusException.from_bytes(data)
        return self._decode_response(data[1:])

    def _decode_response(self, data: bytes) -> R:
        return self.RESPONSE.decode_response(data)

    def dummy_response(self) -> R:
        raise NotImplementedError

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        raise NotImplementedError

    def to_bytes(self) -> bytes:
        raise NotImplementedError

    @staticmethod
    def parse_request(data: bytes) -> ModbusRequest:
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
    MAX_QUANTITY: int

    def __init__(self, address: int, quantity: int) -> None:
        if not (1 <= quantity <= self.MAX_QUANTITY):
            raise IllegalFunctionException(
                self.FUNCTION_CODE, f"not (1 <= quantity <= {self.MAX_QUANTITY})"
            )
        if not (0 <= address <= 0xFFFF):
            raise IllegalDataAddressException(
                self.FUNCTION_CODE, "not (0 <= address <= 0xFFFF)"
            )
        if address + quantity > 0xFFFF:
            raise IllegalDataAddressException(
                self.FUNCTION_CODE, "address + quantity > 0xFFFF"
            )

        self.address = address
        self.quantity = quantity

    def range(self) -> range:
        return range(self.address, self.address + self.quantity)

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) != 4:
            raise IllegalFunctionException(
                cls.FUNCTION_CODE,
                "Client sent invalid request data, length should be 4",
            )
        address, quantity = struct.unpack(">HH", data)
        return cls(address, quantity)

    def to_bytes(self) -> bytes:
        return struct.pack(">BHH", self.FUNCTION_CODE, self.address, self.quantity)


class ReadBits[R: ReadBitsResponse](ReadRequest[R]):
    MAX_QUANTITY = 2000

    def _decode_response(self, data: bytes) -> R:
        return self.RESPONSE.decode_response(data, self.quantity)

    def decode_response(self, data: bytes) -> R:
        out = super().decode_response(data)
        if len(out.values) != self.quantity:
            raise ServerResponseError(
                f"Values length does not match request quantity "
                f"{len(out.values)} (received) != {self.quantity} (expected)"
            )
        return out

    def dummy_response(self) -> R:
        return self.make_response(values=[bool(i % 2) for i in self.range()])

    def make_response(self, values: list[bool]) -> R:
        if len(values) != self.quantity:
            raise ValueError(
                f"Values length does not match request quantity "
                f"{len(values)} (received) != {self.quantity} (expected)"
            )
        return self.RESPONSE(values=values)


class ReadRegisters[R: ReadRegistersResponse](ReadRequest[R]):
    MAX_QUANTITY = 125

    def decode_response(self, data: bytes) -> R:
        out = super().decode_response(data)
        expected = self.quantity * 2
        if len(out.values) != expected:
            raise ServerResponseError(
                f"Values length does not match request quantity "
                f"{len(out.values)} (received) != {expected} (expected)"
            )
        return out

    def dummy_response(self) -> R:
        return self.make_response(
            values=struct.pack(">" + "H" * self.quantity, *self.range())
        )

    def make_response(self, values: bytes) -> R:
        expected = self.quantity * 2
        if len(values) != expected:
            raise ValueError(
                f"Values length does not match request quantity "
                f"{len(values)} (received) != {expected} (expected)"
            )
        return self.RESPONSE(values=values)


class ReadCoils(ReadBits[ReadCoilsResponse]):
    FUNCTION_CODE = 1
    RESPONSE = ReadCoilsResponse


class ReadDiscreteInputs(ReadBits[ReadDiscreteInputsResponse]):
    FUNCTION_CODE = 2
    RESPONSE = ReadDiscreteInputsResponse


class ReadHoldingRegisters(ReadRegisters[ReadHoldingRegistersResponse]):
    FUNCTION_CODE = 3
    RESPONSE = ReadHoldingRegistersResponse


class ReadInputRegisters(ReadRegisters[ReadInputRegistersResponse]):
    FUNCTION_CODE = 4
    RESPONSE = ReadInputRegistersResponse


class WriteRequest[R: ModbusResponse](ModbusRequest[R]):
    def expected_response(self) -> R:
        raise NotImplementedError

    def dummy_response(self) -> R:
        return self.expected_response()

    def decode_response(self, data: bytes) -> R:
        out = super().decode_response(data)
        expected = self.expected_response()
        if out != expected:
            msg = f"Response does not match expected reply ({out!r} != {expected!r})"
            raise ServerResponseError(msg)
        return out


class WriteSingleCoil(WriteRequest[WriteSingleCoilResponse]):
    FUNCTION_CODE = 5
    RESPONSE = WriteSingleCoilResponse
    SET_COIL_VALUE = 0xFF00

    def __init__(self, address: int, value: bool) -> None:
        if not (0 <= address <= 0xFFFF):
            raise IllegalFunctionException(
                self.FUNCTION_CODE, "not (0 <= address <= 0xFFFF)"
            )
        self.address = address
        self.value = value

    def expected_response(self) -> WriteSingleCoilResponse:
        return WriteSingleCoilResponse(
            self.address, self.SET_COIL_VALUE if self.value else 0x0000
        )

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) != 4:
            raise IllegalFunctionException(cls.FUNCTION_CODE, "Not exactly 4 bytes")
        address, value = struct.unpack(">HH", data)
        if value not in (0x0000, cls.SET_COIL_VALUE):
            raise IllegalDataValueException(cls.FUNCTION_CODE, "Invalid coil value")
        return cls(address, value == cls.SET_COIL_VALUE)

    def to_bytes(self) -> bytes:
        value = self.SET_COIL_VALUE if self.value else 0x0000
        return struct.pack(">BHH", self.FUNCTION_CODE, self.address, value)


class WriteSingleRegister(WriteRequest[WriteSingleRegisterResponse]):
    FUNCTION_CODE = 6
    RESPONSE = WriteSingleRegisterResponse

    def __init__(self, address: int, value: bytes) -> None:
        if not (0 <= address <= 0xFFFF):
            raise IllegalFunctionException(
                self.FUNCTION_CODE, "not (0 <= address <= 0xFFFF)"
            )
        if len(value) != 2:
            raise IllegalDataValueException(self.FUNCTION_CODE, "len(value) != 2")
        self.address = address
        self.value = value

    def to_int(self) -> int:
        return self.value[0] << 8 | self.value[1]

    def expected_response(self) -> WriteSingleRegisterResponse:
        return WriteSingleRegisterResponse(self.address, self.to_int())

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) != 4:
            raise IllegalFunctionException(cls.FUNCTION_CODE)
        address, value = struct.unpack(">H2s", data)
        return cls(address, value)

    def to_bytes(self) -> bytes:
        return struct.pack(">BH2s", self.FUNCTION_CODE, self.address, self.value)


class WriteMultipleCoils(WriteRequest[WriteMultipleCoilsResponse]):
    FUNCTION_CODE = 15
    RESPONSE = WriteMultipleCoilsResponse

    def __init__(self, address: int, values: list[bool]) -> None:
        quantity = len(values)
        if not (1 <= quantity <= 0x07B0):
            raise IllegalFunctionException(
                self.FUNCTION_CODE, "not (1 <= quantity <= 0x07B0)"
            )
        if not (0 <= address <= 0xFFFF):
            raise IllegalDataAddressException(
                self.FUNCTION_CODE, "not (0 <= address <= 0xFFFF)"
            )
        if address + quantity > 0xFFFF:
            raise IllegalDataAddressException(
                self.FUNCTION_CODE, "address + quantity > 0xFFFF"
            )

        self.address = address
        self.values = values

    def range(self) -> range:
        return range(self.address, self.address + len(self.values))

    def to_dict(self) -> dict[int, bool]:
        return dict(enumerate(self.values, start=self.address))

    def expected_response(self) -> WriteMultipleCoilsResponse:
        return WriteMultipleCoilsResponse(self.address, len(self.values))

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) < 5:
            raise IllegalFunctionException(cls.FUNCTION_CODE, "Not at least 5 bytes")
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
    FUNCTION_CODE = 16
    RESPONSE = WriteMultipleRegistersResponse

    def __init__(self, address: int, values: bytes) -> None:
        quantity = len(values) // 2
        if not (1 <= quantity <= 0x007B):
            raise IllegalFunctionException(
                self.FUNCTION_CODE, "not (1 <= quantity <= 0x007B)"
            )
        if not (0 <= address <= 0xFFFF):
            raise IllegalDataAddressException(
                self.FUNCTION_CODE, "not (0 <= address <= 0xFFFF)"
            )
        if address + quantity > 0xFFFF:
            raise IllegalDataAddressException(
                self.FUNCTION_CODE, "address + quantity > 0xFFFF"
            )
        if len(values) % 2 != 0:
            raise IllegalDataValueException(self.FUNCTION_CODE, "len(values) % 2 != 0")

        self.address = address
        self.values = values

    def range(self) -> range:
        return range(self.address, self.address + len(self.values) // 2)

    def to_dict(self) -> dict[int, int]:
        values = struct.unpack(">" + "H" * (len(self.values) // 2), self.values)
        return dict(enumerate(values, start=self.address))

    def expected_response(self) -> WriteMultipleRegistersResponse:
        return WriteMultipleRegistersResponse(self.address, len(self.values) // 2)

    @classmethod
    def decode_request(cls, data: bytes) -> Self:
        if len(data) < 5:
            raise IllegalFunctionException(cls.FUNCTION_CODE, "Not at least 5 bytes")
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


FC_TO_CLS = {
    cls.FUNCTION_CODE: cls
    for cls in subclasses(ModbusRequest, based_on="FUNCTION_CODE")
}
