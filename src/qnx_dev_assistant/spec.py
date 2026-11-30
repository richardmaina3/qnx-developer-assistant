"""The tool spec: one per tool module. Registration, docs and CI checks all read it."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import IntEnum
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from mcp.types import ToolAnnotations

if TYPE_CHECKING:
    from .context import ToolContext

MAX_DESCRIPTION_CHARS = 400
_NAME = re.compile(r"^qnx_[a-z0-9_]{1,56}$")
_TOOLSET = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class SafetyClass(IntEnum):
    """What a tool may do. A configured maximum removes tools above it from the server."""

    OBSERVE = 0      # reads only
    BUILD = 1        # writes inside the workspace
    DEPLOY = 2       # changes the target
    DESTRUCTIVE = 3  # may lose data or stop the target


@dataclass(frozen=True)
class ToolSpec:
    name: str
    toolset: str
    description: str
    safety: SafetyClass
    factory: Callable[["ToolContext"], Callable[..., Awaitable[Any]]]
    qnx_tooling: tuple[str, ...]
    success_metric: str
    example_output: str = ""
    fixture: str = ""

    def __post_init__(self) -> None:
        if not _NAME.match(self.name):
            raise ValueError(f"tool name {self.name!r} must match {_NAME.pattern}")
        if not _TOOLSET.match(self.toolset):
            raise ValueError(f"toolset {self.toolset!r} must match {_TOOLSET.pattern}")
        if not self.description or len(self.description) > MAX_DESCRIPTION_CHARS:
            raise ValueError(f"{self.name}: description must be 1 to {MAX_DESCRIPTION_CHARS} characters")
        if not self.qnx_tooling:
            raise ValueError(f"{self.name}: name the real QNX tooling it calls (Evidence of QNX use)")
        if not self.success_metric.strip():
            raise ValueError(f"{self.name}: a success metric is required")

    def annotations(self) -> ToolAnnotations:
        """Every hint set explicitly: the spec defaults destructive and open-world to true."""
        return ToolAnnotations(
            read_only_hint=self.safety == SafetyClass.OBSERVE,
            destructive_hint=self.safety == SafetyClass.DESTRUCTIVE,
            idempotent_hint=self.safety <= SafetyClass.BUILD,
            open_world_hint=False,
        )

    def meta(self) -> dict[str, Any] | None:
        """Destructive tools ask for approval on every call in Claude Code."""
        if self.safety == SafetyClass.DESTRUCTIVE:
            return {"anthropic/requiresUserInteraction": True}
        return None
