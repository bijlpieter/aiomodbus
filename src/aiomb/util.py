import re
import struct
from collections.abc import Iterable
from typing import Literal


def subclasses(cls, based_on: Literal["FUNCTION_CODE", "EXCEPTION_CODE"]):
    for subclass in cls.__subclasses__():
        if getattr(subclass, based_on, None):
            yield subclass
        yield from subclasses(subclass, based_on=based_on)


def pack_bits(values: list[bool]) -> bytes:
    quantity = len(values)
    byte_count = (quantity + 7) // 8
    result = bytearray(byte_count)
    for i, value in enumerate(values):
        byte_index, bit_index = divmod(i, 8)
        result[byte_index] |= int(value) << bit_index
    return bytes(result)


def unpack_bits(data: bytes, quantity: int | None = None) -> list[bool]:
    if quantity is None:
        quantity = len(data) * 8

    values = [False] * quantity
    for i in range(quantity):
        byte_index, bit_index = divmod(i, 8)
        values[i] = (data[byte_index] >> bit_index) & 1 == 1
    return values


def _rle_decode(s: str) -> str:
    return re.sub(r"(\d+)(\D)", lambda m: int(m.group(1)) * m.group(2), s)


def swap_words(data: bytes, fmt: str) -> bytes:
    if len(data) != struct.calcsize(fmt):
        raise ValueError("Data length does not match format size")

    swapped = bytearray(data)

    ptr = 0
    for c in _rle_decode(fmt):
        size = struct.calcsize(c)
        if size == 4:
            swapped[ptr : ptr + 4] = data[ptr + 2 : ptr + 4] + data[ptr : ptr + 2]
        elif size == 8:
            swapped[ptr : ptr + 8] = (
                data[ptr + 6 : ptr + 8]
                + data[ptr + 4 : ptr + 6]
                + data[ptr + 2 : ptr + 4]
                + data[ptr : ptr + 2]
            )
        elif size == 16:
            swapped[ptr : ptr + 16] = (
                data[ptr + 14 : ptr + 16]
                + data[ptr + 12 : ptr + 14]
                + data[ptr + 10 : ptr + 12]
                + data[ptr + 8 : ptr + 10]
                + data[ptr + 6 : ptr + 8]
                + data[ptr + 4 : ptr + 6]
                + data[ptr + 2 : ptr + 4]
                + data[ptr : ptr + 2]
            )
        elif size not in {1, 2}:
            raise ValueError(f"Unsupported format character: {c}")
        ptr += size

    return bytes(swapped)


class Decoder:
    def __init__(
        self,
        data: bytes,
        byteorder: Literal["<", ">"] = ">",
        wordorder: Literal["<", ">"] = ">",
    ):
        self.data = data
        self.byteorder = byteorder
        self.wordorder = wordorder

    def like(self, fmt: str) -> tuple:
        data = self.data if self.wordorder == ">" else swap_words(self.data, fmt)
        return struct.unpack(self.byteorder + fmt, data)

    def iter_like(self, fmt: str) -> Iterable[tuple]:
        data = self.data if self.wordorder == ">" else swap_words(self.data, fmt)
        return struct.iter_unpack(self.byteorder + fmt, data)

    def to_bytes(self) -> bytes:
        return self.data

    def to_str(self, encoding: str = "utf-8", errors: str = "strict") -> str:
        return self.data.decode(encoding, errors)

    def to_bits(self, quantity: int | None = None) -> list[bool]:
        return unpack_bits(self.data, quantity)

    def to_i8(self) -> int:
        return self.like("b")[0]

    def to_u8(self) -> int:
        return self.like("B")[0]

    def to_i16(self) -> int:
        return self.like("h")[0]

    def to_u16(self) -> int:
        return self.like("H")[0]

    def to_i32(self) -> int:
        return self.like("i")[0]

    def to_u32(self) -> int:
        return self.like("I")[0]

    def to_i64(self) -> int:
        return self.like("q")[0]

    def to_u64(self) -> int:
        return self.like("Q")[0]

    def to_f16(self) -> int:
        return self.like("e")[0]

    def to_f32(self) -> float:
        return self.like("f")[0]

    def to_f64(self) -> float:
        return self.like("d")[0]

    def to_c64(self) -> complex:
        return self.like("F")[0]

    def to_c128(self) -> complex:
        return self.like("D")[0]

    def to_i8s(self) -> tuple[int, ...]:
        return self.like(f"{len(self.data)}b")

    def to_u8s(self) -> tuple[int, ...]:
        return self.like(f"{len(self.data)}B")

    def to_i16s(self) -> tuple[int, ...]:
        return self.like(f"{len(self.data) // 2}h")

    def to_u16s(self) -> tuple[int, ...]:
        return self.like(f"{len(self.data) // 2}H")

    def to_i32s(self) -> tuple[int, ...]:
        return self.like(f"{len(self.data) // 4}i")

    def to_u32s(self) -> tuple[int, ...]:
        return self.like(f"{len(self.data) // 4}I")

    def to_i64s(self) -> tuple[int, ...]:
        return self.like(f"{len(self.data) // 8}q")

    def to_u64s(self) -> tuple[int, ...]:
        return self.like(f"{len(self.data) // 8}Q")

    def to_f16s(self) -> tuple[float, ...]:
        return self.like(f"{len(self.data) // 2}e")

    def to_f32s(self) -> tuple[float, ...]:
        return self.like(f"{len(self.data) // 4}f")

    def to_f64s(self) -> tuple[float, ...]:
        return self.like(f"{len(self.data) // 8}d")

    def to_c64s(self) -> tuple[complex, ...]:
        return self.like(f"{len(self.data) // 8}F")

    def to_c128s(self) -> tuple[complex, ...]:
        return self.like(f"{len(self.data) // 16}D")


class PrettyRepr:
    def __repr__(self):
        fields = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items())
        return f"{self.__class__.__name__}({fields})"
