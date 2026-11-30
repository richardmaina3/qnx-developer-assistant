"""CI guards: context budget (estimated) and the no-shell rule."""

import ast
import asyncio
import json
from pathlib import Path

from mcp import Client

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx.replay import ReplayRunner
from qnx_dev_assistant.registry import discover
from qnx_dev_assistant.server.app import INSTRUCTIONS, build_server

SRC = Path(__file__).resolve().parents[2] / "src" / "qnx_dev_assistant"
CHARS_PER_TOKEN = 3.5  # conservative for JSON; replace with a measured count (backlog V14, V35)
PER_TOOL_TOKENS = 350
TOTAL_TOKENS = 3000


def tools_list_payload():
    server, _ = build_server({}, context=ToolContext(ReplayRunner({"calls": []}), environ={}, sdp_env={}))

    async def go():
        async with Client(server) as c:
            return (await c.list_tools()).tools

    return [t.model_dump(by_alias=True, exclude_none=True, mode="json") for t in asyncio.run(go())]


def test_each_tool_and_the_total_fit_the_estimated_token_budget():
    payload = tools_list_payload()
    sizes = {t["name"]: len(json.dumps(t, separators=(",", ":"))) / CHARS_PER_TOKEN for t in payload}
    for name, tokens in sizes.items():
        assert tokens <= PER_TOOL_TOKENS, f"{name} is about {tokens:.0f} tokens (limit {PER_TOOL_TOKENS})"
    assert sum(sizes.values()) + len(INSTRUCTIONS) / CHARS_PER_TOKEN <= TOTAL_TOKENS


def test_every_tool_documents_the_qnx_tooling_it_calls():
    for spec in discover():
        assert spec.qnx_tooling and spec.success_metric


# ---- security lint: no shell or direct subprocess outside the runner ----------
FORBIDDEN_CALLS = {"os.system", "os.popen", "asyncio.create_subprocess_shell", "subprocess.run", "subprocess.Popen",
                   "subprocess.call", "subprocess.check_call", "subprocess.check_output", "asyncio.create_subprocess_exec"}


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def lint(path):
    problems = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            name = dotted(node.func)
            if name in FORBIDDEN_CALLS and path.name != "runner.py":
                problems.append(f"{path.name}: {name}() outside the command runner")
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value:
                    problems.append(f"{path.name}: shell=True")
                if kw.arg == "allow_shell" and path.name != "sdp_env.py":
                    problems.append(f"{path.name}: allow_shell used outside sdp_env.py")
    return problems


def test_no_shell_or_direct_subprocess_outside_the_runner():
    problems = [p for f in SRC.rglob("*.py") for p in lint(f)]
    assert not problems, problems


def test_the_lint_catches_violations(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("import subprocess, os\nsubprocess.run(['x'], shell=True)\nos.system('x')\nrunner.run(['x'], allow_shell=True)\n")
    assert len(lint(bad)) == 4
