"""Memory for registers and bits, that a server can share with its clients."""

import copy
import struct
from collections.abc import Iterable, Sequence
from typing import Any, Self, overload

from aiomb.register import (
    Bit,
    BitTable,
    Data,
    Register,
    RegisterTable,
    check_orders,
    decode_values,
    encode_values,
)
from aiomb.util import Order, decode, encode

type Ranges = range | Iterable[range]

# The number of addresses in each table
SIZE = 0x10000


class _Memory:
    """
    Base class of `RegisterMemory` and `BitMemory`. All addresses exist, `ranges` only
    limits which ones clients can use.
    """

    def __init__(self, ranges: Ranges | None, offset: int) -> None:
        self._offset = offset  # The first address
        if ranges is None:
            ranges = range(offset, offset + SIZE)
        self._ranges = (ranges,) if isinstance(ranges, range) else tuple(ranges)
        # Has a 1 for each address that clients can use, which is quick to check
        self._open = bytearray(SIZE)
        for addresses in self._ranges:
            if not isinstance(addresses, range) or addresses.step != 1:
                raise TypeError(f"Should be a range without a step: {addresses!r}")
            if len(addresses) > 0:
                span = self._get_span(addresses.start, len(addresses))
                self._open[span] = b"\1" * len(addresses)

    @property
    def ranges(self) -> tuple[range, ...]:
        """The addresses that clients can use."""
        return self._ranges

    def _get_span(self, address: int, quantity: int) -> slice:
        """The zero-based addresses, raises an `IndexError` if they do not exist."""
        start = address - self._offset
        if start < 0 or start + quantity > SIZE:
            raise IndexError(
                f"Address {address} with quantity {quantity} is out of range, should be"
                f" {self._offset} to {self._offset + SIZE - 1}"
            )
        return slice(start, start + quantity)

    def _is_open(self, start: int, quantity: int) -> bool:
        """Whether clients can use all of these zero-based addresses."""
        return 0 not in self._open[start : start + quantity]


class BitMemory(_Memory):
    """
    The values of all coils or discrete inputs. Use it like a list of booleans, with the
    address as the index: `memory[3] = True` or `memory[0:8]`. Its length is fixed.
    """

    def __init__(
        self,
        ranges: Ranges | None = None,
        *,
        table: BitTable = "coil",
        offset: int = 0,
    ) -> None:
        super().__init__(ranges, offset)
        self.table: BitTable = table
        self._bits = [False] * SIZE

    def _get_slice(self, key: slice) -> slice:
        if key.step not in (None, 1):
            raise ValueError("A step is not supported")
        start = self._offset if key.start is None else key.start
        stop = self._offset + SIZE if key.stop is None else key.stop
        return self._get_span(start, max(0, stop - start))

    @overload
    def __getitem__(self, key: int) -> bool: ...
    @overload
    def __getitem__(self, key: slice) -> list[bool]: ...
    def __getitem__(self, key: int | slice) -> bool | list[bool]:
        if isinstance(key, slice):
            return self._bits[self._get_slice(key)]
        return self._bits[self._get_span(key, 1).start]

    @overload
    def __setitem__(self, key: int, value: bool) -> None: ...
    @overload
    def __setitem__(self, key: slice, value: Iterable[bool]) -> None: ...
    def __setitem__(self, key: int | slice, value: Any) -> None:
        if not isinstance(key, slice):
            self._bits[self._get_span(key, 1).start] = bool(value)
            return
        span = self._get_slice(key)
        values = [bool(v) for v in value]
        if len(values) != span.stop - span.start:
            raise ValueError(
                f"Got {len(values)} values for {span.stop - span.start} addresses"
            )
        self._bits[span] = values

    def read(self, target: Bit) -> bool:
        """Read the value of a `Coil` or `DiscreteInput`."""
        self._check_table(target)
        return self[target.address]

    def write(self, target: Bit, value: bool | Sequence[bool]) -> None:
        """Write one or more values, starting at a `Coil` or `DiscreteInput`."""
        self._check_table(target)
        values = list(value) if isinstance(value, Sequence) else [value]
        raw = [target.to_raw(v) for v in values]
        self[target.address : target.address + len(raw)] = raw

    def _check_table(self, target: Bit) -> None:
        if target.table != self.table:
            raise ValueError(f"{target} is not in the {self.table} table")

    def _load(self, start: int, quantity: int) -> list[bool]:
        """The values of zero-based addresses, as they are sent."""
        return self._bits[start : start + quantity]

    def _store(self, start: int, values: list[bool]) -> None:
        self._bits[start : start + len(values)] = values

    def _copy(self) -> Self:
        new = copy.copy(self)
        new._bits = self._bits.copy()
        return new


class RegisterMemory(_Memory):
    """
    The values of all holding or input registers. Its methods are those of the client,
    without waiting for anything. Use `memory[3]` for a single unsigned register, and
    `data` for the bytes.
    """

    def __init__(
        self,
        ranges: Ranges | None = None,
        *,
        table: RegisterTable = "holding",
        offset: int = 0,
        byteorder: Order = ">",
        wordorder: Order = ">",
    ) -> None:
        super().__init__(ranges, offset)
        check_orders(byteorder, wordorder)
        self.table: RegisterTable = table
        self.byteorder: Order = byteorder
        self.wordorder: Order = wordorder
        self._data = memoryview(bytearray(2 * SIZE))

    @property
    def data(self) -> memoryview:
        """
        All bytes, as they are sent. A register has 2, so those of the first one are
        `data[0:2]`. They can be changed, but only by the same number of bytes.
        """
        return self._data

    def __getitem__(self, address: int) -> int:
        return self.read_u16(address)

    def __setitem__(self, address: int, value: int) -> None:
        self.write_u16(address, value)

    def read_bytes(self, address: int, quantity: int = 1) -> bytes:
        """Read the bytes of one or more registers, `byteorder` does not apply."""
        span = self._get_span(address, quantity)
        return self._load(span.start, quantity)

    def write_bytes(self, address: int, data: bytes) -> None:
        """
        Write the bytes of one or more registers, `byteorder` does not apply. There
        should be 2 for each register.
        """
        if len(data) % 2 != 0:
            raise ValueError("Should be an even number of bytes, 2 for each register")
        self._store(self._get_span(address, len(data) // 2).start, data)

    def read[T](self, target: Register[T] | Data[T]) -> T:
        """Read the value of a `Register`, `String` or `Bytes`."""
        return self.read_block(target, count=1)[0]

    def read_block[T](self, target: Register[T] | Data[T], count: int) -> tuple[T, ...]:
        """Read `count` consecutive values, starting at the address of `target`."""
        self._check_table(target)
        if isinstance(target, Register):
            quantity = target.quantity(count)
        else:
            quantity = target.quantity * count
        data = self.read_bytes(target.address, quantity)
        raw = decode_values(target, data, self.byteorder, self.wordorder)
        return tuple(target.from_raw(value) for value in raw)

    def write[T](self, target: Register[T] | Data[T], value: T | Sequence[T]) -> None:
        """
        Write one or more consecutive values, starting at a `Register`, `String` or
        `Bytes`. Raises a `ValueError` if a value is not within its limits.
        """
        self._check_table(target)
        # Text and bytes are sequences as well, but a single value here
        values: list[Any] = [value]
        if isinstance(value, Sequence) and not isinstance(value, str | bytes):
            values = list(value)
        raw = [target.to_raw(v) for v in values]
        if isinstance(target, Register):
            target.quantity(len(raw))  # Raises if the values do not fill registers
        data = encode_values(target, raw, self.byteorder, self.wordorder)
        self.write_bytes(target.address, data)

    def _check_table(self, target: Register[Any] | Data[Any]) -> None:
        if target.table != self.table:
            raise ValueError(f"{target} is not in the {self.table} table")

    def _load(self, start: int, quantity: int) -> bytes:
        """The bytes of zero-based addresses."""
        return bytes(self._data[2 * start : 2 * (start + quantity)])

    def _store(self, start: int, data: bytes) -> None:
        self._data[2 * start : 2 * start + len(data)] = data

    def _copy(self) -> Self:
        new = copy.copy(self)
        new._data = memoryview(bytearray(self._data))
        return new

    def _read(self, address: int, dtype: str, count: int) -> tuple[Any, ...]:
        """Read `count` values of a struct format character."""
        if count < 1:
            raise ValueError("Count should be at least 1")
        quantity, remainder = divmod(count * struct.calcsize(f">{dtype}"), 2)
        if remainder != 0:
            raise ValueError(
                "8-bit values must be read in even numbers, as each register holds two"
            )
        data = self.read_bytes(address, quantity)
        return decode(dtype * count, data, self.byteorder, self.wordorder)

    def _write(self, address: int, dtype: str, data: Any) -> None:
        """Write one or more values of a struct format character."""
        values = data if isinstance(data, Sequence) else [data]
        self.write_bytes(
            address,
            encode(dtype * len(values), values, self.byteorder, self.wordorder),
        )

    def read_i8s(self, address: int, count: int) -> tuple[int, ...]:
        """Read `count` signed 8-bit integers, `count` should be even."""
        return self._read(address, "b", count)

    def write_i8s(self, address: int, data: Sequence[int]) -> None:
        """Write an even number of signed 8-bit integers."""
        self._write(address, "b", data)

    def read_u8s(self, address: int, count: int) -> tuple[int, ...]:
        """Read `count` unsigned 8-bit integers, `count` should be even."""
        return self._read(address, "B", count)

    def write_u8s(self, address: int, data: Sequence[int]) -> None:
        """Write an even number of unsigned 8-bit integers."""
        self._write(address, "B", data)

    def read_i16(self, address: int) -> int:
        """Read a signed 16-bit integer."""
        return self._read(address, "h", 1)[0]

    def read_i16s(self, address: int, count: int) -> tuple[int, ...]:
        """Read `count` signed 16-bit integers."""
        return self._read(address, "h", count)

    def write_i16(self, address: int, value: int) -> None:
        """Write a signed 16-bit integer."""
        self._write(address, "h", value)

    def write_i16s(self, address: int, data: int | Sequence[int]) -> None:
        """Write one or more signed 16-bit integers."""
        self._write(address, "h", data)

    def read_u16(self, address: int) -> int:
        """Read an unsigned 16-bit integer."""
        return self._read(address, "H", 1)[0]

    def read_u16s(self, address: int, count: int) -> tuple[int, ...]:
        """Read `count` unsigned 16-bit integers."""
        return self._read(address, "H", count)

    def write_u16(self, address: int, value: int) -> None:
        """Write an unsigned 16-bit integer."""
        self._write(address, "H", value)

    def write_u16s(self, address: int, data: int | Sequence[int]) -> None:
        """Write one or more unsigned 16-bit integers."""
        self._write(address, "H", data)

    def read_i32(self, address: int) -> int:
        """Read a signed 32-bit integer."""
        return self._read(address, "i", 1)[0]

    def read_i32s(self, address: int, count: int) -> tuple[int, ...]:
        """Read `count` signed 32-bit integers."""
        return self._read(address, "i", count)

    def write_i32(self, address: int, value: int) -> None:
        """Write a signed 32-bit integer."""
        self._write(address, "i", value)

    def write_i32s(self, address: int, data: int | Sequence[int]) -> None:
        """Write one or more signed 32-bit integers."""
        self._write(address, "i", data)

    def read_u32(self, address: int) -> int:
        """Read an unsigned 32-bit integer."""
        return self._read(address, "I", 1)[0]

    def read_u32s(self, address: int, count: int) -> tuple[int, ...]:
        """Read `count` unsigned 32-bit integers."""
        return self._read(address, "I", count)

    def write_u32(self, address: int, value: int) -> None:
        """Write an unsigned 32-bit integer."""
        self._write(address, "I", value)

    def write_u32s(self, address: int, data: int | Sequence[int]) -> None:
        """Write one or more unsigned 32-bit integers."""
        self._write(address, "I", data)

    def read_i64(self, address: int) -> int:
        """Read a signed 64-bit integer."""
        return self._read(address, "q", 1)[0]

    def read_i64s(self, address: int, count: int) -> tuple[int, ...]:
        """Read `count` signed 64-bit integers."""
        return self._read(address, "q", count)

    def write_i64(self, address: int, value: int) -> None:
        """Write a signed 64-bit integer."""
        self._write(address, "q", value)

    def write_i64s(self, address: int, data: int | Sequence[int]) -> None:
        """Write one or more signed 64-bit integers."""
        self._write(address, "q", data)

    def read_u64(self, address: int) -> int:
        """Read an unsigned 64-bit integer."""
        return self._read(address, "Q", 1)[0]

    def read_u64s(self, address: int, count: int) -> tuple[int, ...]:
        """Read `count` unsigned 64-bit integers."""
        return self._read(address, "Q", count)

    def write_u64(self, address: int, value: int) -> None:
        """Write an unsigned 64-bit integer."""
        self._write(address, "Q", value)

    def write_u64s(self, address: int, data: int | Sequence[int]) -> None:
        """Write one or more unsigned 64-bit integers."""
        self._write(address, "Q", data)

    def read_f16(self, address: int) -> float:
        """Read a 16-bit float."""
        return self._read(address, "e", 1)[0]

    def read_f16s(self, address: int, count: int) -> tuple[float, ...]:
        """Read `count` 16-bit floats."""
        return self._read(address, "e", count)

    def write_f16(self, address: int, value: float) -> None:
        """Write a 16-bit float."""
        self._write(address, "e", value)

    def write_f16s(self, address: int, data: float | Sequence[float]) -> None:
        """Write one or more 16-bit floats."""
        self._write(address, "e", data)

    def read_f32(self, address: int) -> float:
        """Read a 32-bit float."""
        return self._read(address, "f", 1)[0]

    def read_f32s(self, address: int, count: int) -> tuple[float, ...]:
        """Read `count` 32-bit floats."""
        return self._read(address, "f", count)

    def write_f32(self, address: int, value: float) -> None:
        """Write a 32-bit float."""
        self._write(address, "f", value)

    def write_f32s(self, address: int, data: float | Sequence[float]) -> None:
        """Write one or more 32-bit floats."""
        self._write(address, "f", data)

    def read_f64(self, address: int) -> float:
        """Read a 64-bit float."""
        return self._read(address, "d", 1)[0]

    def read_f64s(self, address: int, count: int) -> tuple[float, ...]:
        """Read `count` 64-bit floats."""
        return self._read(address, "d", count)

    def write_f64(self, address: int, value: float) -> None:
        """Write a 64-bit float."""
        self._write(address, "d", value)

    def write_f64s(self, address: int, data: float | Sequence[float]) -> None:
        """Write one or more 64-bit floats."""
        self._write(address, "d", data)

    def read_c64(self, address: int) -> complex:
        """Read a 64-bit complex number."""
        return self._read(address, "F", 1)[0]

    def read_c64s(self, address: int, count: int) -> tuple[complex, ...]:
        """Read `count` 64-bit complex numbers."""
        return self._read(address, "F", count)

    def write_c64(self, address: int, value: complex) -> None:
        """Write a 64-bit complex number."""
        self._write(address, "F", value)

    def write_c64s(self, address: int, data: complex | Sequence[complex]) -> None:
        """Write one or more 64-bit complex numbers."""
        self._write(address, "F", data)

    def read_c128(self, address: int) -> complex:
        """Read a 128-bit complex number."""
        return self._read(address, "D", 1)[0]

    def read_c128s(self, address: int, count: int) -> tuple[complex, ...]:
        """Read `count` 128-bit complex numbers."""
        return self._read(address, "D", count)

    def write_c128(self, address: int, value: complex) -> None:
        """Write a 128-bit complex number."""
        self._write(address, "D", value)

    def write_c128s(self, address: int, data: complex | Sequence[complex]) -> None:
        """Write one or more 128-bit complex numbers."""
        self._write(address, "D", data)
