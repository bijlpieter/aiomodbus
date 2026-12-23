"""Conversions between bytes and values."""

import re
import struct
from collections.abc import Sequence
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


def swap_bytes(data: bytes) -> bytes:
    """Swap the two bytes of each register."""
    swapped = bytearray(data)
    swapped[::2], swapped[1::2] = data[1::2], data[::2]
    return bytes(swapped)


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
    """Convert values to the bytes of registers, `fmt` has no byte order prefix."""
    data = struct.pack(byteorder + fmt, *values)
    return data if wordorder == ">" else swap_words(data, fmt)


def decode(
    fmt: str, data: bytes, byteorder: Order, wordorder: Order
) -> tuple[Any, ...]:
    """The reverse of `encode`."""
    if wordorder == "<":
        data = swap_words(data, fmt)
    return struct.unpack(byteorder + fmt, data)


class PrettyRepr:
    """Adds a repr that shows all attributes."""

    def __repr__(self):
        fields = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items())
        return f"{self.__class__.__name__}({fields})"
