"""Conversions between bytes and values."""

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


# The struct format characters of complex numbers, and those of their two parts. Python
# itself only supports the former since version 3.14.
_COMPLEX_PARTS = {"F": "f", "D": "d"}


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


class PrettyRepr:
    """Adds a repr that shows all attributes."""

    def __repr__(self):
        fields = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items())
        return f"{self.__class__.__name__}({fields})"
