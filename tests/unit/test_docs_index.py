"""The documentation index: how it is built, what it finds, what it refuses, and that it never touches the disk.

Runs on the invented tree in helpkit.py (no SDP needed). The same code against the real SDP is test_docs_live.py.
"""

import os
import sqlite3
import threading

import pytest

from helpkit import PAGES, make_help
from qnx_dev_assistant.qnx import docs
from qnx_dev_assistant.qnx.docs import DocsIndex, bare, id_path, is_name, name_path, page_id_of, read_id, search_terms, valid_id


@pytest.fixture
def root(tmp_path):
    return make_help(tmp_path)


def built(root, timeout=30):
    index = DocsIndex(root)
    index.start()
    assert index.wait(timeout), "the build did not finish"
    return index


@pytest.fixture
def index(root):
    index = built(root)
    assert index.state == "ready", index.error
    return index


# ---- building ------------------------------------------------------------------------------------------------
def test_the_index_starts_idle_builds_in_a_thread_and_ends_ready_with_every_page(root):
    index = DocsIndex(root)
    assert index.state == "idle" and not index.ready and index.done == 0
    index.start()
    assert index.wait(30) and index.state == "ready" and index.ready
    assert len(index.entries) == len(PAGES) == index.total == index.done and index.error == ""


def test_start_is_idempotent_so_one_build_runs_however_many_calls_ask_for_it(root, monkeypatch):
    calls = []
    real = DocsIndex._fill
    monkeypatch.setattr(DocsIndex, "_fill", lambda self: (calls.append(1), real(self))[1])
    index = DocsIndex(root)
    for _ in range(5):
        index.start()
    assert index.wait(30) and len(calls) == 1
    index.start()
    assert len(calls) == 1


def test_wait_times_out_while_the_build_is_blocked_and_returns_true_when_it_finishes(root, monkeypatch):
    gate = threading.Event()
    real = DocsIndex._fill
    monkeypatch.setattr(DocsIndex, "_fill", lambda self: (gate.wait(10), real(self))[1])
    index = DocsIndex(root)
    index.start()
    assert index.wait(0.05) is False and index.state == "building"
    gate.set()
    assert index.wait(30) is True and index.ready


def test_a_folder_without_pages_is_a_failed_build_with_the_reason_not_an_exception(tmp_path):
    empty = tmp_path / "plugins"
    empty.mkdir()
    index = built(empty)
    assert index.state == "failed" and "no documentation pages" in index.error and not index.ready


def test_a_missing_folder_is_a_failed_build_too(tmp_path):
    index = built(tmp_path / "nowhere")
    assert index.state == "failed" and index.error


def test_a_python_without_fts5_is_a_failed_build_that_says_so(root, monkeypatch):
    real = sqlite3.connect

    class NoFts:
        def __init__(self, *args, **kwargs):
            self.inner = real(*args, **kwargs)

        def execute(self, sql, *args):
            if "fts5" in sql:
                raise sqlite3.OperationalError("no such module: fts5")
            return self.inner.execute(sql, *args)

    monkeypatch.setattr(docs.sqlite3, "connect", lambda *a, **k: NoFts(*a, **k))
    index = built(root)
    assert index.state == "failed" and "no FTS5" in index.error


def test_a_page_that_cannot_be_read_is_skipped_and_the_rest_are_indexed(root, monkeypatch):
    real = docs._read_bytes
    monkeypatch.setattr(docs, "_read_bytes", lambda path: None if path.name == "ipc.html" else real(path))
    index = built(root)
    assert index.ready and len(index.entries) == len(PAGES) - 1 and index.done == index.total == len(PAGES)
    assert not index.lookup("ipc")


def test_a_page_in_another_encoding_is_read_with_replacement_characters_not_a_failure(root):
    (root / "com.qnx.doc.neutrino.prog" / "topic" / "latin.html").write_bytes(b"<html><body><h1>caf\xe9 gizmo</h1><p>texte \xe9\xe8</p></body></html>")
    index = built(root)
    assert index.ready and any("gizmo" in entry.title for entry in index.entries)


def test_nothing_is_written_to_disk_the_database_is_in_memory_and_the_help_folder_is_unchanged(root, monkeypatch, tmp_path):
    opened = []
    real = sqlite3.connect
    monkeypatch.setattr(docs.sqlite3, "connect", lambda *args, **kwargs: (opened.append(args), real(*args, **kwargs))[1])

    def snapshot():
        return sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file())

    before, cwd_before = snapshot(), sorted(os.listdir("."))
    index = built(root)
    index.search("frob", 5)
    assert opened == [(":memory:",)] or all(args[0] == ":memory:" for args in opened) and opened
    assert snapshot() == before and sorted(os.listdir(".")) == cwd_before


# ---- names ------------------------------------------------------------------------------------------------------
def test_a_name_is_found_by_api_name_by_file_name_and_by_a_short_title_ignoring_case_and_parentheses(index):
    assert [e.id for e in index.lookup("FrobSend")][0] == "neutrino.lib_ref/f/frobsend"
    assert [e.id for e in index.lookup("frobsend_r()")] == ["neutrino.lib_ref/f/frobsend"]          # a second name on the same page
    assert [e.id for e in index.lookup("WIDGETATTACH_R")] == ["neutrino.lib_ref/w/widgetattach"]
    assert [e.id for e in index.lookup("ipc")] == ["neutrino.sys_arch/ipc"]                          # the file name
    assert [e.id for e in index.lookup("Interprocess Communication (IPC)")] == ["neutrino.sys_arch/ipc"]   # a short title
    assert index.lookup("nothing_here") == [] and index.lookup("") == []


def test_a_name_in_two_books_lists_the_reference_book_first_in_a_fixed_order(index):
    assert [e.id for e in index.lookup("frobsend")] == ["neutrino.lib_ref/f/frobsend", "neutrino.utilities/f/frobsend"]
    assert [e.id for e in index.lookup("glossary")] == ["neutrino.lib_ref/g/glossary", "neutrino.user_guide/glossary"]


def test_entries_carry_the_title_summary_and_book_of_their_page(index):
    entry = index.entries[[e.id for e in index.entries].index("neutrino.lib_ref/f/frobsend")]
    assert (entry.title, entry.names, entry.summary, entry.book) == ("FrobSend(), FrobSend_r()", ("FrobSend", "FrobSend_r"),
                                                                      "Send a frob to a widget", "Frob Library Reference")


# ---- searching --------------------------------------------------------------------------------------------------
def ids(hits):
    return [hit.entry.id for hit in hits]


def test_all_the_words_must_match_first(index):
    hits, how = index.search("send widget", 5)
    assert how == "all words" and ids(hits)[0] in ("neutrino.lib_ref/f/frobsend", "neutrino.utilities/f/frobsend")
    assert all(hit.snippet and "\n" not in hit.snippet for hit in hits)


def test_when_no_page_has_all_the_words_any_of_them_is_tried_and_the_result_says_so(index):
    hits, how = index.search("gizmo widget", 5)
    assert how == "some words" and "neutrino.prog/odd" in ids(hits) and len(hits) > 1
    assert index.search("gizmo", 5)[1] == "all words"           # one word is never "some words"
    assert index.search("zzzunknown", 5) == ([], "none")
    assert index.search("zzzunknown widget", 5)[1] == "some words"


def test_a_title_match_outranks_a_body_match(index):
    hits, _ = index.search("mutexes", 5)
    assert ids(hits)[0] == "neutrino.sys_arch/kernel_Mutexes"


def test_a_word_in_a_title_outranks_a_page_that_only_repeats_it_in_the_body(tmp_path):
    from helpkit import guide_page
    filler = " ".join(f"word{i}" for i in range(12))
    pages = {"com.qnx.doc.neutrino.sys_arch/topic/a.html": guide_page("A guide to zorble", [filler], summary="Filler"),
             "com.qnx.doc.neutrino.sys_arch/topic/b.html": guide_page("Another topic entirely", [("zorble " * 3) + "and a few other words."], summary="Long")}
    for i in range(10):    # a word that most pages have scores nothing, so the pages that lack it are needed
        pages[f"com.qnx.doc.neutrino.sys_arch/topic/d{i}.html"] = guide_page(f"Distractor {i}", [f"Something unrelated number {i} about other matters."], summary="x")
    index = built(make_help(tmp_path, pages))
    assert ids(index.search("zorble", 3)[0])[:2] == ["neutrino.sys_arch/a", "neutrino.sys_arch/b"]


def test_a_glossary_page_is_ranked_below_the_page_that_explains_the_term_even_when_it_repeats_the_words(index):
    hits, _ = index.search("priority inversion mutex", 5)
    order = ids(hits)
    assert order[0] == "neutrino.sys_arch/kernel_Mutexes"
    glossaries = [i for i in order if "glossary" in i]
    assert glossaries and all(order.index(g) > 0 for g in glossaries)
    assert order.index(glossaries[0]) > order.index("neutrino.sys_arch/kernel_Mutexes")


def test_pages_with_the_same_title_are_one_hit_that_says_how_many_it_stands_for(index):
    hits, _ = index.search("priority inversion mutex", 5)
    glossary = [hit for hit in hits if hit.entry.title == "Glossary"]
    assert len(glossary) == 1 and glossary[0].also == 1


def test_the_number_of_hits_is_limited(index):
    assert len(index.search("frob", 2)[0]) == 2 and len(index.search("frob", 1)[0]) == 1


def test_filler_words_in_a_question_do_not_stop_the_match(index):
    hits, how = index.search("how do I attach to a widget", 5)
    assert how == "all words" and "neutrino.lib_ref/w/widgetattach" in ids(hits)


@pytest.mark.parametrize("query", ['"', "frob OR", "frob*", "NEAR(frob widget)", "title:frob", "frob -widget", "(", ")", "AND", "NOT", "OR OR OR",
                                   "frob'; drop table d; --", "\\", "{frob}", "^frob", "frob NOT widget", '"frob" "widget"', "a" * 500, "\x00frob",
                                   "col:frob", "d MATCH 'x'", "frob\nwidget"])
def test_nothing_typed_can_become_a_search_operator_or_break_the_query(index, query):
    hits, how = index.search(query, 5)           # must not raise
    assert how in ("all words", "some words", "none") and isinstance(hits, list)


def test_a_query_with_no_letters_or_digits_finds_nothing(index):
    assert index.search("!!! ???", 5) == ([], "none") and index.search("", 5) == ([], "none")


def test_search_before_the_build_has_finished_finds_nothing_instead_of_failing(root):
    assert DocsIndex(root).search("frob", 5) == ([], "none")


@pytest.mark.parametrize("query, terms", [
    ("MsgSend()", ["MsgSend"]), ("priority inversion mutex", ["priority", "inversion", "mutex"]),
    ("how do I create a thread", ["create", "thread"]), ("what is a the of", ["what", "is", "a", "the", "of"]),   # only filler: keep the words
    ("send_a_message", ["send", "message"]), ("frob; DROP", ["frob", "DROP"]), ("w" * 3 + " " + " ".join(f"t{i}" for i in range(20)), None),
])
def test_the_words_searched_are_letters_and_digits_without_filler_and_at_most_twelve(query, terms):
    found = search_terms(query)
    if terms is None:
        assert len(found) == 12
    else:
        assert found == terms


# ---- ids and paths ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("page_id, ok", [
    ("neutrino.lib_ref/f/frobsend", True), ("neutrino.sys_arch/ipc", True), ("screen/manual/cscreen_glossary", True), ("a/b", True),
    ("", False), ("a", False), ("/a/b", False), ("a/", False), ("a//b", False), ("../a/b", False), ("a/../b", False), ("a/b/..", False),
    ("a\\b", False), ("a/b c", False), ("a/b?x", False), ("a/b%2e", False), ("a/\u00e9", False), ("a/b\x00", False), ("a/.hidden", False),
    ("C:/x/y", False), ("a/b;c", False), ("a/b\n", False), ("neutrino.lib_ref/f/frobsend.html.html", True),
])
def test_which_ids_are_acceptable(page_id, ok):
    assert valid_id(page_id) is ok


def test_an_id_opens_the_page_it_names_and_nothing_else(root):
    assert id_path(root, "neutrino.lib_ref/f/frobsend").name == "frobsend.html"
    assert read_id(root, "neutrino.lib_ref/f/frobsend").title == "FrobSend(), FrobSend_r()"
    for bad in ("neutrino.lib_ref/f/missing", "no.such.book/f/frobsend", "../x/y", "neutrino.lib_ref/../utilities/topic/f/frobsend", "neutrino.lib_ref/f"):
        assert id_path(root, bad) is None and read_id(root, bad) is None, bad


def test_a_link_that_points_outside_the_help_folder_is_not_followed(root, tmp_path):
    secret = tmp_path / "secret.html"
    secret.write_text("<h1>secret</h1>", encoding="utf-8")
    folder = root / "com.qnx.doc.neutrino.lib_ref" / "topic" / "f"
    link, directory = folder / "evil.html", folder / "elsewhere"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.html").write_text("<h1>secret</h1>", encoding="utf-8")
    made = False
    try:
        link.symlink_to(secret)
        directory.symlink_to(outside, target_is_directory=True)
        made = True
    except (OSError, NotImplementedError):
        if os.name == "nt":     # a directory junction needs no privilege
            import subprocess
            made = subprocess.run(["cmd", "/c", "mklink", "/J", str(directory), str(outside)], capture_output=True).returncode == 0
    if not made:
        pytest.skip("this system allows neither symbolic links nor junctions")
    assert id_path(root, "neutrino.lib_ref/f/elsewhere/x") is None and read_id(root, "neutrino.lib_ref/f/elsewhere/x") is None
    if link.exists():
        assert id_path(root, "neutrino.lib_ref/f/evil") is None and read_id(root, "neutrino.lib_ref/f/evil") is None


def test_a_page_named_after_a_function_or_utility_is_found_without_an_index_reference_books_first(root):
    assert name_path(root, "FrobSend")[0] == "neutrino.lib_ref/f/frobsend"
    assert name_path(root, "frobsend()")[0] == "neutrino.lib_ref/f/frobsend"
    assert name_path(root, "widgetd")[0] == "neutrino.utilities/w/widgetd"
    assert name_path(root, "frobsend")[1].parent.parent.parent.name == "com.qnx.doc.neutrino.lib_ref"
    for bad in ("", "nope", "../x", "a/b", "frob send", ".", "\x00"):
        assert name_path(root, bad) is None, bad


def test_the_id_of_a_page_is_its_book_and_its_path_below_the_topic_folder(root):
    path = root / "com.qnx.doc.neutrino.lib_ref" / "topic" / "f" / "frobsend.html"
    assert page_id_of(root, path) == "neutrino.lib_ref/f/frobsend"
    assert page_id_of(root, root / "com.qnx.doc.neutrino.sys_arch" / "topic" / "ipc.html") == "neutrino.sys_arch/ipc"


@pytest.mark.parametrize("query, expected", [("MsgSend", True), ("slog2info", True), ("MsgSend()", True), ("_x", True), ("a b", False), ("a/b", False),
                                            ("", False), ("1abc", False), ("MsgSend().", False), ("x" * 65, False), ("(", False)])
def test_what_counts_as_a_name(query, expected):
    assert is_name(query) is expected
    assert bare("MsgSend()") == "MsgSend" and bare(" x ") == "x"
