"""Definitions of single values: registers, text, bytes, coils and discrete inputs."""

from __future__ import annotations

import codecs
import math
import struct
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, ClassVar, Literal, overload

from aiomb.functions import WriteMultipleRegisters
from aiomb.util import (
    Order,
    check_orders,
    count_registers,
    decode,
    encode,
    get_size,
    pack,
    swap_bytes,
    unpack,
)

type RealDType = Literal[
    "i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "f16", "f32", "f64"
]
type ComplexDType = Literal["c64", "c128"]
type RegisterTable = Literal["holding", "input"]
type BitTable = Literal["coil", "discrete"]
type Table = RegisterTable | BitTable

_INTEGER_FORMATS = {
    "i8": "b",
    "u8": "B",
    "i16": "h",
    "u16": "H",
    "i32": "i",
    "u32": "I",
    "i64": "q",
    "u64": "Q",
}
_FORMATS = _INTEGER_FORMATS | {
    "f16": "e",
    "f32": "f",
    "f64": "d",
    "c64": "F",
    "c128": "D",
}


def _check_table(table: str) -> None:
    if table not in ("holding", "input"):
        raise ValueError(f"Unknown table: {table!r}")


@dataclass(frozen=True, kw_only=True)
class Register[T]:
    """
    Describes a value stored in one or more registers, and how it is scaled:
    `value = raw / gain + offset`.

    Attributes:
        address: Address of the first register.
        dtype: How the value is stored.
        gain: The stored value is divided by this.
        offset: Added after dividing.
        table: Either "holding", or "input" for read-only input registers.
        min: The lowest value that can be written, after scaling.
        max: The highest value that can be written, after scaling.
        allowed: The only values that can be written, after scaling.
        nan: The stored value that means there is no value, which is then None. This is
            before scaling, such as 0xFFFF. Use `math.nan` for the NaN of float dtypes.
        enum: Convert values to members of this enum, which should have integer values.
            Unknown values are read as an integer, but cannot be written.
        byteorder: Order of the bytes, instead of that of the specification or client.
        wordorder: Order of the registers, relative to `byteorder`. Also instead of that
            of the specification or client.
    """

    # The size of an address, in bytes
    UNIT: ClassVar[int] = 2

    address: int
    dtype: RealDType | ComplexDType = "u16"
    gain: float = 1
    offset: float = 0
    table: RegisterTable = "holding"
    min: float | None = None
    max: float | None = None
    allowed: Collection[T] | None = None
    nan: float | None = None
    enum: type[Enum] | None = None
    byteorder: Order | None = None
    wordorder: Order | None = None

    if TYPE_CHECKING:
        # Lets type checkers derive the type of the value from the arguments
        @overload
        def __init__(
            self: Register[float],
            *,
            address: int,
            dtype: RealDType = "u16",
            gain: float = 1,
            offset: float = 0,
            table: RegisterTable = "holding",
            min: float | None = None,
            max: float | None = None,
            allowed: Collection[float] | None = None,
            nan: None = None,
            byteorder: Order | None = None,
            wordorder: Order | None = None,
        ) -> None: ...
        @overload
        def __init__(
            self: Register[float | None],
            *,
            address: int,
            dtype: RealDType = "u16",
            gain: float = 1,
            offset: float = 0,
            table: RegisterTable = "holding",
            min: float | None = None,
            max: float | None = None,
            allowed: Collection[float] | None = None,
            nan: float,
            byteorder: Order | None = None,
            wordorder: Order | None = None,
        ) -> None: ...
        @overload
        def __init__(
            self: Register[complex],
            *,
            address: int,
            dtype: ComplexDType,
            gain: float = 1,
            offset: float = 0,
            table: RegisterTable = "holding",
            allowed: Collection[complex] | None = None,
            byteorder: Order | None = None,
            wordorder: Order | None = None,
        ) -> None: ...
        @overload
        def __init__[E: Enum](
            self: Register[E],
            *,
            address: int,
            dtype: RealDType = "u16",
            table: RegisterTable = "holding",
            allowed: Collection[E] | None = None,
            nan: None = None,
            enum: type[E],
            byteorder: Order | None = None,
            wordorder: Order | None = None,
        ) -> None: ...
        @overload
        def __init__[E: Enum](
            self: Register[E | None],
            *,
            address: int,
            dtype: RealDType = "u16",
            table: RegisterTable = "holding",
            allowed: Collection[E] | None = None,
            nan: float,
            enum: type[E],
            byteorder: Order | None = None,
            wordorder: Order | None = None,
        ) -> None: ...
        def __init__(self, **kwargs: Any) -> None: ...

    def __post_init__(self) -> None:
        if self.dtype not in _FORMATS:
            raise ValueError(f"Unknown dtype: {self.dtype!r}")
        _check_table(self.table)
        if self.gain == 0:
            raise ValueError("Gain must not be 0")
        check_orders(self.byteorder, self.wordorder)

        if self.is_complex and (self.min, self.max, self.nan) != (None, None, None):
            raise ValueError("Complex dtypes do not support min, max and nan")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("Min must not be higher than max")
        if self.allowed is not None:
            if len(self.allowed) == 0:
                raise ValueError("Allowed must not be empty")
            allowed = tuple(v.value if isinstance(v, Enum) else v for v in self.allowed)
            object.__setattr__(self, "allowed", allowed)
        if self.nan is not None:
            object.__setattr__(self, "nan", self._normalize_nan(self.nan))

        if self.enum is not None:
            self._check_enum(self.enum)

    def _check_enum(self, enum: type[Enum]) -> None:
        if not self.is_exact_integer:
            raise ValueError("An enum needs an integer dtype without a gain or offset")
        for member in enum:
            try:
                self._as_stored(member.value)
            except struct.error:
                raise ValueError(
                    f"{member} has value {member.value!r}, which does not fit in"
                    f" {self.dtype}"
                ) from None

    def _normalize_nan(self, nan: float) -> float:
        """Convert to exactly the value that would be decoded from the registers."""
        if self.dtype not in _INTEGER_FORMATS and math.isnan(nan):
            return nan
        bits = self.size * 8
        if self.dtype.startswith("i") and 1 << (bits - 1) <= nan < 1 << bits:
            nan -= 1 << bits  # Such as 0x8000, which is -32768 as an i16
        try:
            return self._as_stored(nan)
        except (struct.error, OverflowError):
            raise ValueError(f"Nan {nan!r} does not fit in {self.dtype}") from None

    @property
    def fmt(self) -> str:
        """
        The struct format character of a single value. Python itself only supports those
        of complex numbers since version 3.14.
        """
        return _FORMATS[self.dtype]

    @property
    def size(self) -> int:
        """The size of a single value, in bytes."""
        return get_size(self.fmt)

    @property
    def is_complex(self) -> bool:
        """Whether values are complex numbers."""
        return self.dtype in ("c64", "c128")

    @property
    def is_exact_integer(self) -> bool:
        """Whether values are integers that are not scaled."""
        return self.dtype in _INTEGER_FORMATS and self.gain == 1 and self.offset == 0

    def quantity(self, count: int = 1) -> int:
        """The number of 16-bit registers that `count` values take up."""
        return count_registers(self.fmt, count)

    def _as_stored(self, raw: Any) -> Any:
        """The value after encoding and decoding it, as float dtypes lose precision."""
        return unpack(self.fmt, pack(self.fmt, [raw], ">"), ">")[0]

    def _scale(self, value: Any) -> Any:
        return (value - self.offset) * self.gain

    def _is_nan(self, raw: Any) -> bool:
        if self.nan is None:
            return False
        return raw != raw if math.isnan(self.nan) else raw == self.nan

    def from_raw(self, raw: Any) -> T:
        """Convert a stored value to a scaled one. This does not check any limits."""
        if self._is_nan(raw):
            return None  # type: ignore
        if self.enum is not None:
            try:
                return self.enum(raw)  # type: ignore
            except ValueError:
                return raw  # Raising would lose all other values of the response
        # Not only a shortcut: dividing would make large integers lose precision
        if self.gain == 1 and self.offset == 0:
            return raw
        return raw / self.gain + self.offset

    def to_raw(self, value: T) -> Any:
        """
        Convert a scaled value to a stored one, rounded for integer dtypes. Raises a
        `ValueError` if the value is not allowed.
        """
        if value is None:
            if self.nan is None:
                raise ValueError("Value cannot be None, as the register has no nan")
            return self.nan

        if isinstance(value, Enum):
            if self.enum is not None and not isinstance(value, self.enum):
                raise ValueError(f"Value {value!r} is not a {self.enum.__name__}")
            value = value.value

        is_integer = self.dtype in _INTEGER_FORMATS
        raw = self._scale(value)
        if is_integer:
            raw = round(raw)
        limits = (self.min, self.max, self.allowed, self.nan, self.enum)
        if all(limit is None for limit in limits):
            return raw

        stored = raw if is_integer else self._as_stored(raw)
        if self._is_nan(stored):
            raise ValueError(f"Value {value} is stored as the nan, use None instead")
        self.check_raw(stored)
        return raw

    def check_raw(self, raw: Any) -> None:
        """Raises a `ValueError` if a stored value is outside of the limits."""
        if self._is_nan(raw):
            return

        if self.enum is not None:
            try:
                is_member = self.enum(raw).value == raw
            except ValueError:
                is_member = False
            if not is_member:
                raise ValueError(f"Value {raw} is not a valid {self.enum.__name__}")

        # Compares stored values, as scaled ones can have small rounding errors. Limits
        # of integers are not rounded, as they can be in between two stored values.
        is_integer = self.dtype in _INTEGER_FORMATS
        tolerance = 1e-6 if is_integer else 0
        sign = 1 if self.gain > 0 else -1

        def limit(value: Any) -> Any:
            return (
                self._scale(value)
                if is_integer
                else self._as_stored(self._scale(value))
            )

        # These are written such that a float NaN is refused
        if self.min is not None and not (raw - limit(self.min)) * sign >= -tolerance:
            raise ValueError(f"Value {self.from_raw(raw)} is lower than {self.min}")
        if self.max is not None and not (limit(self.max) - raw) * sign >= -tolerance:
            raise ValueError(f"Value {self.from_raw(raw)} is higher than {self.max}")
        if self.allowed is not None and not any(
            abs(raw - limit(value)) <= tolerance for value in self.allowed
        ):
            raise ValueError(f"Value {self.from_raw(raw)} is not one of {self.allowed}")


@dataclass(frozen=True, kw_only=True)
class Data[T]:
    """Base class of `String` and `Bytes`, which take up a fixed number of registers."""

    python_type: ClassVar[type]
    # The size of an address, in bytes
    UNIT: ClassVar[int] = 2
    # The most registers that fit in a write request
    MAX_QUANTITY: ClassVar[int] = WriteMultipleRegisters.MAX_QUANTITY

    address: int
    quantity: int
    table: RegisterTable = "holding"
    byteorder: Order = ">"

    def __post_init__(self) -> None:
        _check_table(self.table)
        check_orders(self.byteorder)
        if not (1 <= self.quantity <= self.MAX_QUANTITY):
            raise ValueError(f"Quantity must be between 1 and {self.MAX_QUANTITY}")

    @property
    def size(self) -> int:
        """The size of a single value, in bytes."""
        return self.quantity * 2

    def from_raw(self, raw: bytes) -> T:
        """Convert stored bytes to a value. This does not raise if they are invalid."""
        raise NotImplementedError

    def to_raw(self, value: T) -> bytes:
        """
        Convert a value to the bytes to store. Raises a `ValueError` if it does not fit.
        """
        raise NotImplementedError

    def check_raw(self, raw: bytes) -> None:
        """Raises a `ValueError` if stored bytes are invalid."""


@dataclass(frozen=True, kw_only=True)
class String(Data[str]):
    """
    Describes text stored in registers, which hold 2 bytes each.

    Shorter text is filled up with null characters, which are removed when reading.
    Bytes that are not valid text are read as "\ufffd", which cannot be written.

    Attributes:
        address: Address of the first register.
        quantity: The number of registers, 1 to 123.
        table: Either "holding", or "input" for read-only input registers.
        byteorder: Use "<" if the two bytes of each register are swapped. That of the
            client or specification does not apply.
        encoding: How the text is stored, such as "utf-8" or "ascii".
    """

    python_type = str

    encoding: str = "utf-8"

    def __post_init__(self) -> None:
        super().__post_init__()
        try:
            codecs.lookup(self.encoding)
        except LookupError:
            raise ValueError(f"Unknown encoding: {self.encoding!r}") from None

    def from_raw(self, raw: bytes) -> str:
        # Raising would lose all other values of the response
        return raw.decode(self.encoding, errors="replace").rstrip("\0")

    def to_raw(self, value: str) -> bytes:
        if not isinstance(value, str):
            raise ValueError(f"Value should be a str, not {value!r}")
        if "\ufffd" in value:
            raise ValueError(f"Value {value!r} has characters that were not valid text")
        raw = value.encode(self.encoding)
        if len(raw) > self.size:
            raise ValueError(
                f"Value {value!r} is too long, it takes up {len(raw)} bytes instead of"
                f" at most {self.size}"
            )
        return raw.ljust(self.size, b"\0")

    def check_raw(self, raw: bytes) -> None:
        raw.decode(self.encoding)  # A UnicodeDecodeError is a ValueError


@dataclass(frozen=True, kw_only=True)
class Bytes(Data[bytes]):
    """
    Describes bytes stored in registers, which hold 2 each.

    Attributes:
        address: Address of the first register.
        quantity: The number of registers, 1 to 123. Values have exactly twice as many
            bytes.
        table: Either "holding", or "input" for read-only input registers.
        byteorder: Use "<" if the two bytes of each register are swapped. That of the
            client or specification does not apply.
    """

    python_type = bytes

    def from_raw(self, raw: bytes) -> bytes:
        return raw

    def to_raw(self, value: bytes) -> bytes:
        if not isinstance(value, bytes | bytearray):
            raise ValueError(f"Value should be bytes, not {value!r}")
        if len(value) != self.size:
            raise ValueError(f"Value should be {self.size} bytes, not {len(value)}")
        return bytes(value)


@dataclass(frozen=True, kw_only=True)
class Bit:
    """Base class of `Coil` and `DiscreteInput`."""

    table: ClassVar[BitTable]
    # The sizes of an address and of a value, in bits
    UNIT: ClassVar[int] = 1
    size: ClassVar[int] = 1

    address: int

    def from_raw(self, raw: bool) -> bool:
        return raw

    def to_raw(self, value: bool) -> bool:
        if value not in (True, False):
            raise ValueError(f"Value should be a bool, not {value!r}")
        return bool(value)


@dataclass(frozen=True, kw_only=True)
class Coil(Bit):
    """Describes a bit that can be read and written."""

    table = "coil"


@dataclass(frozen=True, kw_only=True)
class DiscreteInput(Bit):
    """Describes a read-only bit."""

    table = "discrete"


type Location = Register[Any] | Data[Any] | Bit


def to_raw_values(target: Location, value: Any) -> list[Any]:
    """Convert one value or a sequence of them to stored ones, and check them."""
    # Text and bytes are sequences as well, but a single value here
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        value = [value]
    return [target.to_raw(v) for v in value]


def encode_raw(
    target: Register[Any] | Data[Any],
    raw: Sequence[Any],
    byteorder: Order,
    wordorder: Order,
) -> bytes:
    """
    Convert stored values to the bytes of registers. The orders are those of the client
    or server, which a `Register` can override. They do not apply to text and bytes.
    """
    if isinstance(target, Data):
        data = b"".join(raw)
        return swap_bytes(data) if target.byteorder == "<" else data
    return encode(
        target.fmt, raw, target.byteorder or byteorder, target.wordorder or wordorder
    )


def decode_raw(
    target: Register[Any] | Data[Any],
    data: bytes,
    byteorder: Order,
    wordorder: Order,
) -> tuple[Any, ...]:
    """The reverse of `encode_raw`."""
    if isinstance(target, Data):
        if target.byteorder == "<":
            data = swap_bytes(data)
        size = target.size
        return tuple(data[i : i + size] for i in range(0, len(data), size))
    return decode(
        target.fmt, data, target.byteorder or byteorder, target.wordorder or wordorder
    )


def encode_values(
    target: Register[Any] | Data[Any], value: Any, byteorder: Order, wordorder: Order
) -> bytes:
    """
    Convert one value or a sequence of them to the bytes of whole registers. Raises a
    `ValueError` if a value is not allowed.
    """
    raw = to_raw_values(target, value)
    if isinstance(target, Register):
        target.quantity(len(raw))  # Raises if the values do not fill registers
    return encode_raw(target, raw, byteorder, wordorder)


def decode_values[T](
    target: Register[T] | Data[T], data: bytes, byteorder: Order, wordorder: Order
) -> tuple[T, ...]:
    """The reverse of `encode_values`. This does not check any limits."""
    raw = decode_raw(target, data, byteorder, wordorder)
    return tuple(target.from_raw(value) for value in raw)


def get_quantity(target: Register[Any] | Data[Any], count: int) -> int:
    """The number of registers that `count` values take up."""
    if isinstance(target, Register):
        return target.quantity(count)
    return target.quantity * count
