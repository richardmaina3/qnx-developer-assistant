"""Constrained parameter types and path confinement.

Tool authors choose these types for their parameters, so the checks come for free.
The server enforces them itself: a client may not validate.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")]
Arch = Literal["x86_64", "aarch64le"]
MAX_RUN_SECONDS = 120  # the most any program may run on the target, whatever the settings say
TimeoutSeconds = Annotated[int, Field(ge=1, le=MAX_RUN_SECONDS)]
TargetFile = Annotated[str, StringConstraints(pattern=r"^/tmp/[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
ProgramArg = Annotated[str, StringConstraints(max_length=200, pattern=r"^[A-Za-z0-9_@%+=:,./-]*$")]
ProgramArgs = Annotated[list[ProgramArg], Field(max_length=8)]

_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_MAX_PATH = 1024


class PathRejected(ValueError):
    """The path is not allowed. The message says why and what to use instead."""


def confine_path(root: str | os.PathLike[str], candidate: str | os.PathLike[str]) -> Path:
    """Resolve ``candidate`` and require that it stays inside ``root``.

    Relative candidates are taken relative to ``root``. Rejects NUL bytes, UNC and device
    paths, alternate data streams, reserved device names, traversal and links that leave
    the root (the path is fully resolved before the check).
    """
    text = os.fspath(candidate)
    if not text or len(text) > _MAX_PATH or "\x00" in text:
        raise PathRejected("path is empty, too long or contains a NUL byte")
    if os.name != "nt" and re.match(r"^[A-Za-z]:[\\/]", text):
        raise PathRejected("Windows drive paths are not valid on this system; use a path inside the workspace")
    norm = text.replace("/", "\\")
    if norm.startswith("\\\\") or norm.lower().startswith(("\\\\?\\", "\\\\.\\")):
        raise PathRejected("UNC and device paths are not allowed; use a path inside the workspace")
    rest = norm[2:] if re.match(r"^[A-Za-z]:", norm) else norm
    if ":" in rest:
        raise PathRejected("alternate data streams and stray ':' are not allowed in paths")
    for part in re.split(r"[\\]+", rest):
        stem = part.split(".")[0].strip().lower()
        if stem in _RESERVED:
            raise PathRejected(f"'{part}' is a reserved device name")
    base = Path(root).resolve(strict=True)
    path = Path(text)
    resolved = (path if path.is_absolute() else base / path).resolve(strict=False)
    if os.path.normcase(str(resolved)) != os.path.normcase(str(base)) and not _inside(resolved, base):
        raise PathRejected(f"path must stay inside the workspace root {base}")
    return resolved


def _inside(path: Path, base: Path) -> bool:
    p, b = os.path.normcase(str(path)), os.path.normcase(str(base))
    return p.startswith(b.rstrip("\\/") + os.sep)
