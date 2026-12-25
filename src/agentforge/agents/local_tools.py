"""Tools that run inside the container. The container is the boundary, not this code."""

import asyncio
import contextlib
import json
import os
import signal
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from agentforge.providers.base import ToolSpec

READ_CHUNK = 8192


def _spec(name: str, description: str, **fields: str) -> ToolSpec:
    properties = {f: {"type": "string", "description": d} for f, d in fields.items()}
    schema = {"type": "object", "properties": properties, "required": list(fields)}
    return ToolSpec(name=name, description=description, parameters=schema)


READ = _spec("read_file", "Read a text file.", path="path relative to the folder root")
LIST = ToolSpec(
    name="list_files",
    description="List all files you can see.",
    parameters={"type": "object", "properties": {}},
)
WRITE = _spec(
    "write_file",
    "Create or replace a text file.",
    path="path relative to the folder root",
    content="the complete new content",
)
SHELL = _spec(
    "shell",
    "Run a shell command in the folder root. Returns the exit code and the output.",
    command="the command",
)


class LocalTools:
    def __init__(
        self, work: Path, toolsets: list[str], *, can_write: bool, seconds: float, max_output: int
    ) -> None:
        self._work = work.resolve()
        self._seconds = seconds
        self._max_output = max_output
        self._tools: dict[str, tuple[ToolSpec, Callable[..., Awaitable[str]]]] = {}

        if "files" in toolsets:
            self._add(READ, self.read_file)
            self._add(LIST, self.list_files)

            if can_write:
                self._add(WRITE, self.write_file)

        if "shell" in toolsets:
            self._add(SHELL, self.shell)

    def specs(self) -> list[ToolSpec]:
        return [spec for spec, _ in self._tools.values()]

    def has(self, name: str) -> bool:
        return name in self._tools

    async def call(self, name: str, arguments: dict[str, Any]) -> str:
        try:
            return self._cut(await self._tools[name][1](**arguments))
        except (OSError, TypeError, ValueError) as error:
            return f"error: {error}"

    async def read_file(self, path: str) -> str:
        return self._inside(path).read_text(encoding="utf-8", errors="replace")

    async def list_files(self) -> str:
        found = (p for p in self._work.rglob("*") if p.is_file() or p.is_symlink())
        return "\n".join(sorted(p.relative_to(self._work).as_posix() for p in found))

    async def write_file(self, path: str, content: str) -> str:
        target = self._inside(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")
        return "written"

    async def shell(self, command: str) -> str:
        process = await asyncio.create_subprocess_shell(
            command,
            cwd=self._work,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        assert process.stdout is not None  # it is a pipe
        output = bytearray()

        try:
            async with asyncio.timeout(self._seconds):
                while chunk := await process.stdout.read(READ_CHUNK):
                    if len(output) <= self._max_output:
                        output += chunk

                await process.wait()
        except TimeoutError:
            return f"stopped after {self._seconds:.0f} s\n{output.decode(errors='replace')}"
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)

        return f"exit code {process.returncode}\n{output.decode(errors='replace')}"

    def _add(self, spec: ToolSpec, run: Callable[..., Awaitable[str]]) -> None:
        self._tools[spec.name] = (spec, run)

    def _inside(self, path: str) -> Path:
        target = (self._work / path).resolve()

        if not target.is_relative_to(self._work):
            raise ValueError(f"{path!r} is outside the folder")

        return target

    def _cut(self, text: str) -> str:
        return cut(text, self._max_output)


def cut(text: str, limit: int) -> str:
    data = text.encode()

    if len(data) <= limit:
        return text

    return data[:limit].decode(errors="ignore") + f"\n[cut after {limit} of {len(data)} bytes]"


def parse_arguments(text: str) -> dict[str, Any]:
    arguments = json.loads(text)

    if not isinstance(arguments, dict):
        raise ValueError("the arguments must be a JSON object")

    return arguments
