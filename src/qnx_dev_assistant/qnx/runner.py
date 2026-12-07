"""The single command runner.

Every external process the server starts goes through here. Rules enforced:
- argument lists only, never a shell string (``shell=False``);
- shells and batch files are refused unless the caller passes ``allow_shell=True``
  (only the SDP environment capture does, with a validated, configured path);
- a timeout and a hard output cap on every call;
- on timeout, cancellation or error the whole process tree is killed.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Mapping, Protocol, Sequence

DEFAULT_MAX_OUTPUT = 256 * 1024
_CHUNK = 64 * 1024
_SHELL_NAMES = frozenset({
    "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
    "bash", "bash.exe", "sh", "sh.exe", "dash", "zsh", "fish", "wsl", "wsl.exe",
})
_BATCH_SUFFIXES = frozenset({".bat", ".cmd"})


class RunnerError(Exception):
    """The command could not be run (as opposed to running and failing)."""


class ShellRefused(RunnerError):
    """A shell or batch file was requested without explicit permission."""


@dataclass(frozen=True)
class RunResult:
    argv: tuple[str, ...]
    returncode: int | None
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False
    truncated: bool = False
    saved_bytes: int = 0   # with stdout_file: how many bytes of stdout were written to the file (stdout itself is then empty)

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


class Runner(Protocol):
    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str | os.PathLike[str] | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 60.0,
        stdin: bytes | None = None,
        max_output: int = DEFAULT_MAX_OUTPUT,
        allow_shell: bool = False,
        stdout_file: str | os.PathLike[str] | None = None,
    ) -> RunResult: ...


def check_argv(argv: Sequence[str], allow_shell: bool = False) -> tuple[str, ...]:
    """Validate an argument list; return it as a tuple."""
    if isinstance(argv, (str, bytes)) or not argv:
        raise RunnerError("argv must be a non-empty list of strings, not a command string")
    items = tuple(argv)
    for a in items:
        if not isinstance(a, str):
            raise RunnerError("every argument must be a string")
        if "\x00" in a:
            raise RunnerError("arguments must not contain NUL bytes")
    exe = PureWindowsPath(items[0].replace("/", "\\")).name.lower()
    if not allow_shell:
        if exe in _SHELL_NAMES:
            raise ShellRefused(f"refusing to run a shell: {exe}")
        if PureWindowsPath(exe).suffix in _BATCH_SUFFIXES:
            raise ShellRefused(f"refusing to run a batch file: {exe}")
    return items


def kill_process_tree(pid: int) -> None:
    """Kill a process and all its descendants (best effort, never raises)."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass


class _Capture:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.data = bytearray()
        self.truncated = False

    def add(self, chunk: bytes) -> None:
        room = self.limit - len(self.data)
        if room > 0:
            self.data += chunk[:room]
        if len(chunk) > room:
            self.truncated = True

    def text(self) -> str:
        return self.data.decode("utf-8", errors="replace")


class _FileCapture:
    """Like _Capture, but writes the bytes to a file (binary-safe) and keeps only a count: for output that is a file."""

    def __init__(self, limit: int, handle: "object") -> None:
        self.limit = limit
        self.handle = handle
        self.saved = 0
        self.truncated = False

    def add(self, chunk: bytes) -> None:
        room = self.limit - self.saved
        if room > 0:
            self.handle.write(chunk[:room])  # type: ignore[attr-defined]
            self.saved += min(len(chunk), room)
        if len(chunk) > room:
            self.truncated = True

    def text(self) -> str:
        return ""


async def _drain(stream: asyncio.StreamReader | None, cap: _Capture) -> None:
    if stream is None:
        return
    while True:
        chunk = await stream.read(_CHUNK)
        if not chunk:
            return
        cap.add(chunk)


class CommandRunner:
    """Runs real processes. See the module docstring for the rules."""

    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str | os.PathLike[str] | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 60.0,
        stdin: bytes | None = None,
        max_output: int = DEFAULT_MAX_OUTPUT,
        allow_shell: bool = False,
        stdout_file: str | os.PathLike[str] | None = None,
    ) -> RunResult:
        items = check_argv(argv, allow_shell)
        sink = None if stdout_file is None else open(stdout_file, "wb")   # the caller names a file it owns; stdout goes there
        try:
            return await self._run(items, cwd, env, timeout, stdin, max_output, sink)
        finally:
            if sink is not None:
                sink.close()

    async def _run(self, items: tuple[str, ...], cwd: str | os.PathLike[str] | None, env: Mapping[str, str] | None,
                   timeout: float, stdin: bytes | None, max_output: int, sink: "object | None") -> RunResult:
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            kwargs["start_new_session"] = True
        started = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_exec(
                *items,
                stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=None if cwd is None else str(Path(cwd)),
                env=None if env is None else dict(env),
                **kwargs,
            )
        except FileNotFoundError as exc:
            raise RunnerError(f"executable not found: {items[0]}") from exc
        except OSError as exc:
            raise RunnerError(f"could not start {items[0]}: {exc.strerror or exc}") from exc

        out = _Capture(max_output) if sink is None else _FileCapture(max_output, sink)
        err = _Capture(max_output)
        readers = [asyncio.create_task(_drain(proc.stdout, out)), asyncio.create_task(_drain(proc.stderr, err))]
        timed_out = False
        try:
            if stdin is not None and proc.stdin is not None:
                try:
                    proc.stdin.write(stdin)
                    await proc.stdin.drain()
                    proc.stdin.close()
                except (BrokenPipeError, ConnectionResetError):
                    pass
            try:
                await asyncio.wait_for(proc.wait(), timeout)
            except asyncio.TimeoutError:
                timed_out = True
                kill_process_tree(proc.pid)
                await proc.wait()
            # Pipes normally close with the process; a surviving grandchild could hold them open.
            await asyncio.wait(readers, timeout=5)
        finally:
            if proc.returncode is None:
                kill_process_tree(proc.pid)
                try:
                    await asyncio.wait_for(proc.wait(), 5)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    pass
            for task in readers:
                if not task.done():
                    task.cancel()
            # Finish the reader tasks so the pipes and the process transport close cleanly.
            await asyncio.gather(*readers, return_exceptions=True)
        return RunResult(
            argv=items,
            returncode=proc.returncode,
            stdout=out.text(),
            stderr=err.text(),
            duration_s=round(time.monotonic() - started, 3),
            timed_out=timed_out,
            truncated=out.truncated or err.truncated,
            saved_bytes=out.saved if isinstance(out, _FileCapture) else 0,
        )
