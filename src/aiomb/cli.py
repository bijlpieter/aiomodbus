"""The command line interface, see `aiomb --help`."""

import argparse
import asyncio
import logging
import os
import re
import struct
import sys
from collections.abc import Callable, Sequence
from typing import Any

from aiomb.client import AIOModbusClient
from aiomb.exception import (
    AIOMBResponseException,
    IllegalDataAddressException,
    IllegalDataValueException,
    IllegalFunctionException,
    ModbusException,
)
from aiomb.functions import (
    MaskWriteRegister,
    ModbusRequest,
    ModbusResponse,
    ReadBitsResponse,
    ReadRegistersResponse,
    WriteMultipleCoils,
    WriteMultipleRegisters,
    WriteSingleCoil,
    WriteSingleRegister,
)
from aiomb.proxy import AIOModbusProxy
from aiomb.register import (
    Bytes,
    Coil,
    DiscreteInput,
    Location,
    Register,
    String,
    encode_raw,
)
from aiomb.server import AIOModbusDummy, AIOModbusServer
from aiomb.util import Order

logger = logging.getLogger(__name__)

INTEGERS = ["u16", "i16", "u32", "i32", "u64", "i64", "u8", "i8"]
FLOATS = ["f16", "f32", "f64"]
COMPLEX = ["c64", "c128"]
NUMBERS = INTEGERS + FLOATS + COMPLEX
SINGLE = ["u16", "i16", "f16"]  # Can be written with function code 6
BOOLS = {"1": True, "true": True, "on": True, "0": False, "false": False, "off": False}
ORDERS: dict[str, Order] = {"big": ">", "little": "<"}

ACTIONS = {
    1: "read coil",
    2: "read discrete",
    3: "read holding",
    4: "read input",
    5: "write coil",
    6: "write holding",
    15: "write coil",
    16: "write holding",
    22: "mask holding",
}
DIM, RED, YELLOW = "2", "31", "33"  # ANSI codes
MAX_LOGGED = 16
INVALID_REQUEST = (
    IllegalFunctionException,
    IllegalDataAddressException,
    IllegalDataValueException,
)


class LogFormatter(logging.Formatter):
    """Shows the time and the message, optionally with colors."""

    def __init__(self, color: bool) -> None:
        super().__init__("%(asctime)s.%(msecs)03d  %(message)s", "%H:%M:%S")
        self.color = color

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        if not self.color:
            return text
        color = getattr(record, "color", DIM)  # Dim for clients that come and go
        if record.levelno >= logging.WARNING:
            color = RED
        time, _, message = text.partition("  ")
        if color:
            message = f"\033[{color}m{message}\033[0m"
        return f"\033[{DIM}m{time}\033[0m  {message}"


def logged_values(message: ModbusRequest | ModbusResponse) -> list[int]:
    """The values of a request or response, registers are unsigned integers."""
    match message:
        case ReadBitsResponse():
            return [int(value) for value in message.values]
        case ReadRegistersResponse():
            return list(struct.unpack(f">{len(message.values) // 2}H", message.values))
        case WriteSingleCoil():
            return [int(message.value)]
        case WriteSingleRegister():
            return [message.to_int()]
        case WriteMultipleCoils() | WriteMultipleRegisters():
            return [int(value) for value in message.to_dict().values()]
    return []


def describe(
    request: ModbusRequest,
    uid: int,
    result: ModbusResponse | ModbusException,
    verbose: bool = False,
) -> str:
    """One line for the log, with the values that were read or written."""
    code = request.FUNCTION_CODE
    first, last = request.range()[0], request.range()[-1]
    addresses = str(first) if first == last else f"{first}-{last}"

    values = logged_values(request)
    if isinstance(result, ModbusResponse):
        values = values or logged_values(result)
    limit = len(values) if verbose else MAX_LOGGED
    outcome = " ".join(map(str, values[:limit]))
    if len(values) > limit:
        outcome += f" ... ({len(values) - limit} more)"
    if isinstance(request, MaskWriteRegister):
        outcome = f"and {request.and_mask:#06x} or {request.or_mask:#06x}"
    if isinstance(result, ModbusException):
        # Such as "illegal data address", without the name if the code is unknown
        name = type(result).__name__.removesuffix("Exception")
        name = re.sub(r"(?<!^)(?=[A-Z])", " ", name).lower()
        error = f"error {result.exception_code}"
        if type(result) is not ModbusException:
            error += f": {name}"
        outcome = f"{outcome} -> {error}" if outcome else error
    action = f"{ACTIONS[code]} ({code})"
    return f"Unit {uid:<3}  {action:<18}  {addresses:<11}  {outcome}"


class LogRequests(AIOModbusServer):
    """Logs all requests, with their values or error."""

    verbose = False

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        try:
            response = await super().handle(request, uid)
        except ModbusException as e:
            logger.info(describe(request, uid, e, self.verbose), extra={"color": RED})
            raise
        color = "" if request.FUNCTION_CODE <= 4 else YELLOW
        text = describe(request, uid, response, self.verbose)
        logger.info(text, extra={"color": color})
        return response


class LoggingServer(LogRequests, AIOModbusDummy):
    pass


class LoggingProxy(LogRequests, AIOModbusProxy):
    pass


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
        return cls(
            address=args.address,
            quantity=quantity,
            table=args.table,
            byteorder=ORDERS[args.byteorder],
        )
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
        byteorder=ORDERS[args.byteorder],
        wordorder=ORDERS[args.wordorder],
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
        succeeded = False
        while True:
            try:
                await read_once(client, args)
                succeeded = True
            except (AIOMBResponseException, OSError, EOFError) as e:
                if isinstance(e, INVALID_REQUEST) and not succeeded:
                    raise  # Will not work the next time either
                print_error(e, args)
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
        if args.single:
            await write_single(client, location, values)
        else:
            await client.write(location, values)


async def write_single(
    client: AIOModbusClient, location: Location, values: list[Any]
) -> None:
    """Write each value with a request of its own, using function code 5 or 6."""
    # Convert everything first, so that nothing is written if a value is invalid
    raw: list[Any] = [location.to_raw(value) for value in values]
    if isinstance(location, Coil):
        for address, value in enumerate(raw, start=location.address):
            await client.write_single_coil(address, value)
    elif isinstance(location, Register):
        data = [
            encode_raw(location, [value], client.byteorder, client.wordorder)
            for value in raw
        ]
        for address, value in enumerate(data, start=location.address):
            await client.write_single_register(address, value)


async def run_serve(args: argparse.Namespace) -> None:
    await serve(LoggingServer(host=args.host, port=args.port), args, "Serving")


async def run_proxy(args: argparse.Namespace) -> None:
    host, port = args.target
    handle_timeout = args.timeout + 10  # Leaves time to wait for other requests
    proxy = LoggingProxy(
        AIOModbusClient(
            host, port, timeout=args.timeout, max_concurrent=args.max_concurrent
        ),
        host=args.host,
        port=args.port,
        handle_timeout=handle_timeout,
        total_timeout=handle_timeout + 15,
    )
    await serve(proxy, args, f"Proxy for {host}:{port}")


def set_up_logging() -> None:
    handler = logging.StreamHandler()
    color = handler.stream.isatty() and not os.environ.get("NO_COLOR")
    if color and sys.platform == "win32":
        os.system("")  # Makes older Windows consoles understand colors
    handler.setFormatter(LogFormatter(color))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


async def serve(server: LogRequests, args: argparse.Namespace, name: str) -> None:
    set_up_logging()
    server.verbose = args.verbose
    async with server:
        print(f"{name} on {args.host}:{server.port}, stop with Ctrl+C", flush=True)
        await asyncio.Future()


def add_target_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "target", type=parse_target, help="host or host:port, the default port is 502"
    )
    parser.add_argument(
        "--timeout", type=parse_seconds, default=5.0, help="in seconds, default: 5"
    )


def add_server_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--host", default="127.0.0.1", help="use 0.0.0.0 to allow other computers"
    )
    parser.add_argument("--port", type=parse_int, default=5020, help="default: 5020")
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help=f"log all values of a request, instead of the first {MAX_LOGGED}",
    )


def add_client_arguments(parser: argparse.ArgumentParser, tables: list[str]) -> None:
    add_target_arguments(parser)
    parser.add_argument("address", type=parse_int, help="address of the first value")
    parser.add_argument(
        "--table", choices=tables, default="holding", help="default: %(default)s"
    )
    parser.add_argument(
        "--gain", type=float, default=1, help="stored values are divided by this"
    )
    parser.add_argument("--uid", type=parse_int, default=1, help="unit ID, default: 1")
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="log the bytes that are sent and received",
    )
    for name in ("byteorder", "wordorder"):
        parser.add_argument(
            f"--{name}", choices=[*ORDERS], default="big", help="default: big"
        )
    parser.add_argument(
        "--addressing",
        choices=["zero-based", "one-based", "prefix-convention"],
        default="zero-based",
        help="how addresses are numbered, default: zero-based",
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
    write.add_argument(
        "--single",
        action="store_true",
        help="use function code 6 or 5 with a request for each value, for devices that"
        " do not support 16 or 15",
    )
    write.set_defaults(run=run_write)

    serve = commands.add_parser(
        "serve",
        help="run a server that stores values in memory",
        description="Run a server that stores coils and holding registers in memory,"
        " and logs all requests. Input registers contain their own address, and"
        " discrete inputs are on for odd addresses.",
    )
    add_server_arguments(serve)
    serve.set_defaults(run=run_serve)

    proxy = commands.add_parser(
        "proxy",
        help="run a server that passes requests on to a device",
        description="Run a server that passes requests on to a device, and logs them.",
    )
    add_target_arguments(proxy)
    add_server_arguments(proxy)
    proxy.add_argument(
        "--max-concurrent",
        type=parse_count,
        default=1,
        metavar="COUNT",
        help="how many requests the device gets at the same time, default: 1",
    )
    proxy.set_defaults(run=run_proxy)
    return parser


def check_arguments(
    args: argparse.Namespace, error: Callable[[str], Any]
) -> argparse.Namespace:
    """Refuse combinations of options that would otherwise be ignored."""
    if args.run in (run_serve, run_proxy):
        return args
    if args.table in ("coil", "discrete") and (args.type or args.gain != 1):
        error("--type and --gain only apply to registers")
    args.type = args.type or "u16"
    if args.gain != 1 and args.type in ("str", "bytes", "bits"):
        error(f"--gain does not apply to {args.type}")
    if args.run is run_write and args.count and args.type != "str":
        error("--count only applies to str when writing")
    if args.run is run_write and args.single and args.type not in SINGLE:
        error(f"--single only applies to coils and to {', '.join(SINGLE)}")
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
    if args.verbose and args.run in (run_read, run_write):
        set_up_logging()
        logging.getLogger("aiomb.client").setLevel(logging.DEBUG)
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
