import asyncio
import subprocess
import sys

import pytest

from aiomb import AIOModbusDummy, AIOModbusServer
from aiomb.cli import format_float, main, parse_target


@pytest.fixture
async def server():
    async with asyncio.timeout(20), AIOModbusDummy(port=0) as server:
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
        (["write", "abc"], "invalid literal"),
        (["write", "--type=bytes", "012"], "hexadecimal"),
        (["write", "--type=bytes", "01"], "should be 2 bytes"),
        (["write", "--type=str", "a", "b"], "use quotes"),
        (["write", "--type=str", "--count=1", "abc"], "too long"),
        (["write", "--type=f32", "1e40"], "does not fit in f32"),
        (["write", "--table=coil", "2"], "Not a coil value"),
        (["read", "--count=126"], "quantity"),
    ],
)
async def test_errors(run, server, args, message):
    code, out, err = await run(args[0], 0, *args[1:])
    assert (code, out) == (1, "")
    assert err.startswith("Error: ") and message in err
    assert not server.registers and not server.coils


async def test_connection_errors(capsys):
    class SlowServer(AIOModbusServer):
        async def handle(self, request, uid):
            await asyncio.sleep(1)
            return request.dummy_response()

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
        assert "Client connected" in log
        assert "Unit 1: ReadInputRegisters(address=5, quantity=1) -> " in log
