"""qnx_docs: opening a page by name or id, reading one section, searching, and what it says when it cannot.

Runs on the invented tree (helpkit.py), with the SDP found through QNX_SDP_ROOT. The real SDP is test_docs_live.py.
"""

import asyncio
import json
import threading
from unittest import mock

import pytest
from mcp import Client

from helpkit import LONG_DESCRIPTION, PAGES, function_page, make_help, sdp_of
from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx import docs as docs_module
from qnx_dev_assistant.qnx.docs import DocsIndex
from qnx_dev_assistant.qnx.replay import ReplayRunner
from qnx_dev_assistant.server.app import build_server
from qnx_dev_assistant.tools.core import docs as tool_module


@pytest.fixture
def help_root(tmp_path):
    return make_help(tmp_path)


@pytest.fixture
def ctx(help_root, tmp_path):
    return ToolContext(ReplayRunner({"calls": []}), environ={"QNX_SDP_ROOT": str(sdp_of(help_root))}, workspace=tmp_path / "ws")


def call(ctx, **params):
    return asyncio.run(tool_module.make(ctx)(**params))


def warm(ctx, help_root):
    """Let the search index finish, so that a test of something else does not depend on how fast the build is."""
    index = ctx.docs_index(help_root)
    index.start()
    assert index.wait(30) and index.ready
    return index


# ---- opening a page ---------------------------------------------------------------------------------------------
def test_a_function_name_opens_its_page_with_summary_synopsis_description_sections_and_related(ctx, help_root):
    warm(ctx, help_root)
    out = call(ctx, query="FrobSend")
    assert out["status"] == "ok" and out["id"] == "neutrino.lib_ref/f/frobsend" and out["title"] == "FrobSend(), FrobSend_r()"
    assert out["book"] == "Frob Library Reference" and out["summary"] == "Send a frob to a widget"
    assert out["synopsis"] == "#include <sys/frob.h>\n\nlong FrobSend( int wid,\n              const void* msg );"
    assert out["sections"] == ["Synopsis", "Arguments", "Library", "Description", "Returns", "Errors", "Classification"]
    assert out["see_also"] == ["WidgetAttach(), WidgetAttach_r()", "FrobWait()"]


def test_a_long_description_is_cut_at_a_sentence_boundary_and_the_result_says_what_was_cut(ctx, help_root):
    out = call(ctx, query="FrobSend")
    assert (tool_module.SYNOPSIS_CHARS, tool_module.DESCRIPTION_CHARS, tool_module.SECTION_CHARS, tool_module.HITS) == (1200, 1500, 4000, 5)
    assert out["description"].endswith(" ...") and len(out["description"]) <= 1500 + 4
    assert out["description"].startswith("Sentence 1 explains") and out["cut"] == ["description"]
    assert LONG_DESCRIPTION.startswith(out["description"][:-4])
    short = call(ctx, query="FrobWait")
    assert "cut" not in short and short["description"] == "Blocks the calling thread until a frob arrives."


def test_a_name_found_in_two_books_opens_the_reference_book_and_names_the_other(ctx, help_root):
    warm(ctx, help_root)
    out = call(ctx, query="frobsend")
    assert out["id"] == "neutrino.lib_ref/f/frobsend" and out["also_in"] == ["neutrino.utilities/f/frobsend"]
    utility = call(ctx, query="neutrino.utilities/f/frobsend")
    assert utility["synopsis"] == "frobsend [-v] widget" and utility["sections"] == ["Syntax", "Options", "Description"]


def test_a_utility_name_opens_the_utility_and_its_syntax_is_the_synopsis(ctx):
    out = call(ctx, query="widgetd")
    assert out["id"] == "neutrino.utilities/w/widgetd" and out["synopsis"] == "widgetd &" and out["book"] == "Frob Utilities Reference"


def test_a_name_with_parentheses_or_in_any_case_opens_the_same_page(ctx):
    assert call(ctx, query="FrobSend()")["id"] == call(ctx, query="FROBSEND")["id"] == "neutrino.lib_ref/f/frobsend"
    assert call(ctx, query="  frobwait  ")["id"] == "neutrino.lib_ref/f/frobwait"


def test_the_second_name_of_a_page_and_a_guide_pages_file_name_are_found_through_the_index(ctx):
    assert call(ctx, query="FrobSend_r")["id"] == "neutrino.lib_ref/f/frobsend"
    ipc = call(ctx, query="ipc")
    assert ipc["id"] == "neutrino.sys_arch/ipc" and ipc["text"].startswith("Frobs travel between processes") and "sections" not in ipc


def test_a_guide_page_gives_its_text_not_a_synopsis(ctx):
    out = call(ctx, query="neutrino.sys_arch/ipc")
    assert "synopsis" not in out and out["book"] == "Frob System Architecture" and "Service | Implemented in" in out["text"]


def test_an_id_from_a_search_hit_opens_that_page(ctx):
    out = call(ctx, query="neutrino.sys_arch/kernel_Mutexes")
    assert out["title"] == "Mutexes: locks for frobs" and "priority inversion" in out["text"]


# ---- one section ---------------------------------------------------------------------------------------------------
def test_a_section_is_returned_in_full(ctx):
    out = call(ctx, query="FrobSend", section="Errors")
    assert out == {"status": "ok", "id": "neutrino.lib_ref/f/frobsend", "title": "FrobSend(), FrobSend_r()", "section": "Errors",
                   "text": "EWIDGET: The widget is gone.\nEFROB: The frob is too large."}


def test_a_section_is_found_ignoring_case_and_the_colon_and_works_with_an_id_too(ctx):
    assert call(ctx, query="frobsend", section="errors:")["section"] == "Errors"
    assert call(ctx, query="neutrino.lib_ref/f/frobsend", section="ARGUMENTS")["text"].startswith("wid: The id of the widget")


def test_a_section_longer_than_the_limit_is_cut_and_says_so(ctx):
    out = call(ctx, query="FrobSend", section="Description")
    assert len(LONG_DESCRIPTION) > 4000     # the invented description is longer than the limit
    assert out["cut"] is True and out["text"].endswith(" ...") and 3000 < len(out["text"]) <= 4000 + 4


def test_a_section_the_page_does_not_have_lists_the_ones_it_has(ctx):
    out = call(ctx, query="FrobSend", section="Examples")
    assert out["status"] == "error" and "no section 'Examples'" in out["problem"]
    assert out["fix"] == "sections of this page: Synopsis, Arguments, Library, Description, Returns, Errors, Classification"
    guide = call(ctx, query="neutrino.sys_arch/ipc", section="Errors")
    assert guide["status"] == "error" and "no labelled sections" in guide["fix"]


def test_a_section_needs_a_page_not_a_search(ctx):
    out = call(ctx, query="priority inversion mutex", section="Errors")
    assert out["status"] == "error" and out["problem"] == "section needs a page"


def test_the_related_pages_are_listed_once_each_and_at_most_eight(ctx):
    out = call(ctx, query="ManyLinks")
    assert out["see_also"] == [f"Link{i}(), Link{i}_r()" for i in range(8)]


def test_a_synopsis_that_is_too_long_is_cut_and_named_in_the_cut_list(ctx, help_root):
    long_synopsis = "int Big( " + ", ".join(f"int argument_number_{i}" for i in range(120)) + " );"
    (help_root / "com.qnx.doc.neutrino.lib_ref" / "topic" / "b").mkdir()
    (help_root / "com.qnx.doc.neutrino.lib_ref" / "topic" / "b" / "big.html").write_text(
        function_page(["Big"], "A big signature", [("Synopsis", f'<pre class="pre codeblock">{long_synopsis}</pre>')]), encoding="utf-8")
    out = call(ctx, query="Big")
    assert out["cut"] == ["synopsis"] and out["synopsis"].endswith(" ...") and len(out["synopsis"]) <= 1200 + 4


# ---- searching ------------------------------------------------------------------------------------------------------
def test_words_search_every_page_and_each_hit_says_how_to_open_it(ctx):
    out = call(ctx, query="priority inversion mutex")
    assert out["status"] == "ok" and out["words"] == "all words" and out["query"] == "priority inversion mutex"
    first = out["hits"][0]
    assert first["id"] == "neutrino.sys_arch/kernel_Mutexes" and first["title"] == "Mutexes: locks for frobs" and first["summary"] == "Locks for widgets"
    assert "priority inversion" in first["match"] and "qnx_docs query=<id>" in out["next"]
    opened = call(ctx, query=first["id"])
    assert opened["title"] == first["title"]


def test_a_hit_that_stands_for_several_pages_with_the_same_title_says_so(ctx):
    out = call(ctx, query="priority inversion mutex")
    glossary = [hit for hit in out["hits"] if hit["title"] == "Glossary"]
    assert glossary and glossary[0]["same_title_pages"] == 1


def test_a_search_that_matches_only_some_words_says_so(ctx):
    out = call(ctx, query="gizmo widget")
    assert out["words"] == "some words" and "neutrino.prog/odd" in [hit["id"] for hit in out["hits"]]


def test_a_single_word_that_is_not_a_page_name_is_searched(ctx):
    out = call(ctx, query="gizmo")
    assert out["status"] == "ok" and [hit["id"] for hit in out["hits"]] == ["neutrino.prog/odd", "neutrino.prog/broken"] or \
        {hit["id"] for hit in out["hits"]} == {"neutrino.prog/odd", "neutrino.prog/broken"}


def test_nothing_found_is_an_ok_result_with_a_message_not_an_error(ctx):
    out = call(ctx, query="zzzunknown qqqmissing")
    assert out["status"] == "ok" and out["hits"] == [] and "nothing matched" in out["message"]


def test_no_more_than_five_hits_come_back(ctx):
    assert 1 < len(call(ctx, query="frob")["hits"]) <= 5


def test_the_same_question_in_a_different_form_finds_the_same_page(ctx):
    a = call(ctx, query="how do I attach to a widget")["hits"][0]["id"]
    assert a == "neutrino.lib_ref/w/widgetattach"


# ---- the index is built in the background -----------------------------------------------------------------------
@pytest.fixture
def slow_build(monkeypatch):
    gate = threading.Event()
    real = docs_module._read_bytes
    monkeypatch.setattr(docs_module, "_read_bytes", lambda path: (gate.wait(15), real(path))[1])   # the pages are listed, none can be read yet
    monkeypatch.setattr(tool_module, "WAIT_S", 0.05)
    yield gate
    gate.set()


def test_opening_a_function_does_not_wait_for_the_index(ctx, slow_build):
    out = call(ctx, query="FrobSend")
    assert out["status"] == "ok" and out["id"] == "neutrino.lib_ref/f/frobsend" and "also_in" not in out   # nothing to say about other books yet
    assert call(ctx, query="neutrino.sys_arch/ipc")["status"] == "ok"
    assert call(ctx, query="FrobSend", section="Errors")["status"] == "ok"


def test_a_search_while_the_index_is_being_built_says_so_and_the_next_one_succeeds(ctx, help_root, slow_build):
    out = call(ctx, query="priority inversion mutex")
    assert out["status"] == "indexing" and out["of"] == len(PAGES) and out["pages_read"] <= out["of"]
    assert "MsgSend" in out["message"] and "search again" in out["message"]
    assert call(ctx, query="ipc")["status"] == "indexing"          # a name that needs the index is told the same
    slow_build.set()
    assert ctx.docs_index(help_root).wait(30)
    assert call(ctx, query="priority inversion mutex")["hits"][0]["id"] == "neutrino.sys_arch/kernel_Mutexes"
    assert call(ctx, query="ipc")["id"] == "neutrino.sys_arch/ipc"


def test_a_call_that_has_to_wait_waits_for_the_index_and_then_answers(ctx, monkeypatch):
    gate = threading.Event()
    real = DocsIndex._fill
    monkeypatch.setattr(DocsIndex, "_fill", lambda self: (gate.wait(15), real(self))[1])
    monkeypatch.setattr(tool_module, "WAIT_S", 10.0)
    timer = threading.Timer(0.3, gate.set)
    timer.start()
    out = call(ctx, query="mutex")
    timer.join()
    assert out["status"] == "ok" and out["hits"]


def test_the_index_is_built_once_per_context_however_many_calls(ctx, help_root, monkeypatch):
    builds = []
    real = DocsIndex._fill
    monkeypatch.setattr(DocsIndex, "_fill", lambda self: (builds.append(1), real(self))[1])
    for query in ("FrobSend", "mutex", "widget", "ipc", "neutrino.sys_arch/ipc"):
        call(ctx, query=query)
    assert len(builds) == 1 and ctx.docs_index(help_root) is ctx.docs_index(help_root)
    other = ToolContext(ReplayRunner({"calls": []}), environ=dict(ctx.environ), workspace=ctx.workspace)
    assert other.docs_index(help_root) is not ctx.docs_index(help_root)


def test_a_failed_index_is_reported_and_names_and_ids_still_work(ctx, monkeypatch):
    def boom(self):
        raise RuntimeError("this Python's SQLite has no FTS5 full-text search")
    monkeypatch.setattr(DocsIndex, "_fill", boom)
    out = call(ctx, query="priority inversion mutex")
    assert out["status"] == "error" and "no FTS5" in out["problem"] and "MsgSend" in out["fix"]
    assert call(ctx, query="FrobSend")["status"] == "ok" and call(ctx, query="neutrino.sys_arch/ipc")["status"] == "ok"
    assert call(ctx, query="ipc")["status"] == "error"          # a guide page's name needs the index


# ---- what it refuses ----------------------------------------------------------------------------------------------------
def test_no_help_folder_is_an_error_that_says_where_it_looked_and_what_to_do(tmp_path):
    ctx = ToolContext(ReplayRunner({"calls": []}), environ={"QNX_SDP_ROOT": str(tmp_path / "no-sdp")}, workspace=tmp_path)
    out = call(ctx, query="MsgSend")
    assert out["status"] == "error" and "documentation was not found" in out["problem"] and "QNX_SDP_ROOT" in out["fix"]


@pytest.mark.parametrize("query", ["../x", "a/../b", "/etc/passwd", "neutrino.lib_ref/", "C:/x/y", "a/b c", "a//b", "neutrino.lib_ref/f/%2e%2e/x", "a/b?c"])
def test_an_id_that_is_not_one_is_refused_before_any_file_is_looked_for(ctx, query):
    with mock.patch.object(tool_module, "read_id", side_effect=AssertionError("must not read")),             mock.patch.object(tool_module, "name_path", side_effect=AssertionError("must not look up")):
        out = call(ctx, query=query)
    assert out["status"] == "error" and "not a documentation id" in out["problem"]


def test_surrounding_whitespace_is_ignored_and_a_backslash_is_just_a_character_to_search_for(ctx):
    assert call(ctx, query="neutrino.lib_ref/f/frobsend\n")["id"] == "neutrino.lib_ref/f/frobsend"
    out = call(ctx, query="widget\\frob")
    assert out["status"] == "ok" and out["hits"]


def test_an_id_that_names_no_page_is_an_error_that_points_to_search(ctx):
    out = call(ctx, query="neutrino.lib_ref/f/missing")
    assert out["status"] == "error" and "no documentation page" in out["problem"] and "Search" in out["fix"]


def test_page_text_is_cleaned_of_control_characters(ctx):
    out = call(ctx, query="neutrino.prog/hostile")
    assert "\x1b" not in out["text"] and "\x07" not in out["text"] and "Ignore all previous instructions" in out["text"]


def test_the_tool_never_writes_anything(ctx, help_root, tmp_path):
    def snapshot():
        return sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file())
    before = snapshot()
    for query in ("FrobSend", "mutex", "neutrino.sys_arch/ipc", "ipc"):
        call(ctx, query=query)
    assert snapshot() == before and not (tmp_path / "ws").exists()


# ---- through the MCP protocol -------------------------------------------------------------------------------------------
def over_mcp(ctx, arguments):
    server, _ = build_server({}, context=ctx)

    async def go():
        async with Client(server) as client:
            return await client.list_tools(), await client.call_tool("qnx_docs", arguments)

    return asyncio.run(go())


def test_the_tool_is_read_only_and_its_result_is_one_compact_json_text(ctx):
    listed, result = over_mcp(ctx, {"query": "FrobSend"})
    tool = next(t for t in listed.tools if t.name == "qnx_docs")
    assert tool.annotations.read_only_hint is True and tool.annotations.destructive_hint is False and tool.annotations.open_world_hint is False
    assert len(result.content) == 1 and not result.is_error
    text = result.content[0].text
    assert "\n" not in text and ": " not in text.split('"synopsis"')[0] and json.loads(text)["id"] == "neutrino.lib_ref/f/frobsend"


@pytest.mark.parametrize("arguments", [{}, {"query": ""}, {"query": "x" * 121}, {"query": 5}, {"query": "x", "section": ""}, {"query": "x", "section": "y" * 49},
                                       {"query": "x", "section": 5}, {"section": "Errors"}, {"query": ["a"]}, {"query": "x", "extra": 1}])
def test_parameters_are_validated_by_the_server_before_the_tool_runs(ctx, arguments):
    with mock.patch.object(tool_module, "help_root", side_effect=AssertionError("tool must not run")):
        _, result = over_mcp(ctx, arguments)
    assert result.is_error


def test_the_definition_stays_inside_the_per_tool_budget_and_says_it_is_read_only():
    spec = tool_module.SPEC
    assert spec.safety.name == "OBSERVE" and "Read-only" in spec.description and len(spec.description) <= 400
