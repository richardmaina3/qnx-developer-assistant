"""What a tool receives: the runner, the target alias, the workspace and the SDP environment."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Mapping

from .qnx.runner import Runner
from .qnx.sdp_env import capture_sdp_env, sdp_root
from .qnx.ssh import target_alias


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
        self.run_started: float | None = None  # time.monotonic() when qnx_run last started a program: where qnx_logs' window begins

    @property
    def deploy_lock(self) -> asyncio.Lock:
        """One deploy or run at a time on the single target (two at once would race over the same files)."""
        if self._deploy_lock is None:
            self._deploy_lock = asyncio.Lock()
        return self._deploy_lock

    @property
    def alias(self) -> str:
        return target_alias(self.environ)

    async def sdp_env(self) -> dict[str, str]:
        """The captured SDP environment, loaded once and reused."""
        if self._sdp_env is None:
            self._sdp_env = await capture_sdp_env(self.runner, sdp_root(self.environ))
        return self._sdp_env
