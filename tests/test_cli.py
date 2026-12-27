import asyncio
import logging
import re
import subprocess
import sys

import pytest

from helpers import DictServer, generate_response

from aiomb import AIOModbusClient, AIOModbusServer
from aiomb.cli import (
    LogFormatter,
    describe,
    format_float,
    main,
    make_parser,
    parse_target,
    run_proxy,
    run_read,
)
from aiomb.exception import (
    GatewayPathUnavailableException,
    IllegalDataAddressException,
    ModbusException,
)
from aiomb.functions import (
    MaskWriteRegister,
    ReadCoils,
    ReadDiscreteInputs,
    ReadHoldingRegisters,
    ReadInputRegisters,
    WriteMultipleCoils,
    WriteMultipleRegisters,
    WriteSingleCoil,
    WriteSingleRegister,
)


@pytest.fixture
async def server():
    async with asyncio.timeout(20), DictServer(port=0) as server:
        yield server


@pytest.fixture
def run(server, capsys):
    """Run a command against the server, returns its exit code and output."""

    async def run(command: str, address: int, *args: str) -> tuple[int, str, str]:
        argv = [command, f"127.0.0.1:{server.port}", str(address), *args]
        code = await asyncio.to_thread(main, argv)
        return code, *capsys.readouterr()

    return run


@pytest.mark.parametrize(
    "options, values, registers, output",
    [
        ("", ["7"], [7], "0: 7\n"),
        ("", ["0x10", "2"], [16, 2], "0: 16\n1: 2\n"),
        ("--type i16", ["-5"], [0xFFFB], "0: -5\n"),
        ("--type i32 --gain 10", ["-1.5"], [0xFFFF, 0xFFF1], "0: -1.5\n"),
        ("--type f32", ["21.1", "2"], [0x41A8, 0xCCCD, 0x4000, 0], "0: 21.1\n2: 2.0\n"),
        ("--type u32 --wordorder little", ["1"], [1, 0], "0: 1\n"),
        ("--byteorder little", ["1"], [0x0100], "0: 1\n"),
        ("--type u8", ["1", "2"], [0x0102], "0: 1\n0: 2\n"),
        ("--type c64", ["1+2j"], [0x3F80, 0, 0x4000, 0], "0: (1+2j)\n"),
        ("--type bytes", ["01 02 ff 00"], [0x0102, 0xFF00], "0: 01 02 ff 00\n"),
        ("--type str", ["abc"], [0x6162, 0x6300], "0: abc\n"),
        ("--type str --byteorder little", ["abc"], [0x6261, 0x0063], "0: abc\n"),
        ("--type bytes --byteorder little", ["01 02"], [0x0201], "0: 01 02\n"),
    ],
)
async def test_write_and_read(run, server, options, values, registers, output):
    args = options.split()
    assert await run("write", 0, *args, *values) == (0, "", "")
    assert list(server.registers.values()) == registers
    count = len(registers) if "str" in args or "bytes" in args else len(values)
    assert await run("read", 0, *args, f"--count={count}") == (0, output, "")


async def test_other_tables(run, server):
    assert await run("write", 3, "--table=coil", "on", "0", "TRUE") == (0, "", "")
    assert server.coils == {3: True, 4: False, 5: True}
    code, out, _ = await run("read", 3, "--table=coil", "--count=3")
    assert (code, out) == (0, "3: True\n4: False\n5: True\n")
    assert (await run("read", 1, "--table=discrete"))[1] == "1: True\n"
    assert (await run("read", 7, "--table=input"))[1] == "7: 7\n"


async def test_write_single(run, monkeypatch):
    codes = []
    handle = DictServer.handle

    async def record(self, request, uid):
        codes.append((request.FUNCTION_CODE, request.address))
        return await handle(self, request, uid)

    monkeypatch.setattr(DictServer, "handle", record)
    assert await run("write", 5, "--single", "--gain=10", "1.5", "2") == (0, "", "")
    assert await run("write", 7, "--single", "--type=i16", "-1") == (0, "", "")
    assert await run("write", 8, "--single", "--byteorder=little", "1") == (0, "", "")
    assert await run("write", 1, "--single", "--table=coil", "1", "0") == (0, "", "")
    assert codes == [(6, 5), (6, 6), (6, 7), (6, 8), (5, 1), (5, 2)]
    assert (await run("read", 5, "--count=4"))[1] == "5: 15\n6: 20\n7: 65535\n8: 256\n"
    assert (await run("read", 1, "--table=coil"))[1] == "1: True\n"


async def test_defaults_bits_and_padding(run, server):
    server.registers[0] = 0b1001
    assert (await run("read", 0))[1] == "0: 9\n"
    assert (await run("read", 0, "--type=bits"))[1] == "0: 0000000000001001\n"
    assert (await run("read", 0, "--type=u8"))[1] == "0: 0\n0: 9\n"
    prefixed = "--addressing=prefix-convention"
    assert (await run("read", 40001, prefixed))[1] == "40001: 9\n"

    await run("write", 0, "--type=str", "--count=3", "a")
    assert list(server.registers.values()) == [0x6100, 0, 0]


@pytest.mark.parametrize(
    "args, message",
    [
        (["write", "70000"], "does not fit in u16"),
        (["write", "--single", "1", "70000"], "does not fit in u16"),
        (["write", "abc"], "invalid literal"),
        (["write", "--type=bytes", "012"], "hexadecimal"),
        (["write", "--type=bytes", "01"], "should be 2 bytes"),
        (["write", "--type=str", "a", "b"], "use quotes"),
        (["write", "--type=str", "--count=1", "abc"], "too long"),
        (["write", "--type=f32", "1e40"], "does not fit in f32"),
        (["write", "--table=coil", "2"], "Not a coil value"),
        (["read", "--count=126"], "Invalid quantity 126, should be 1 to 125"),
        (["read", "--count=126", "--watch=1"], "Invalid quantity 126"),
        (
            ["read", "--addressing=prefix-convention", "--table=input", "--watch=1"],
            "Address -30001 is out of range, should be 0 to 65535 (input registers"
            " start at 30001 with this addressing, so 0 is sent as -30001)",
        ),
    ],
)
async def test_errors(run, server, args, message):
    code, out, err = await run(args[0], 0, *args[1:])
    assert (code, out) == (1, "")
    assert err.startswith("Error: ") and message in err
    assert not server.registers and not server.coils


async def test_watch_continues_after_success(server, monkeypatch, capsys):
    """An error that only occurs later can be temporary."""
    count = 0

    async def handle(self, request, uid):
        nonlocal count
        count += 1
        if count == 2:
            raise IllegalDataAddressException(request.FUNCTION_CODE)
        return generate_response(request)

    monkeypatch.setattr(DictServer, "handle", handle)
    argv = ["read", f"127.0.0.1:{server.port}", "5", "--watch=0.01"]
    task = asyncio.create_task(
        run_read(make_parser().parse_args([*argv, "--type=u16"]))
    )
    while count < 4:
        await asyncio.sleep(0.01)
    assert not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    out, err = capsys.readouterr()
    assert out.startswith("5: 5\n5: 5\n")
    assert err.count("Error: IllegalDataAddress") == 1


async def test_connection_errors(capsys):
    class SlowServer(AIOModbusServer):
        async def handle(self, request, uid):
            await asyncio.sleep(1)
            return generate_response(request)

    async with SlowServer(port=0) as server:
        target = f"127.0.0.1:{server.port}"
        argv = ["read", target, "0", "--timeout=0.1"]
        assert await asyncio.to_thread(main, argv) == 1
        assert capsys.readouterr().err == "Error: No response within 0.1 seconds\n"
    assert await asyncio.to_thread(main, ["read", target, "0"]) == 1
    assert capsys.readouterr().err.startswith("Error: ")


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["read", "host"],
        ["read", "host:x", "0"],
        ["read", "host", "x"],
        ["read", "host", "0", "--count=0"],
        ["read", "host", "0", "--watch=0"],
        ["read", "host", "0", "--table=coil", "--type=u16"],
        ["read", "host", "0", "--type=str", "--gain=10"],
        ["write", "host", "0"],
        ["write", "host", "0", "1", "--table=input"],
        ["write", "host", "0", "1", "--count=2"],
        ["write", "host", "0", "1", "--single", "--type=u32"],
        ["proxy"],
        ["proxy", "host", "--max-concurrent=0"],
    ],
)
def test_usage_errors(argv, capsys):
    with pytest.raises(SystemExit) as info:
        main(argv)
    assert info.value.code == 2
    assert "usage: aiomb" in capsys.readouterr().err


def test_parse_target():
    assert parse_target("device") == ("device", 502)
    assert parse_target("10.0.0.1:5020") == ("10.0.0.1", 5020)
    assert parse_target("::1") == ("::1", 502)
    assert parse_target("[::1]") == ("::1", 502)
    assert parse_target("[::1]:5020") == ("::1", 5020)


def test_format_float():
    for value in ("21.1", "1200.0", "16777216.0", "0.0", "-1.5e-10", "nan", "inf"):
        stored = float(value)
        assert format_float(stored, ">f") == value
    assert format_float(65504.0, ">e") == "65504.0"


async def test_serve_command(caplog, capsys):
    caplog.set_level("INFO", logger="aiomb.cli")
    args = make_parser().parse_args(["serve", "--port=0"])
    task = asyncio.create_task(args.run(args))
    try:
        async with asyncio.timeout(10):
            while not (line := capsys.readouterr().out):
                await asyncio.sleep(0.01)
            assert line.startswith("Serving on 127.0.0.1:")
            port = int(line.split(":")[-1].split(",")[0])
            async with AIOModbusClient("127.0.0.1", port) as client:
                assert await client.read_u16(7, table="input") == 7
                await client.write_u16(3, 8)
                assert await client.read_u16(3) == 8
        assert "read input (4)      7            7" in caplog.text
        assert "write holding (16)  3            8" in caplog.text
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_proxy_command(server, caplog, capsys):
    caplog.set_level("INFO", logger="aiomb.cli")
    server.registers[0] = 7
    argv = ["proxy", f"127.0.0.1:{server.port}", "--port=0", "--timeout=20"]
    args = make_parser().parse_args(argv)
    task = asyncio.create_task(run_proxy(args))
    try:
        while not (line := capsys.readouterr().out):
            await asyncio.sleep(0.01)
        assert line.startswith(f"Proxy for 127.0.0.1:{server.port} on 127.0.0.1:")
        port = int(line.split(":")[-1].split(",")[0])
        async with AIOModbusClient("127.0.0.1", port) as client:
            assert await client.read_u16(0, uid=3) == 7
            assert "Unit 3    read holding (3)    0            7" in caplog.text
            await server.close()
            with pytest.raises(GatewayPathUnavailableException):
                await client.read_u16(1)
            assert "1            error 10: gateway path unavailable" in caplog.text
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.parametrize(
    "request_, result, text",
    [
        (ReadCoils(3, 2), [True, False], "read coil (1)       3-4          1 0"),
        (ReadHoldingRegisters(0, 1), b"\1\0", "read holding (3)    0            256"),
        (WriteSingleCoil(3, True), None, "write coil (5)      3            1"),
        (WriteSingleRegister(3, b"\0\7"), None, "write holding (6)   3            7"),
        (
            WriteMultipleCoils(3, [True] * 2),
            None,
            "write coil (15)     3-4          1 1",
        ),
        (
            WriteMultipleRegisters(65534, b"\0\1\0\2"),
            IllegalDataAddressException(16),
            "write holding (16)  65534-65535  1 2 -> error 2: illegal data address",
        ),
        (
            MaskWriteRegister(3, 0xFF77, 8),
            None,
            "mask holding (22)   3            and 0xff77 or 0x0008",
        ),
        (
            MaskWriteRegister(3, 0, 0),
            IllegalDataAddressException(22),
            "mask holding (22)   3            and 0x0000 or 0x0000"
            " -> error 2: illegal data address",
        ),
        (
            ReadDiscreteInputs(0, 1),
            ModbusException(2, exception_code=99),
            "read discrete (2)   0            error 99",
        ),
    ],
)
def test_describe(request_, result, text):
    if result is None:
        result = request_.expected_response()
    elif not isinstance(result, ModbusException):
        result = request_.make_response(result)
    assert describe(request_, 1, result) == f"Unit 1    {text}"


def test_describe_many_values():
    request = ReadInputRegisters(0, 20)
    response = generate_response(request)
    assert describe(request, 1, response).endswith(" 14 15 ... (4 more)")
    assert describe(request, 1, response, verbose=True).endswith(" 17 18 19")


def test_log_colors():
    def log(level: int, **extra: str) -> str:
        record = logging.LogRecord("aiomb", level, "", 0, "text", None, None)
        record.__dict__.update(extra)
        return LogFormatter(color=True).format(record).partition("  ")[2]

    assert log(logging.INFO) == "\033[2mtext\033[0m"
    assert log(logging.INFO, color="") == "text"
    assert log(logging.INFO, color="33") == "\033[33mtext\033[0m"
    assert log(logging.WARNING) == "\033[31mtext\033[0m"


async def test_serve_and_watch():
    """As separate processes, just like they are used."""

    async def start(*args: str) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            *(sys.executable, "-m", "aiomb", *args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    async def stop(process: asyncio.subprocess.Process) -> str:
        process.kill()
        return (await process.communicate())[1].decode()

    async with asyncio.timeout(20):
        server = await start("serve", "--port=0")
        assert server.stdout is not None
        line = (await server.stdout.readline()).decode()
        assert line.startswith("Serving on 127.0.0.1:")
        target = line.split()[2].rstrip(",")

        watch = await start("read", target, "5", "--table=input", "--watch=0.05")
        assert watch.stdout is not None
        for _ in range(3):
            assert (await watch.stdout.readline()).strip() == b"5: 5"
        assert await stop(watch) == ""

        log = await stop(server)
        assert re.search(r"^[\d:.]{12}  Client 127.0.0.1:\d+ connected", log)
        assert "Unit 1    read input (4)      5            5" in log
        assert "\033" not in log  # No colors, as this is not a terminal
