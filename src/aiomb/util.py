"""Conversions between bytes and values."""

import re
import struct
from collections.abc import Mapping, Sequence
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


# The struct format characters of complex numbers, and those of their two parts. Python
# itself only supports the former since version 3.14.
_COMPLEX_PARTS = {"F": "f", "D": "d"}

# An optional count and a format character
_STRUCT_ITEM = re.compile(r"(\d*)([xcbB?hHiIlLqQefdFDs])")


def get_offsets(addressing: Addressing) -> Offsets:
    """The offsets of coils, discrete inputs, holding registers and input registers."""
    if not isinstance(addressing, str):
        return addressing
    if addressing not in _OFFSETS:
        raise ValueError(f"Unknown addressing: {addressing!r}")
    return _OFFSETS[addressing]


def check_orders(byteorder: Order | None, wordorder: Order | None = None) -> None:
    """Raises a `ValueError` if an order is not valid. None means that it is not set."""
    for name, order in (("byteorder", byteorder), ("wordorder", wordorder)):
        if order not in ("<", ">", None):
            raise ValueError(f'The {name} should be "<" or ">": {order!r}')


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


def unpack_bits(data: bytes, quantity: int) -> list[bool]:
    """The reverse of `pack_bits`, `quantity` leaves out unused bits at the end."""
    values = [False] * quantity
    for i in range(quantity):
        byte_index, bit_index = divmod(i, 8)
        values[i] = (data[byte_index] >> bit_index) & 1 == 1
    return values


def get_bit_masks(bits: Mapping[int, bool]) -> tuple[int, int]:
    """
    The masks to change some of the bits of a register: the bits to keep, and those that
    are turned on.
    """
    if not bits:
        raise ValueError("There should be at least one bit")
    if not all(bit in range(16) for bit in bits):
        raise ValueError(f"Bits should be 0 to 15, not {sorted(bits)}")
    changed = sum(1 << bit for bit in bits)
    return 0xFFFF & ~changed, sum(1 << bit for bit, value in bits.items() if value)


def unpack_registers(values: Sequence[int]) -> list[bool]:
    """The 16 bits of each register, starting at the least significant one."""
    return [bool(value >> bit & 1) for value in values for bit in range(16)]


def swap_bytes(data: bytes) -> bytes:
    """Swap the two bytes of each register."""
    swapped = bytearray(data)
    swapped[::2], swapped[1::2] = data[1::2], data[::2]
    return bytes(swapped)


def swap_words(data: bytes, size: int) -> bytes:
    """Reverse the order of the registers within each value of `size` bytes."""
    if size <= 2:
        return data
    return b"".join(
        data[i : i + 2]
        for start in range(0, len(data), size)
        for i in range(start + size - 2, start - 1, -2)
    )


def get_size(dtype: str) -> int:
    """The size in bytes of a struct format character."""
    if dtype in _COMPLEX_PARTS:
        return 2 * struct.calcsize(f">{_COMPLEX_PARTS[dtype]}")
    return struct.calcsize(f">{dtype}")


def pack(dtype: str, values: Sequence[Any], byteorder: Order) -> bytes:
    """The same as `struct.pack`, but also supports complex numbers before 3.14."""
    if dtype in _COMPLEX_PARTS:
        dtype = _COMPLEX_PARTS[dtype]
        try:
            values = [part for value in values for part in (value.real, value.imag)]
        except AttributeError:
            raise struct.error("required argument is not a complex") from None
    return struct.pack(f"{byteorder}{len(values)}{dtype}", *values)


def unpack(dtype: str, data: bytes, byteorder: Order) -> tuple[Any, ...]:
    """The reverse of `pack`, for as many values as there are in `data`."""
    part = _COMPLEX_PARTS.get(dtype, dtype)
    count = len(data) // struct.calcsize(f">{part}")
    values = struct.unpack(f"{byteorder}{count}{part}", data)
    if dtype in _COMPLEX_PARTS:
        return tuple(map(complex, values[::2], values[1::2]))
    return values


def count_registers(dtype: str, count: int) -> int:
    """The number of registers for `count` values of a struct format character."""
    quantity, remainder = divmod(count * get_size(dtype), 2)
    if remainder != 0:
        raise ValueError(
            "8-bit values must be read and written in even numbers, as each register"
            " holds two"
        )
    return quantity


def encode(
    dtype: str, values: Sequence[Any], byteorder: Order, wordorder: Order
) -> bytes:
    """Convert values of a struct format character to the bytes of registers."""
    data = pack(dtype, values, byteorder)
    if wordorder == "<":
        data = swap_words(data, get_size(dtype))
    return data


def encode_sequence(
    dtype: str, values: Sequence[Any], byteorder: Order, wordorder: Order
) -> bytes:
    """The same as `encode`, with a clear error if `values` is a single value."""
    if not isinstance(values, Sequence):
        raise TypeError(
            f"Should be a sequence of values, not {values!r}. Use the method without an"
            " s at the end for a single value, such as `write_f32`"
        )
    return encode(dtype, values, byteorder, wordorder)


def decode(
    dtype: str, data: bytes, byteorder: Order, wordorder: Order
) -> tuple[Any, ...]:
    """The reverse of `encode`."""
    if wordorder == "<":
        data = swap_words(data, get_size(dtype))
    return unpack(dtype, data, byteorder)


def parse_struct(format: str) -> list[tuple[str, int]]:
    """
    Split a struct format, such as "2I4xf", into its format characters and their counts.
    Raises a `ValueError` if it does not consist of whole registers.
    """
    if format[:1] in tuple("@=<>!"):
        raise ValueError(
            f"Format {format!r} should not start with {format[0]!r}, the byteorder and"
            " wordorder apply instead"
        )
    items: list[tuple[str, int]] = []
    size = 0
    for part in format.split():
        position = 0
        while position < len(part):
            match = _STRUCT_ITEM.match(part, position)
            if match is None:
                raise ValueError(f"Invalid format {format!r} at {part[position:]!r}")
            position = match.end()
            count, dtype = int(match[1] or 1), match[2]
            if size % 2 != 0 and get_size(dtype) > 1:
                raise ValueError(
                    f"{match[0]!r} in format {format!r} does not start at a whole"
                    ' register, use "x" to skip a byte'
                )
            items.append((dtype, count))
            size += count * get_size(dtype)
    if size == 0:
        raise ValueError(f"Format {format!r} is empty")
    if size % 2 != 0:
        raise ValueError(
            f"Format {format!r} is {size} bytes, which is not a whole number of"
            ' registers. Use "x" to skip a byte'
        )
    return items


def count_struct_registers(format: str) -> int:
    """The number of registers of a struct format."""
    return sum(count * get_size(dtype) for dtype, count in parse_struct(format)) // 2


def encode_struct(
    format: str, values: Sequence[Any], byteorder: Order, wordorder: Order
) -> bytes:
    """Convert values of a struct format to the bytes of registers."""
    items = parse_struct(format)
    # Text is a single value, and skipped bytes are none
    counts = [{"s": 1, "x": 0}.get(dtype, count) for dtype, count in items]
    if len(values) != sum(counts):
        raise ValueError(
            f"Format {format!r} needs {sum(counts)} values, not {len(values)}"
        )
    result = b""
    start = 0
    for (dtype, size), count in zip(items, counts):
        part = values[start : start + count]
        start += count
        if dtype == "x":
            result += bytes(size)
        elif dtype == "s":
            if len(part[0]) > size:  # Otherwise, struct leaves out the rest
                raise ValueError(f"Value {part[0]!r} does not fit in {size} bytes")
            result += struct.pack(f"{size}s", part[0])
        else:
            result += encode(dtype, part, byteorder, wordorder)
    return result


def decode_struct(
    format: str, data: bytes, byteorder: Order, wordorder: Order
) -> tuple[Any, ...]:
    """The reverse of `encode_struct`."""
    values: list[Any] = []
    start = 0
    for dtype, count in parse_struct(format):
        end = start + count * get_size(dtype)
        values += decode(dtype, data[start:end], byteorder, wordorder)
        start = end
    return tuple(values)


class PrettyRepr:
    """Adds a repr that shows all attributes."""

    def __repr__(self):
        fields = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items())
        return f"{self.__class__.__name__}({fields})"
