"""Descriptions of the registers, coils and discrete inputs of a device as a class."""

from __future__ import annotations

import struct
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, fields, replace
from enum import Enum
from types import NoneType, UnionType
from typing import (
    Annotated,
    Any,
    ClassVar,
    Self,
    Union,
    cast,
    dataclass_transform,
    get_args,
    get_origin,
    get_type_hints,
)

from aiomb.functions import WriteMultipleCoils, WriteMultipleRegisters
from aiomb.register import (
    Bit,
    Data,
    Location,
    Register,
    Table,
    decode_raw,
    encode_raw,
)
from aiomb.util import Order, check_orders, pack

# The most registers and bits that fit in a write request. Reads allow slightly more
# (125 and 2000), but using one limit groups values the same way for both.
MAX_REGISTERS = WriteMultipleRegisters.MAX_QUANTITY
MAX_BITS = WriteMultipleCoils.MAX_QUANTITY

# How definitions are sorted
_TABLE_ORDER: tuple[Table, ...] = ("discrete", "coil", "input", "holding")


@dataclass(frozen=True, init=False)
class Base:
    """
    Annotates a nested specification with an offset, added to all its addresses. A list
    of specifications takes one offset for each item, or a single offset and a `count`.
    With a `count`, items are `stride` addresses apart, or directly follow each other in
    memory if there is no `stride`.

    Coils and discrete inputs use the same offsets as registers, unless `bits` or
    `bit_stride` is given.
    """

    addresses: tuple[int, ...]
    count: int | None
    stride: int | None
    bits: tuple[int, ...] | None
    bit_stride: int | None

    def __init__(
        self,
        *addresses: int,
        count: int | None = None,
        stride: int | None = None,
        bits: int | Iterable[int] | None = None,
        bit_stride: int | None = None,
    ) -> None:
        if bits is not None:
            bits = (bits,) if isinstance(bits, int) else tuple(bits)
        if not addresses:
            raise TypeError("Base needs at least one address")
        if count is not None and len(addresses) != 1:
            raise TypeError("Base takes either several addresses or a count, not both")
        if count is not None and count < 1:
            raise ValueError("Base count must be at least 1")
        if bits is not None and len(bits) != len(addresses):
            raise TypeError("Base needs as many bits as addresses")
        for name, value in (("stride", stride), ("bit_stride", bit_stride)):
            if value is not None and count is None:
                raise TypeError(f"Base {name} needs a count")
            if value is not None and value < 1:
                raise ValueError(f"Base {name} must be at least 1")
        object.__setattr__(self, "addresses", addresses)
        object.__setattr__(self, "count", count)
        object.__setattr__(self, "stride", stride)
        object.__setattr__(self, "bits", bits)
        object.__setattr__(self, "bit_stride", bit_stride)

    @property
    def is_single(self) -> bool:
        """Whether there is one address without a count, so it is not for a list."""
        return len(self.addresses) == 1 and self.count is None

    def offsets(self, specification: type[Specification]) -> list[tuple[int, int]]:
        """The offsets of the registers and of the bits of each item."""
        name = specification.__name__
        layout = specification.__layout__
        if self.bits is None and self.bit_stride is None:
            shared = self._expand(name, layout, self.addresses, self.stride)
            return [(offset, offset) for offset in shared]

        registers = [item for item in layout if not item.is_bit]
        bits = [item for item in layout if item.is_bit]
        bit_addresses = self.addresses if self.bits is None else self.bits
        return list(
            zip(
                self._expand(name, registers, self.addresses, self.stride),
                self._expand(name, bits, bit_addresses, self.bit_stride),
                strict=True,
            )
        )

    def _expand(
        self,
        name: str,
        items: list[Field],
        addresses: tuple[int, ...],
        stride: int | None,
    ) -> list[int]:
        """The offset of each item, for either its registers, its bits or both."""
        if self.count is None:
            return list(addresses)
        if stride is None:
            stride = _get_size(name, items)
        else:
            _check_stride(name, items, self.count, stride)
        return [addresses[0] + i * stride for i in range(self.count)]


def get_base_offsets(base: int | Base) -> tuple[int, int]:
    """The offsets of registers and bits, for a base that is passed to a method."""
    if isinstance(base, int):
        return base, base
    if not base.is_single:
        raise TypeError("`base` should be a single address")
    address = base.addresses[0]
    return address, address if base.bits is None else base.bits[0]


@dataclass(frozen=True)
class Nested:
    """A field that is another specification, or a list of them."""

    specification: type[Specification]
    length: int | None  # None if it is not a list


@dataclass(frozen=True)
class Field:
    """A value of a specification and its place in memory."""

    name: str  # Dotted if nested, such as "meter.voltage" or "phases.0.voltage"
    location: Location
    # In bytes for registers, as 8-bit values can start halfway one. In bits otherwise.
    start: int

    @property
    def end(self) -> int:
        """The end of the value, in the same unit as `start`."""
        return self.start + self.location.size

    def to_raw(self, specification: Specification) -> Any:
        """Get the value from `specification`, as it should be stored."""
        try:
            return self.location.to_raw(_get_value(specification, self.name))
        except ValueError as e:
            raise ValueError(f"{self.name}: {e}") from e

    @property
    def is_bit(self) -> bool:
        return isinstance(self.location, Bit)

    @property
    def addresses(self) -> range:
        """All addresses that the value is a part of."""
        unit = self.location.UNIT
        return range(self.start // unit, (self.end + unit - 1) // unit)


@dataclass
class Block:
    """Values that are read or written with a single request."""

    table: Table
    fields: list[Field]

    @property
    def is_bits(self) -> bool:
        return self.fields[0].is_bit

    @property
    def address(self) -> int:
        """The first address."""
        return self.fields[0].addresses.start

    @property
    def quantity(self) -> int:
        """The number of addresses."""
        return self.fields[-1].addresses.stop - self.address

    def encode(self, raw: Sequence[Any], byteorder: Order, wordorder: Order) -> bytes:
        """Convert the stored values of all fields to the bytes of the registers."""
        data = b""
        for item, value in zip(self.fields, raw, strict=True):
            assert not isinstance(item.location, Bit)
            data += encode_raw(item.location, [value], byteorder, wordorder)
        return data

    def decode(self, data: bytes, byteorder: Order, wordorder: Order) -> list[Any]:
        """Get the stored values of all fields, skips bytes that are not part of any."""
        start = self.address * 2
        raw: list[Any] = []
        for item in self.fields:
            assert not isinstance(item.location, Bit)
            part = data[item.start - start : item.end - start]
            raw += decode_raw(item.location, part, byteorder, wordorder)
        return raw

    def select_bits(self, values: Sequence[bool]) -> list[bool]:
        """The bits that are part of a field, from all those in the block."""
        return [values[item.start - self.address] for item in self.fields]

    def from_raw(self, raw: Sequence[Any]) -> dict[str, Any]:
        """Convert stored values to scaled ones, by the name of the field."""
        return {
            item.name: item.location.from_raw(value)
            for item, value in zip(self.fields, raw, strict=True)
        }

    def to_raw(self, specification: Specification) -> list[Any]:
        """Get the values of all fields, as they should be stored."""
        return [item.to_raw(specification) for item in self.fields]


def _get_value(specification: Specification, name: str) -> Any:
    """Get a value by its dotted name."""
    value: Any = specification
    for part in name.split("."):
        value = value[int(part)] if part.isdigit() else getattr(value, part)
    return value


def _set_value(specification: Specification, name: str, value: Any) -> None:
    """Set a value by its dotted name."""
    parent, _, field_name = name.rpartition(".")
    target = _get_value(specification, parent) if parent else specification
    setattr(target, field_name, value)


def _group(items: Iterable[Field], max_gap: int = 0) -> list[Block]:
    """Group successive fields that are at most `max_gap` addresses apart."""
    blocks: list[Block] = []
    for item in items:
        block = blocks[-1] if blocks else None
        table, unit = item.location.table, item.location.UNIT
        limit = MAX_BITS if item.is_bit else MAX_REGISTERS
        if (
            block is not None
            and block.table == table
            and 0 <= item.start - block.fields[-1].end <= max_gap * unit
            and item.addresses.stop - block.address <= limit
        ):
            block.fields.append(item)
        else:
            blocks.append(Block(table, [item]))
    return blocks


def _get_size(name: str, items: list[Field]) -> int:
    """The number of addresses from the first up to and including the last value."""
    ranges: dict[Table, range] = {}
    for item in items:
        found = ranges.get(item.location.table, item.addresses)
        ranges[item.location.table] = range(
            min(found.start, item.addresses.start), max(found.stop, item.addresses.stop)
        )

    sizes = {len(addresses) for addresses in ranges.values()}
    if len(sizes) > 1:
        raise TypeError(
            f"Cannot use only a count for {name}, as its size is ambiguous: it takes up"
            " different numbers of holding registers, input registers, coils or"
            " discrete inputs. Add a stride to the Base, or give bits their own offset"
            " with `bits` or `bit_stride`"
        )
    return sizes.pop() if sizes else 0


def _check_stride(name: str, items: list[Field], count: int, stride: int) -> None:
    """
    Check that items do not overlap. The stride may be smaller than the size of an item,
    as items can be interleaved.
    """
    used = {(item.location.table, a) for item in items for a in item.addresses}
    for i in range(1, count):
        if any((table, address + i * stride) in used for table, address in used):
            raise TypeError(
                f"A stride of {stride} is too small for {name}, as its items would"
                " overlap"
            )


def _parse_hint(hint: Any) -> tuple[Any, bool, list[Any]]:
    """Split a type hint in its type, whether it can be None, and its annotations."""
    is_optional = False
    metadata: list[Any] = []
    while True:
        if get_origin(hint) is Annotated:
            hint, *annotations = get_args(hint)
            metadata += annotations
        elif get_origin(hint) in (Union, UnionType) and NoneType in get_args(hint):
            is_optional = True
            hint = Union[tuple(a for a in get_args(hint) if a is not NoneType)]  # noqa
        else:
            return hint, is_optional, metadata


def _is_enum(python_type: Any) -> bool:
    return isinstance(python_type, type) and issubclass(python_type, Enum)


def _check_type(
    name: str, python_type: Any, is_optional: bool, location: Location
) -> None:
    """Check that values at `location` match the type annotation of the field."""
    has_nan = isinstance(location, Register) and location.nan is not None
    if is_optional and not has_nan:
        raise TypeError(f"{name}: can only be None if its Register has a nan")
    if isinstance(location, Bit):
        if python_type is not bool:
            raise TypeError(
                f"{name}: type should be bool, as it is a {type(location).__name__}"
            )
        return
    if isinstance(location, Data):
        if python_type is not location.python_type:
            raise TypeError(
                f"{name}: type should be {location.python_type.__name__}, as it is a"
                f" {type(location).__name__}"
            )
        return
    if python_type in (str, bytes):
        kind = "String" if python_type is str else "Bytes"
        raise TypeError(
            f"{name}: type {python_type.__name__} should be annotated with, or follow,"
            f" a {kind}"
        )
    if python_type is bool:
        raise TypeError(
            f"{name}: a bool should be annotated with, or follow, a Coil or"
            " DiscreteInput"
        )
    if _is_enum(python_type):
        if not location.is_exact_integer:
            raise TypeError(
                f"{name}: an enum needs an integer dtype without a gain or offset"
            )
    elif python_type not in (int, float, complex):
        raise TypeError(
            f"{name}: type should be int, float, complex or a Specification, an Enum,"
            " str for a String, bytes for Bytes, or bool for a Coil or DiscreteInput"
        )
    if (python_type is complex) != location.is_complex:
        raise TypeError(
            f"{name}: type {python_type.__name__} does not match"
            f" dtype {location.dtype!r}"
        )
    if python_type is int and not location.is_exact_integer:
        raise TypeError(
            f"{name}: type should be float, as the register has a float dtype or"
            " is scaled"
        )
    if has_nan and not is_optional:
        raise TypeError(
            f"{name}: type should be {python_type.__name__} | None, as the register has"
            " a nan"
        )


def _move[L: Location](location: L, offset: int) -> L:
    return replace(location, address=location.address + offset)


def _set_orders(item: Field, byteorder: Order | None, wordorder: Order | None) -> Field:
    """
    Apply the orders of a specification to a field, unless it already has its own. That
    can also be from a nested specification, as those are created first.
    """
    register = item.location
    if not isinstance(register, Register) or (byteorder, wordorder) == (None, None):
        return item
    register = replace(
        register,
        byteorder=register.byteorder or byteorder,
        wordorder=register.wordorder or wordorder,
    )
    return replace(item, location=register)


def _get_nested_offsets(
    name: str, specification: type[Specification], base: Base | None, is_list: bool
) -> list[tuple[int, int]]:
    """The offsets of the registers and bits of each item, one if it is not a list."""
    if base is None:
        if is_list:
            raise TypeError(
                f"{name}: a list should be annotated with a Base that has an address"
                " for each item, or a count"
            )
        return [(0, 0)]
    if not is_list and not base.is_single:
        raise TypeError(
            f"{name}: several addresses or a count only apply to lists,"
            f" use list[{specification.__name__}]"
        )
    return base.offsets(specification)


def _get_nested_fields(
    name: str,
    specification: type[Specification],
    offsets: list[tuple[int, int]],
    is_list: bool,
) -> list[Field]:
    """The fields of a nested specification, with their dotted names and addresses."""
    result: list[Field] = []
    for index, (register_offset, bit_offset) in enumerate(offsets):
        prefix = f"{name}.{index}" if is_list else name
        for inner in specification.__layout__:
            offset = bit_offset if inner.is_bit else register_offset
            result.append(
                Field(
                    f"{prefix}.{inner.name}",
                    _move(inner.location, offset),
                    start=inner.start + offset * inner.location.UNIT,
                )
            )
    return result


def _build_layout(
    cls: type[Any],
) -> tuple[list[Field], dict[str, Nested]]:
    """Returns all values, including those of nested specifications, and the latter."""
    hints = get_type_hints(cls, include_extras=True)
    layout: list[Field] = []
    nested: dict[str, Nested] = {}
    current: Location | None = None  # The most recent annotation
    position = 0  # In the same unit as `Field.start`
    has_base = False  # Whether an earlier nested specification has a base

    def check_aligned(before: str) -> None:
        if isinstance(current, Register) and position % 2 != 0:
            raise TypeError(
                f"{cls.__name__}: 8-bit values should come in pairs, as each register"
                f" holds two (odd number before {before})"
            )

    for item in fields(cls):
        name = f"{cls.__name__}.{item.name}"
        python_type, is_optional, metadata = _parse_hint(hints[item.name])
        base: Base | None = None
        location: Location | None = None
        for annotation in metadata:
            if isinstance(annotation, Register | Data | Bit):
                location = annotation
            elif isinstance(annotation, Base):
                base = annotation

        is_list = get_origin(python_type) is list
        inner_type = get_args(python_type)[0] if is_list else python_type
        if isinstance(inner_type, type) and issubclass(inner_type, Specification):
            check_aligned(before=name)
            if is_optional:
                raise TypeError(f"{name}: a nested specification cannot be None")
            if location is not None:
                raise TypeError(
                    f"{name}: a nested specification should be annotated with a Base"
                    f" instead of a {type(location).__name__}"
                )
            if base is None and not is_list and has_base:
                # It could be mistaken to follow the previous one in memory
                raise TypeError(
                    f"{name}: should be annotated with a Base, like the nested"
                    " specification before it"
                )
            has_base = base is not None
            offsets = _get_nested_offsets(name, inner_type, base, is_list)
            nested[item.name] = Nested(inner_type, len(offsets) if is_list else None)
            layout += _get_nested_fields(item.name, inner_type, offsets, is_list)
            current, position = None, 0
            continue

        if base is not None:
            raise TypeError(f"{name}: a Base only applies to nested specifications")
        if location is not None:
            check_aligned(before=name)
            current, position = location, location.address * location.UNIT
        if current is None:
            raise TypeError(
                f"{name}: the first field, and the first after a nested specification,"
                " should be annotated with a Register, String, Bytes, Coil or"
                " DiscreteInput"
            )
        _check_type(name, python_type, is_optional, current)
        if current.size > 1:
            check_aligned(before=name)

        if isinstance(current, Register):
            # The type of the field determines the enum, so it is not copied to others
            enum = python_type if _is_enum(python_type) else None
            if location is not None and current.enum not in (None, enum):
                raise TypeError(f"{name}: type does not match the enum of the Register")
            try:
                current = replace(current, enum=enum)
            except ValueError as e:
                raise TypeError(f"{name}: {e}") from e

        location = replace(current, address=position // current.UNIT)
        layout.append(Field(item.name, location, start=position))
        position = layout[-1].end

    check_aligned(before="the end")
    return layout, nested


@dataclass_transform(kw_only_default=True)
class Specification:
    """
    Base class to describe the registers, coils and discrete inputs of a device.

    Annotate a field with a `Register` to set its address, dtype and scaling. The fields
    after it directly follow in memory and share its other settings, up to the next
    annotated field. Use a `String` for a `str`, `Bytes` for `bytes`, and a `Coil` or
    `DiscreteInput` for a `bool` in the same way. Subclasses are turned into
    dataclasses.

    A field can also be another specification, optionally annotated with a `Base`, or a
    list of them, annotated with a `Base` that has an address for each item or a count.

    Values that are at most `max_gap` addresses apart are read with a single request, so
    `class Meter(Specification, max_gap=10)` skips over gaps of up to 10 addresses.

    Set `byteorder` or `wordorder` in the same way to use another order than the client.
    A `Register` or nested specification with an order of its own keeps that.
    """

    __layout__: ClassVar[list[Field]] = []
    __nested__: ClassVar[dict[str, Nested]] = {}
    __max_gap__: ClassVar[int] = 0
    __byteorder__: ClassVar[Order | None] = None
    __wordorder__: ClassVar[Order | None] = None

    def __init_subclass__(
        cls,
        max_gap: int | None = None,
        byteorder: Order | None = None,
        wordorder: Order | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(**kwargs)
        dataclass(kw_only=True)(cls)
        check_orders(byteorder, wordorder)
        cls.__byteorder__ = byteorder or cls.__byteorder__
        cls.__wordorder__ = wordorder or cls.__wordorder__
        layout, cls.__nested__ = _build_layout(cls)
        cls.__layout__ = [
            _set_orders(item, cls.__byteorder__, cls.__wordorder__) for item in layout
        ]
        if max_gap is not None:
            if max_gap < 0:
                raise ValueError("max_gap must not be negative")
            cls.__max_gap__ = max_gap

    @classmethod
    def definitions(cls, base: int = 0) -> dict[str, Location]:
        """
        The complete definition of each field, such as a `Register` or `Coil`. They have
        their own address (to which `base` is added), and all settings that they share
        with the annotated field before them.

        These are sorted by table (discrete inputs, coils, input registers and then
        holding registers), and by address within each table.

        Fields of nested specifications have dotted names, such as "meter.voltage" or
        "phases.0.voltage".
        """
        items = sorted(
            cls.__layout__,
            key=lambda i: (_TABLE_ORDER.index(i.location.table), i.start),
        )
        return {item.name: _move(item.location, base) for item in items}

    @classmethod
    def registers(cls, base: int = 0) -> dict[str, Register[Any] | Data[Any]]:
        """Only the `definitions` that are a `Register`, `String` or `Bytes`."""
        return {
            name: location
            for name, location in cls.definitions(base).items()
            if not isinstance(location, Bit)
        }

    @classmethod
    def bits(cls, base: int = 0) -> dict[str, Bit]:
        """Only the `definitions` that are a `Coil` or `DiscreteInput`."""
        return {
            name: location
            for name, location in cls.definitions(base).items()
            if isinstance(location, Bit)
        }

    @classmethod
    def _from_values(cls, values: dict[str, Any], prefix: str = "") -> Self:
        """Create an instance from the values by dotted name."""
        kwargs: dict[str, Any] = {}
        for item in fields(cast(Any, cls)):
            name = prefix + item.name
            nested = cls.__nested__.get(item.name)
            if nested is None:
                kwargs[item.name] = values[name]
            elif nested.length is None:
                kwargs[item.name] = nested.specification._from_values(
                    values, prefix=f"{name}."
                )
            else:
                kwargs[item.name] = [
                    nested.specification._from_values(values, prefix=f"{name}.{index}.")
                    for index in range(nested.length)
                ]
        return cls(**kwargs)

    def validate(self) -> None:
        """
        Check that all values fit their register and are within its limits. This also
        happens when writing, but not when reading.

        Raises:
            ValueError: One or more values are invalid, the message lists all of them.
        """
        self._check_lengths()
        errors: list[str] = []
        for item in self.__layout__:
            try:
                raw = item.to_raw(self)
                if isinstance(item.location, Register):
                    pack(item.location.fmt, [raw], ">")
            except ValueError as e:
                errors.append(str(e))
            except (struct.error, OverflowError) as e:
                errors.append(f"{item.name}: {e}")
        if errors:
            raise ValueError(f"Invalid {type(self).__name__}: {'; '.join(errors)}")

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: Any) -> Any:
        """
        Lets Pydantic call `validate`, in addition to what it checks for any dataclass.
        Only Pydantic calls this, so it does not need to be installed otherwise.
        """
        from pydantic_core import core_schema

        def validate(value: Specification) -> Specification:
            value.validate()
            return value

        return core_schema.no_info_after_validator_function(validate, handler(source))

    def _check_lengths(self) -> None:
        """Check that lists still have the right length, as they can be modified."""
        for name, nested in self.__nested__.items():
            value = getattr(self, name)
            if nested.length is None:
                value._check_lengths()
                continue
            if len(value) != nested.length:
                raise ValueError(
                    f"{type(self).__name__}.{name} should have {nested.length} items,"
                    f" but has {len(value)}"
                )
            for item in value:
                item._check_lengths()

    @classmethod
    def _read_blocks(cls) -> list[Block]:
        """The requests that are needed to read all values."""
        items = sorted(cls.__layout__, key=lambda i: (i.location.table, i.start))
        return _group(items, cls.__max_gap__)

    @classmethod
    def _write_blocks(cls, only: str | Iterable[str] | None = None) -> list[Block]:
        """Never spans gaps, as that would overwrite addresses without a field."""
        items = cls.__layout__
        if only is not None:
            names = {only} if isinstance(only, str) else set(only)

            def matches(item: Field, name: str) -> bool:
                return item.name == name or item.name.startswith(f"{name}.")

            unknown = {n for n in names if not any(matches(i, n) for i in items)}
            if unknown:
                raise ValueError(f"{cls.__name__} has no fields: {sorted(unknown)}")
            items = [i for i in items if any(matches(i, name) for name in names)]

        blocks = _group(items)
        for block in blocks:
            if block.table in ("input", "discrete"):
                raise ValueError(
                    "Input registers and discrete inputs are read-only, use `only` to"
                    " select other fields"
                )
            # There are no gaps, so only the start and the end can be half a register
            if not block.is_bits and (
                block.fields[0].start % 2 != 0 or block.fields[-1].end % 2 != 0
            ):
                raise ValueError(
                    "8-bit values that share a register should be written together"
                )
        return blocks
