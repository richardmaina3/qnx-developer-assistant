import asyncio
import json
import os
import sys

import pytest
from mcp import Client, StdioServerParameters

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx.replay import ReplayRunner
from qnx_dev_assistant.qnx.ssh import ssh_argv
from qnx_dev_assistant.server.app import INSTRUCTIONS, build_server
from qnx_dev_assistant.tools.core import doctor

ECHO = ssh_argv("qnx-qemu", "echo ok", "INFO")
SDP_ENV = {"PATH": "x", "QNX_TARGET": "t"}


def result_data(result):
    if getattr(result, "structured_content", None):
        return result.structured_content
    return json.loads(result.content[0].text)


@pytest.fixture(autouse=True)
def fake_tools_on_path(monkeypatch):
    monkeypatch.setattr(doctor, "find_tool", lambda env, name: f"/sdp/{name}")


# ---- server over the in-memory transport -----------------------------------
def make_server(env=None):
    runner = ReplayRunner({"calls": [
        {"argv": ECHO, "returncode": 0, "stdout": "ok\n"},
        {"argv": ssh_argv("qnx-qemu", "uname -a"), "returncode": 0, "stdout": "QNX host 8.0.0 2024/01/01 x86pc x86_64\n"},
        {"argv": ssh_argv("qnx-qemu", "slog2info"), "returncode": 0, "stdout": ""},
    ]})
    return build_server(env or {}, context=ToolContext(runner, environ=env or {}, sdp_env=SDP_ENV))


def test_server_lists_the_tools_with_explicit_annotations_and_instructions():
    server, registry = make_server()
    assert not registry.degraded

    async def go():
        async with Client(server) as c:
            tools = (await c.list_tools()).tools
            return c.instructions, tools, result_data(await c.call_tool("qnx_doctor", {}))

    instructions, tools, data = asyncio.run(go())
    assert instructions == INSTRUCTIONS and len(INSTRUCTIONS) < 2000
    assert [t.name for t in tools] == ["qnx_build", "qnx_docs", "qnx_doctor", "qnx_logs", "qnx_new_project", "qnx_processes", "qnx_run"]
    by_name = {t.name: t.annotations for t in tools}
    assert by_name["qnx_processes"].read_only_hint is True  # it only reads the target's process list
    assert by_name["qnx_docs"].read_only_hint is True and by_name["qnx_docs"].destructive_hint is False  # it only reads the SDP's documentation
    run_hints = by_name["qnx_run"]  # copies a program to the target and runs it: changes the target, but destroys nothing
    assert run_hints.read_only_hint is False and run_hints.destructive_hint is False and run_hints.open_world_hint is False
    doctor_hints, build_hints = by_name["qnx_doctor"], by_name["qnx_build"]
    assert doctor_hints.read_only_hint is True and doctor_hints.destructive_hint is False and doctor_hints.open_world_hint is False
    assert build_hints.read_only_hint is False and build_hints.destructive_hint is False and build_hints.open_world_hint is False
    assert data["status"] == "ok"


def test_a_result_is_one_compact_json_text_block_and_nothing_else():
    server, _ = make_server()

    async def go():
        async with Client(server) as c:
            return await c.call_tool("qnx_doctor", {})

    result = asyncio.run(go())
    (block,) = result.content
    assert not getattr(result, "structured_content", None)  # sent once, not twice
    data = json.loads(block.text)
    assert block.text == json.dumps(data, separators=(",", ":"), ensure_ascii=False)  # no indent, no spaces
    assert "\n" not in block.text and data["status"] == "ok"


def test_compact_keeps_non_ascii_text_as_it_is_and_the_tool_signature():
    import inspect

    from qnx_dev_assistant.server.app import compact

    async def tool(project: str = ".", clean: bool = False) -> dict:
        return {"message": "’quoted’ and ü", "n": [1, 2]}

    wrapped = compact(tool)
    assert asyncio.run(wrapped()) == '{"message":"’quoted’ and ü","n":[1,2]}'
    assert inspect.signature(wrapped) == inspect.signature(tool)


def test_server_degrades_to_the_doctor_on_a_bad_setting():
    server, registry = make_server({"QNX_TOOLSETS": "bogus"})
    assert registry.degraded

    async def go():
        async with Client(server) as c:
            return [t.name for t in (await c.list_tools()).tools], result_data(await c.call_tool("qnx_doctor", {}))

    names, data = asyncio.run(go())
    assert names == ["qnx_doctor"]
    config = next(p for p in data["problems"] if p["check"] == "config")
    assert "bogus" in config["problem"] and "core" in config["valid"]["toolsets"]


# ---- the real stdio server ---------------------------------------------------
def stdio_params(extra_env=None):
    env = {"QNX_TARGET_ALIAS": "qnx-qemu"}
    env.update(extra_env or {})
    return StdioServerParameters(command=sys.executable, args=["-m", "qnx_dev_assistant"], env=env)


def test_real_stdio_server_lists_tools_and_keeps_stdout_clean():
    async def go():
        async with Client(stdio_params()) as c:
            return [t.name for t in (await c.list_tools()).tools]

    assert asyncio.run(go()) == ["qnx_build", "qnx_docs", "qnx_doctor", "qnx_logs", "qnx_new_project", "qnx_processes", "qnx_run"]


def test_real_stdio_server_in_degraded_mode_still_connects():
    async def go():
        async with Client(stdio_params({"QNX_TOOLSETS": "bogus"})) as c:
            return [t.name for t in (await c.list_tools()).tools]

    assert asyncio.run(go()) == ["qnx_doctor"]


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get("QNX_RUN_INTEGRATION") != "1", reason="set QNX_RUN_INTEGRATION=1 with a running target")
def test_real_doctor_against_the_live_target():
    async def go():
        async with Client(stdio_params()) as c:
            return result_data(await c.call_tool("qnx_doctor", {}))

    data = asyncio.run(go())
    assert data["status"] == "ok", data
