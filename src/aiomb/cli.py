"""The command line interface, see `aiomb --help`."""

import argparse
import asyncio
import logging
import struct
import sys
from collections.abc import Callable, Sequence
from typing import Any

from aiomb.client import AIOModbusClient
from aiomb.exception import AIOMBResponseException
from aiomb.functions import ModbusRequest, ModbusResponse
from aiomb.register import Bytes, Coil, DiscreteInput, Location, Register, String
from aiomb.server import AIOModbusDummy

logger = logging.getLogger(__name__)

INTEGERS = ["u16", "i16", "u32", "i32", "u64", "i64", "u8", "i8"]
FLOATS = ["f16", "f32", "f64"]
COMPLEX = ["c64", "c128"]
NUMBERS = INTEGERS + FLOATS + COMPLEX
BOOLS = {"1": True, "true": True, "on": True, "0": False, "false": False, "off": False}


class LoggingServer(AIOModbusDummy):
    """Stores values in memory, and logs all requests."""

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        response = await super().handle(request, uid)
        logger.info(f"Unit {uid}: {request!r} -> {response!r}")
        return response


def parse_int(text: str) -> int:
    """Also accepts other notations, such as 0x10."""
    try:
        return int(text, 0)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {text!r}") from None


def parse_count(text: str) -> int:
    count = parse_int(text)
    if count < 1:
        raise argparse.ArgumentTypeError("should be at least 1")
    return count


def parse_seconds(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        seconds = 0
    if not seconds > 0:
        raise argparse.ArgumentTypeError(f"not a positive number: {text!r}")
    return seconds


def parse_target(text: str) -> tuple[str, int]:
    """Split "host:port", IPv6 addresses with a port need brackets."""
    port = ""
    if text.startswith("["):
        host, _, port = text[1:].partition("]")
        port = port.removeprefix(":")
    elif text.count(":") == 1:
        host, _, port = text.partition(":")
    else:
        host = text
    if not host or (port and not port.isdecimal()):
        raise argparse.ArgumentTypeError(f"not a host or host:port: {text!r}")
    return host, int(port or 502)


def parse_value(text: str, args: argparse.Namespace) -> Any:
    """Convert a value to write, raises a `ValueError` if it has the wrong type."""
    if args.table == "coil":
        if text.lower() not in BOOLS:
            raise ValueError(f"Not a coil value: {text!r} (use {', '.join(BOOLS)})")
        return BOOLS[text.lower()]
    if args.type == "str":
        return text
    if args.type == "bytes":
        return bytes.fromhex(text)
    if args.type in COMPLEX:
        return complex(text)
    if args.type in FLOATS or args.gain != 1:
        return float(text)
    return int(text, 0)


def make_location(args: argparse.Namespace, quantity: int = 1) -> Location:
    """The definition of the (first) value, `quantity` is for text and bytes."""
    if args.table in ("coil", "discrete"):
        cls = Coil if args.table == "coil" else DiscreteInput
        return cls(address=args.address)
    if args.type in ("str", "bytes"):
        cls = String if args.type == "str" else Bytes
        return cls(address=args.address, quantity=quantity, table=args.table)
    dtype = "u16" if args.type == "bits" else args.type
    return Register(address=args.address, dtype=dtype, gain=args.gain, table=args.table)


def format_float(value: float, fmt: str) -> str:
    """The shortest text that is stored as the same value, so 21.1 as an f32 is 21.1."""
    if value.is_integer():
        return str(value)
    stored = struct.pack(fmt, value)
    for digits in range(1, 17):
        rounded = float(f"{value:.{digits}g}")
        try:
            if struct.pack(fmt, rounded) == stored:
                return str(rounded)
        except OverflowError:  # Rounded up to more than the highest value
            pass
    return str(value)


def format_value(value: Any, args: argparse.Namespace) -> str:
    if args.type == "bits":
        return f"{value:016b}"
    if args.type == "bytes":
        return value.hex(" ")
    if args.type in ("f16", "f32") and args.gain == 1:
        return format_float(value, ">e" if args.type == "f16" else ">f")
    return str(value)


def make_client(args: argparse.Namespace) -> AIOModbusClient:
    host, port = args.target
    return AIOModbusClient(
        host,
        port,
        uid=args.uid,
        byteorder="<" if args.byteorder == "little" else ">",
        wordorder="<" if args.wordorder == "little" else ">",
        addressing=args.addressing,
        timeout=args.timeout,
    )


async def read_once(client: AIOModbusClient, args: argparse.Namespace) -> None:
    if args.type in ("str", "bytes"):
        location, count = make_location(args, quantity=args.count or 1), 1
    else:
        location = make_location(args)
        count = args.count or (2 if args.type in ("u8", "i8") else 1)
    values = await client.read_block(location, count)
    for index, value in enumerate(values):
        address = args.address + index * location.size // location.UNIT
        print(f"{address}: {format_value(value, args)}", flush=True)


async def run_read(args: argparse.Namespace) -> None:
    async with make_client(args) as client:
        if args.watch is None:
            await read_once(client, args)
            return
        while True:
            try:
                await read_once(client, args)
            except (AIOMBResponseException, OSError, EOFError) as e:
                print_error(e, args)  # It may work again the next time
            await asyncio.sleep(args.watch)


async def run_write(args: argparse.Namespace) -> None:
    values = [parse_value(text, args) for text in args.values]
    if args.type in ("str", "bytes"):
        if len(values) != 1:
            raise ValueError(f"Can only write one {args.type}, use quotes for spaces")
        size = len(values[0].encode() if args.type == "str" else values[0])
        location = make_location(args, quantity=args.count or max(1, (size + 1) // 2))
    else:
        location = make_location(args)
    async with make_client(args) as client:
        await client.write(location, values)


async def run_serve(args: argparse.Namespace) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    async with LoggingServer(host=args.host, port=args.port) as server:
        print(f"Serving on {args.host}:{server.port}, stop with Ctrl+C", flush=True)
        await asyncio.Future()


def add_client_arguments(parser: argparse.ArgumentParser, tables: list[str]) -> None:
    parser.add_argument(
        "target", type=parse_target, help="host or host:port, the default port is 502"
    )
    parser.add_argument("address", type=parse_int, help="address of the first value")
    parser.add_argument(
        "--table", choices=tables, default="holding", help="default: %(default)s"
    )
    parser.add_argument(
        "--gain", type=float, default=1, help="stored values are divided by this"
    )
    parser.add_argument("--uid", type=parse_int, default=1, help="unit ID, default: 1")
    for name in ("byteorder", "wordorder"):
        parser.add_argument(
            f"--{name}", choices=["big", "little"], default="big", help="default: big"
        )
    parser.add_argument(
        "--addressing",
        choices=["zero-based", "one-based", "prefix-convention"],
        default="zero-based",
        help="how addresses are numbered, default: zero-based",
    )
    parser.add_argument(
        "--timeout", type=parse_seconds, default=5.0, help="in seconds, default: 5"
    )


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aiomb", description="Read from, write to or simulate a Modbus TCP device."
    )
    commands = parser.add_subparsers(required=True, metavar="command")

    read = commands.add_parser("read", help="read values from a device")
    add_client_arguments(read, ["holding", "input", "coil", "discrete"])
    read.add_argument(
        "--type", choices=[*NUMBERS, "str", "bytes", "bits"], help="default: u16"
    )
    read.add_argument(
        "--count",
        type=parse_count,
        help="number of values, or of registers for str and bytes",
    )
    read.add_argument(
        "--watch", type=parse_seconds, metavar="SECONDS", help="repeat until stopped"
    )
    read.set_defaults(run=run_read)

    write = commands.add_parser("write", help="write values to a device")
    add_client_arguments(write, ["holding", "coil"])
    write.add_argument(
        "values", nargs="+", help="one or more values, bytes are hexadecimal"
    )
    write.add_argument(
        "--type", choices=[*NUMBERS, "str", "bytes"], help="default: u16"
    )
    write.add_argument(
        "--count",
        type=parse_count,
        help="number of registers for str, the rest is filled with null characters",
    )
    write.set_defaults(run=run_write)

    serve = commands.add_parser(
        "serve",
        help="run a server that stores values in memory",
        description="Run a server that stores coils and holding registers in memory,"
        " and logs all requests. Input registers contain their own address, and"
        " discrete inputs are on for odd addresses.",
    )
    serve.add_argument(
        "--host", default="127.0.0.1", help="use 0.0.0.0 to allow other computers"
    )
    serve.add_argument("--port", type=parse_int, default=5020, help="default: 5020")
    serve.set_defaults(run=run_serve)
    return parser


def check_arguments(
    args: argparse.Namespace, error: Callable[[str], Any]
) -> argparse.Namespace:
    """Refuse combinations of options that would otherwise be ignored."""
    if args.run is run_serve:
        return args
    if args.table in ("coil", "discrete") and (args.type or args.gain != 1):
        error("--type and --gain only apply to registers")
    args.type = args.type or "u16"
    if args.gain != 1 and args.type in ("str", "bytes", "bits"):
        error(f"--gain does not apply to {args.type}")
    if args.run is run_write and args.count and args.type != "str":
        error("--count only applies to str when writing")
    return args


def print_error(error: Exception, args: argparse.Namespace) -> None:
    message = str(error) or type(error).__name__
    if isinstance(error, TimeoutError):
        message = f"No response within {args.timeout:g} seconds"
    elif isinstance(error, EOFError):
        message = "The connection was closed"
    elif isinstance(error, struct.error | OverflowError):
        message = f"Value does not fit in {args.type}"
    print(f"Error: {message}", file=sys.stderr, flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = make_parser()
    args = check_arguments(parser.parse_args(argv), parser.error)
    try:
        asyncio.run(args.run(args))
    except KeyboardInterrupt:
        pass
    except (
        AIOMBResponseException,
        OSError,  # Includes a TimeoutError
        EOFError,
        ValueError,
        OverflowError,
        struct.error,
    ) as e:
        print_error(e, args)
        return 1
    return 0
