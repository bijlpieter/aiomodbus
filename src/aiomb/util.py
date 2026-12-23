"""Conversions between bytes and values."""

import re
import struct
from collections.abc import Iterable, Sequence
from typing import Any, Literal

type Order = Literal["<", ">"]
type Offsets = tuple[int, int, int, int]
type Addressing = Literal["zero-based", "one-based", "prefix-convention"] | Offsets

# Offsets of: coils, discrete inputs, holding registers, input registers
_OFFSETS: dict[str, Offsets] = {
    "zero-based": (0, 0, 0, 0),
    "one-based": (1, 1, 1, 1),
    "prefix-convention": (1, 10001, 40001, 30001),
}


def get_offsets(addressing: Addressing) -> Offsets:
    """The offsets of coils, discrete inputs, holding registers and input registers."""
    return _OFFSETS[addressing] if isinstance(addressing, str) else addressing


def subclasses(cls, based_on: Literal["FUNCTION_CODE", "EXCEPTION_CODE"]):
    """All direct and indirect subclasses that have a function or exception code."""
    for subclass in cls.__subclasses__():
        if getattr(subclass, based_on, None):
            yield subclass
        yield from subclasses(subclass, based_on=based_on)


def pack_bits(values: list[bool]) -> bytes:
    """Pack 8 values in each byte, starting at the least significant bit."""
    quantity = len(values)
    byte_count = (quantity + 7) // 8
    result = bytearray(byte_count)
    for i, value in enumerate(values):
        byte_index, bit_index = divmod(i, 8)
        result[byte_index] |= int(value) << bit_index
    return bytes(result)


def unpack_bits(data: bytes, quantity: int | None = None) -> list[bool]:
    """The reverse of `pack_bits`, `quantity` leaves out unused bits at the end."""
    if quantity is None:
        quantity = len(data) * 8

    values = [False] * quantity
    for i in range(quantity):
        byte_index, bit_index = divmod(i, 8)
        values[i] = (data[byte_index] >> bit_index) & 1 == 1
    return values


def _rle_decode(s: str) -> str:
    """Write out the counts in a struct format, such as "2Hf" to "HHf"."""
    return re.sub(r"(\d+)(\D)", lambda m: int(m.group(1)) * m.group(2), s)


def swap_words(data: bytes, fmt: str) -> bytes:
    """
    Reverse the order of the 16-bit words within each value of the struct format `fmt`,
    which should not have a byte order prefix.
    """
    if len(data) != struct.calcsize(f">{fmt}"):
        raise ValueError("Data length does not match format size")

    swapped = bytearray()
    for c in _rle_decode(fmt):
        size = struct.calcsize(f">{c}")
        value = data[len(swapped) : len(swapped) + size]
        if size <= 2:
            swapped += value
        else:
            for i in range(size - 2, -1, -2):
                swapped += value[i : i + 2]
    return bytes(swapped)


def encode(
    fmt: str, values: Sequence[Any], byteorder: Order, wordorder: Order
) -> bytes:
    """The reverse of `Decoder.like`."""
    data = struct.pack(byteorder + fmt, *values)
    return data if wordorder == ">" else swap_words(data, fmt)


class Decoder:
    """
    Converts the bytes of registers to other types.

    Methods such as `to_f32` return a single value, and those such as `to_f32s` a tuple
    of all values. The data should have exactly the size of the type, or for a tuple a
    multiple of it.
    """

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
        """
        Decode mixed types, using a struct format without a byte order prefix. For
        example, "Hf" is an unsigned 16-bit integer followed by a 32-bit float.
        """
        data = self.data if self.wordorder == ">" else swap_words(self.data, fmt)
        return struct.unpack(self.byteorder + fmt, data)

    def iter_like(self, fmt: str) -> Iterable[tuple]:
        """Decode repeated groups of mixed types, see `like`."""
        data = self.data
        if self.wordorder == "<":
            repeat = len(data) // struct.calcsize(f">{fmt}")
            data = swap_words(data, fmt * repeat)
        return struct.iter_unpack(self.byteorder + fmt, data)

    def to_bytes(self) -> bytes:
        """The original data, without changes to the byte or word order."""
        return self.data

    def to_str(self, encoding: str = "utf-8", errors: str = "strict") -> str:
        """Decode text, the byte and word order do not apply."""
        return self.data.decode(encoding, errors)

    def to_bits(self, quantity: int | None = None) -> list[bool]:
        """
        The bits of each byte, starting at the least significant one. The byte and word
        order do not apply.
        """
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

    def to_f16(self) -> float:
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
    """Adds a repr that shows all attributes."""

    def __repr__(self):
        fields = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items())
        return f"{self.__class__.__name__}({fields})"
