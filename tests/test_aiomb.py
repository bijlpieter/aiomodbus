import asyncio

import pytest

from aiomb.client import AIOModbusClient
from aiomb.exception import (
    EC_TO_CLS,
    AcknowledgeException,
    GatewayPathUnavailableException,
    GatewayTargetDeviceFailedToRespondException,
    IllegalDataAddressException,
    IllegalDataValueException,
    IllegalFunctionException,
    MemoryParityException,
    ModbusException,
    ServerDeviceBusyException,
    ServerDeviceFailureException,
    ServerResponseError,
)
from aiomb.functions import (
    FC_TO_CLS,
    ModbusRequest,
    ModbusResponse,
    ReadBitsResponse,
    ReadCoils,
    ReadCoilsResponse,
    ReadDiscreteInputs,
    ReadDiscreteInputsResponse,
    ReadHoldingRegisters,
    ReadHoldingRegistersResponse,
    ReadInputRegisters,
    ReadInputRegistersResponse,
    ReadRegistersResponse,
    WriteMultipleCoils,
    WriteMultipleCoilsResponse,
    WriteMultipleRegisters,
    WriteMultipleRegistersResponse,
    WriteSingleCoil,
    WriteSingleCoilResponse,
    WriteSingleRegister,
    WriteSingleRegisterResponse,
    pack_bits,
    subclasses,
    unpack_bits,
)
from aiomb.mbap import MBAPHeader
from aiomb.server import AIOModbusRequestParser, AIOModbusServer
from aiomb.util import Decoder, PrettyRepr


class FakeReader:
    def __init__(self, data: bytes):
        self.data = data
        self.offset = 0

    async def readexactly(self, n: int) -> bytes:
        remaining = self.data[self.offset :]
        if len(remaining) < n:
            raise asyncio.IncompleteReadError(remaining, n)
        chunk = remaining[:n]
        self.offset += n
        return chunk


class FakeWriter:
    def __init__(self, peername: tuple[str, int] | None = None):
        self.buffer = bytearray()
        self.closed = False
        self.peername = peername or ("127.0.0.1", 502)

    def write(self, data: bytes) -> None:
        self.buffer.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None

    def is_closing(self) -> bool:
        return self.closed

    def get_extra_info(self, key: str, default=None):
        if key == "peername":
            return self.peername
        return default


class DummyServer(AIOModbusServer):
    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        if request.FUNCTION_CODE == ReadCoils.FUNCTION_CODE:
            return ReadCoilsResponse([True, False, True])
        if request.FUNCTION_CODE == ReadHoldingRegisters.FUNCTION_CODE:
            return ReadHoldingRegistersResponse(b"\x00\x01\x00\x02")
        return WriteSingleCoilResponse(0, 0xFF00)


def test_subclasses_collects_modbus_exception_classes():
    classes = list(subclasses(ModbusException, based_on="EXCEPTION_CODE"))
    assert IllegalFunctionException in classes
    assert IllegalDataAddressException in classes
    assert IllegalDataValueException in classes
    assert ServerDeviceFailureException in classes
    assert AcknowledgeException in classes
    assert ServerDeviceBusyException in classes
    assert MemoryParityException in classes
    assert GatewayPathUnavailableException in classes
    assert GatewayTargetDeviceFailedToRespondException in classes
    assert EC_TO_CLS[1] is IllegalFunctionException
    assert EC_TO_CLS[2] is IllegalDataAddressException
    assert EC_TO_CLS[3] is IllegalDataValueException
    assert EC_TO_CLS[4] is ServerDeviceFailureException
    assert EC_TO_CLS[5] is AcknowledgeException
    assert EC_TO_CLS[6] is ServerDeviceBusyException
    assert EC_TO_CLS[8] is MemoryParityException
    assert EC_TO_CLS[10] is GatewayPathUnavailableException
    assert EC_TO_CLS[11] is GatewayTargetDeviceFailedToRespondException


def test_pack_and_unpack_bits_round_trip():
    values = [True, False, True, True, False, False, True, False, True]
    packed = pack_bits(values)
    assert packed == b"\x4d\x01"
    assert unpack_bits(packed, len(values)) == values
    assert unpack_bits(b"\x01\x02", 10) == [
        True,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        True,
    ]


def test_decoder_word_swap_numeric_and_string_conversions():
    decoder = Decoder(b"abcd")
    assert decoder.rle_decode("2H4B") == "HHBBBB"
    assert decoder.swap_words("I") == b"cdab"
    assert decoder.to_bytes() == b"abcd"
    assert decoder.to_str() == "abcd"
    assert decoder.to_bits(8) == [
        True,
        False,
        False,
        False,
        False,
        True,
        True,
        False,
    ]

    assert Decoder(b"\x01\x02").to_u16() == 0x0102
    assert Decoder(b"\x00\x02").to_i16() == 2
    assert Decoder(b"\x00\x00\x00\x05").to_i32() == 5
    assert Decoder(b"\x00\x00\x00\x00\x00\x00\x00\x05").to_i64() == 5
    assert Decoder(b"\x3f\x80\x00\x00").to_f32() == pytest.approx(1.0)
    assert Decoder(b"\x00\x00\x00\x00\x00\x00\x00\x00").to_f64() == 0.0
    assert Decoder(b"\x00\x00\x00\x00\x00\x00\x00\x00").to_c64() == 0j
    assert Decoder(b"\x00\x01\x02\x03").to_u8s() == (0, 1, 2, 3)
    assert Decoder(b"\x00\x01\x02\x03").to_i16s() == (1, 515)
    assert Decoder(b"\x00\x00\x00\x05").to_u32s() == (5,)
    assert Decoder(b"\x00\x00\x00\x00\x00\x00\x00\x05").to_u64s() == (5,)
    assert Decoder(b"\x40\x00\x00\x00").to_f32s() == pytest.approx((2.0,))
    assert Decoder(b"@@\x00\x00@\x80\x00\x00").to_f32s() == pytest.approx((3.0, 4.0))


def test_pretty_repr_uses_instance_attributes():
    class Pretty(PrettyRepr):
        def __init__(self, foo: int, bar: str):
            self.foo = foo
            self.bar = bar

    item = Pretty(foo=5, bar="x")
    assert repr(item) == "Pretty(foo=5, bar='x')"


def test_modbus_exception_to_bytes_and_from_bytes():
    exc = IllegalFunctionException(3, "bad")
    assert exc.fc() == 3
    assert exc.to_bytes() == b"\x83\x01"
    assert ModbusException.from_bytes(b"\x83\x01").fc() == 3

    with pytest.raises(ValueError, match="Not an exception response"):
        ModbusException.from_bytes(b"\x01\x00")


def test_mbap_header_round_trip_and_validation():
    header = MBAPHeader(7, 0, 9, 3)
    encoded = header.to_bytes()
    assert encoded == b"\x00\x07\x00\x00\x00\x09\x03"
    assert MBAPHeader.from_bytes(encoded).transaction_id == 7
    assert MBAPHeader.from_bytes(encoded).protocol_id == 0
    assert MBAPHeader.from_bytes(encoded).length == 9
    assert MBAPHeader.from_bytes(encoded).unit_id == 3

    with pytest.raises(ValueError, match="Invalid protocol ID"):
        MBAPHeader.from_bytes(b"\x00\x01\x00\x01\x00\x05\x01")


def test_write_single_and_multiple_response_round_trip_and_equality():
    single = WriteSingleCoilResponse(10, 0xFF00)
    assert single.to_bytes() == b"\x05\x00\x0a\xff\x00"
    assert WriteSingleCoilResponse.decode_response(single.to_bytes()[1:]) == single

    multi = WriteMultipleRegistersResponse(5, 2)
    assert multi.to_bytes() == b"\x10\x00\x05\x00\x02"
    assert WriteMultipleRegistersResponse.decode_response(multi.to_bytes()[1:]) == multi
    assert single != "not-a-response"


def test_modbus_request_parse_request_valid_and_invalid():
    req = ModbusRequest.parse_request(b"\x01\x00\x00\x00\x01")
    assert isinstance(req, ReadCoils)
    assert req.address == 0
    assert req.quantity == 1

    with pytest.raises(IllegalFunctionException, match="Unsupported function code"):
        ModbusRequest.parse_request(b"\x7f")

    with pytest.raises(IllegalFunctionException, match="no bytes received"):
        ModbusRequest.parse_request(b"")


def test_read_registers_dummy_and_make_response_behavior():
    req = ReadInputRegisters(2, 2)
    response = req.dummy_response()
    assert isinstance(response, ReadInputRegistersResponse)
    assert response.values == b"\x00\x02\x00\x03"

    with pytest.raises(
        ValueError, match="Values length does not match request quantity"
    ):
        req.make_response(b"\x00\x01")

    assert req.make_response(b"\x00\x02\x00\x03").values == b"\x00\x02\x00\x03"


def test_fc_to_cls_mapping_and_modbus_response_fc():
    assert FC_TO_CLS[1] is ReadCoils
    assert FC_TO_CLS[2] is ReadDiscreteInputs
    assert FC_TO_CLS[3] is ReadHoldingRegisters
    assert FC_TO_CLS[4] is ReadInputRegisters
    assert FC_TO_CLS[5] is WriteSingleCoil
    assert FC_TO_CLS[6] is WriteSingleRegister
    assert FC_TO_CLS[15] is WriteMultipleCoils
    assert FC_TO_CLS[16] is WriteMultipleRegisters

    res = ReadDiscreteInputsResponse([True, False])
    assert res.fc() == 2
