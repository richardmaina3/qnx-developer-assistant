"""qnx_docs against the real SDP documentation (skipped when the SDP's help folder is not installed).

The expectations are facts about the documentation of the SDP this project is developed on (8.0.0): which page documents
MsgSend, that it lists EBADF among its errors, that a question about priority inversion finds the system architecture
guide's mutex page. Nothing of the documentation is stored in this repository.
"""

import asyncio
import os
import time
from pathlib import Path

import pytest

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx.docs import help_root
from qnx_dev_assistant.qnx.runner import CommandRunner
from qnx_dev_assistant.tools.core import docs

HELP = help_root()
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not HELP.is_dir(), reason="needs the SDP's documentation installed")]


@pytest.fixture(scope="module")
def ctx():
    return ToolContext(CommandRunner(), environ=dict(os.environ), workspace=Path.cwd())


def call(ctx, **params):
    return asyncio.run(docs.make(ctx)(**params))


def test_a_function_page_is_opened_by_name_before_any_index_exists(ctx):
    began = time.perf_counter()
    out = call(ctx, query="MsgSend")
    assert time.perf_counter() - began < 1.0 and out["status"] == "ok"
    assert out["id"] == "neutrino.lib_ref/m/msgsend" and out["title"] == "MsgSend(), MsgSend_r()"
    assert "long MsgSend(" in out["synopsis"] and out["summary"] == "Send a message to a channel"
    assert {"Synopsis", "Arguments", "Description", "Returns", "Errors"} <= set(out["sections"])
    assert any("MsgReceive" in name for name in out["see_also"])


def test_the_errors_section_lists_the_error_codes_with_their_meanings(ctx):
    out = call(ctx, query="MsgSend", section="Errors")
    assert out["section"] == "Errors" and "EBADF:" in out["text"] and "ESRCH:" in out["text"] and "cut" not in out


def test_a_utility_is_opened_by_name_with_its_syntax_and_options(ctx):
    out = call(ctx, query="slog2info")
    assert out["id"] == "neutrino.utilities/s/slog2info" and out["synopsis"].startswith("slog2info [")
    options = call(ctx, query="slog2info", section="Options")
    assert options["text"].startswith("-a:") and "-S" in options["text"]


def test_the_search_is_built_in_the_background_and_answers_a_plain_question_with_the_page_that_explains_it(ctx):
    began = time.perf_counter()
    out = call(ctx, query="priority inversion mutex")
    first_search = time.perf_counter() - began
    assert out["status"] == "ok", out                                  # the default wait is long enough for a warm SDP
    assert out["hits"][0]["id"] == "neutrino.sys_arch/kernel_Mutexes", out["hits"]
    index = ctx.docs_index(HELP)
    assert index.ready and len(index.entries) > 4000 and first_search < 60
    began = time.perf_counter()
    again = call(ctx, query="resource manager read handler")
    assert time.perf_counter() - began < 1.0 and any("iofunc_read_default" in hit["id"] or "resmgr" in hit["id"] for hit in again["hits"])


def test_the_questions_a_newcomer_asks_find_the_page_that_answers_them(ctx):
    expected = {
        "how do I create a thread": "neutrino.lib_ref/p/pthread_create",
        "send a message to a channel": "neutrino.lib_ref/m/msgsend",
        "slogger2 severity": "neutrino.utilities/s/slog2info",
        "dumper core file": "neutrino.utilities/d/dumper",
        "pulse timer": "neutrino.lib_ref/t/timer_create",
        "qcc compile options": "neutrino.utilities/q/qcc",
    }
    for question, page in expected.items():
        hits = call(ctx, query=question)["hits"]
        assert page in [hit["id"] for hit in hits], (question, [hit["id"] for hit in hits])


def test_an_id_from_a_hit_opens_the_page_and_a_guide_page_gives_its_text(ctx):
    guide = call(ctx, query="neutrino.sys_arch/ipc")
    assert guide["title"] == "Interprocess Communication (IPC)" and "message passing" in guide["text"].lower() and "synopsis" not in guide


def test_the_result_sizes_stay_inside_the_budget_for_the_real_pages(ctx):
    import json
    for query in ("MsgSend", "pthread_create", "slog2info", "qcc", "dumper", "neutrino.sys_arch/ipc"):
        out = call(ctx, query=query)
        assert len(json.dumps(out, separators=(",", ":"))) / 3.5 < 1500, (query, len(json.dumps(out)))
    assert len(json.dumps(call(ctx, query="MsgSend", section="Description"), separators=(",", ":"))) / 3.5 < 1500
