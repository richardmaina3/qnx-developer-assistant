"""What a tool receives: the runner, the target alias, the workspace and the SDP environment."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Mapping

from .qnx.docs import DocsIndex
from .qnx.runner import Runner
from .qnx.sdp_env import capture_sdp_env, sdp_root
from .qnx.ssh import target_alias, target_aliases


class ToolContext:
    def __init__(
        self,
        runner: Runner,
        environ: Mapping[str, str] | None = None,
        workspace: Path | None = None,
        config_error: str | None = None,
        valid: Mapping[str, tuple[str, ...]] | None = None,
        sdp_env: dict[str, str] | None = None,
    ) -> None:
        self.runner = runner
        self.environ = dict(os.environ if environ is None else environ)
        self.workspace = (workspace or Path(self.environ.get("QNX_WORKSPACE", os.getcwd()))).resolve()
        self.config_error = config_error
        self.valid = dict(valid or {})
        self._sdp_env = sdp_env
        self._deploy_lock: asyncio.Lock | None = None
        self.runs: dict[str, float] = {}       # architecture -> time.monotonic() when qnx_run last started a program there: where qnx_logs' window begins
        self._docs: dict[Path, DocsIndex] = {}  # the documentation search index of each help folder, built in memory when first wanted
        self.last_arch: str | None = None      # the architecture of the last program qnx_run started: what the other tools look at by default

    def docs_index(self, root: Path) -> DocsIndex:
        """The (possibly still unbuilt) documentation index for a help folder: one per server process, never written to disk."""
        if root not in self._docs:
            self._docs[root] = DocsIndex(root)
        return self._docs[root]

    @property
    def deploy_lock(self) -> asyncio.Lock:
        """One deploy or run at a time on the single target (two at once would race over the same files)."""
        if self._deploy_lock is None:
            self._deploy_lock = asyncio.Lock()
        return self._deploy_lock

    @property
    def alias(self) -> str:
        """The x86_64 target (the one every user has)."""
        return target_alias(self.environ)

    def alias_for(self, arch: str) -> str | None:
        """The ssh alias of the target for an architecture, or None when that target is not set up."""
        return target_aliases(self.environ).get(arch)

    @property
    def has_aarch64(self) -> bool:
        return "aarch64le" in target_aliases(self.environ)

    def note_run(self, arch: str, when: float) -> None:
        """Remember that qnx_run started a program on this architecture's target (when = time.monotonic())."""
        self.runs[arch] = when
        self.last_arch = arch

    def target_for(self, arch: str | None) -> tuple[str, str] | str:
        """(architecture, alias) of the target a tool should look at, or a message when it cannot.

        An architecture the caller names must be set up. Without one: the architecture of the last program run,
        else x86_64."""
        wanted = arch or self.last_arch or "x86_64"
        alias = self.alias_for(wanted)
        if alias is None:
            return (f"no {wanted} target is set up: set QNX_TARGET_ALIAS_AARCH64 to its ssh alias in your MCP client's server entry "
                    "(see docs/guides/aarch64-target.md)")
        return wanted, alias

    async def sdp_env(self) -> dict[str, str]:
        """The captured SDP environment, loaded once and reused."""
        if self._sdp_env is None:
            self._sdp_env = await capture_sdp_env(self.runner, sdp_root(self.environ))
        return self._sdp_env
