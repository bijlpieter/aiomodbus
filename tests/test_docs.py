"""
Runs the Python examples in the README and documentation, against a server in memory.

These comments at the end of a statement are checked:
- `#> text`: a call to `print` that prints exactly this. If it prints several lines,
  these are on the lines below the statement.
- `# raises SomeError`: the statement raises this exception.
"""

import ast
import asyncio
import inspect
import re
import socket
import struct
from pathlib import Path
from typing import Any

import pytest

from aiomb import AIOModbusClient, AIOModbusDummy
from aiomb.functions import ReadInputRegisters

DOCS = Path(__file__).parent.parent / "docs"
PAGES = [
    DOCS.parent / "README.md",
    DOCS / "index.md",
    DOCS / "overview.md",
    *sorted(set(DOCS.glob("guide/*.md")) - {DOCS / "guide" / "cli.md"}),
]


class Boiler(AIOModbusDummy):
    """The device in the overview, with its energy and model as input registers."""

    INPUTS = struct.pack(">f8s", 1234.5, b"B-200")

    async def handle(self, request, uid):
        if isinstance(request, ReadInputRegisters):
            start, stop = 2 * request.address, 2 * (request.address + request.quantity)
            assert stop <= len(self.INPUTS)
            return request.make_response(values=self.INPUTS[start:stop])
        return await super().handle(request, uid)


def get_free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def get_statements(source: str) -> list[tuple[ast.stmt, str]]:
    """The statements of an example, with the comments that directly follow each."""
    lines = source.encode().splitlines()
    statements = []
    for node in ast.parse(source).body:
        assert node.end_lineno is not None
        rest = lines[node.end_lineno - 1][node.end_col_offset :]
        comments = [rest.decode().strip()]
        for line in lines[node.end_lineno :]:
            if not line.strip().startswith(b"#>"):
                break
            comments.append(line.decode().strip())
        statements.append((node, "\n".join(comments)))
    return statements


async def run_statement(node: ast.stmt, namespace: dict[str, Any]) -> None:
    flags = ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
    code = compile(ast.Module([node], []), "<docs>", "exec", flags=flags)
    result = eval(code, namespace)
    if inspect.iscoroutine(result):
        await result


async def run_example(source: str, namespace: dict[str, Any]) -> None:
    printed: list[str] = []
    namespace["print"] = lambda *values: printed.append(" ".join(map(str, values)))
    for node, comment in get_statements(source):
        printed.clear()
        if match := re.match(r"# raises ([\w.]+)", comment):
            with pytest.raises(Exception) as info:
                await run_statement(node, namespace)
            assert info.type.__name__ == match[1].split(".")[-1], ast.unparse(node)
            continue
        await run_statement(node, namespace)
        # The print can be inside of another statement, such as a try
        if expected := re.findall(r"#> (.*)", comment):
            assert printed == expected, ast.unparse(node)


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.stem)
async def test_examples(page: Path):
    examples = re.findall(r"```py\n(.*?)```", page.read_text(encoding="utf-8"), re.S)
    assert examples

    server = Boiler if page.stem == "overview" else AIOModbusDummy
    port = get_free_port()
    namespace: dict[str, Any] = {"__name__": "docs", "asyncio": asyncio}
    for source in examples:
        source = source.replace("port=5020", f"port={port}")
        if re.search(r"^asyncio\.run\(", source, re.M):
            # A complete program, that runs its own server
            await asyncio.to_thread(exec, source, {"__name__": "docs"})

    async with (
        asyncio.timeout(10),
        server(port=port),
        AIOModbusClient("127.0.0.1", port) as client,
    ):
        for source in examples:
            source = source.replace("port=5020", f"port={port}")
            if re.search(r"^asyncio\.run\(", source, re.M):
                continue
            namespace["client"] = client
            await run_example(source, namespace)
            if namespace["client"] is not client:  # The example made its own
                await namespace["client"].close()
