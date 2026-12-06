"""Every explanation must match a real captured message, and the data must stay well formed."""

import json
import re
from pathlib import Path

import pytest

from qnx_dev_assistant.explain import MAX_HINTS, explain, load

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ENTRIES = [*load("build"), *load("processes"), *load("run"), *load("logs")]  # every area: each entry must match a real captured message


def captured_text(evidence):
    data = json.loads((FIXTURES / evidence["fixture"]).read_text(encoding="utf-8"))
    calls = [c for c in data["calls"] if c.get("scenario") == evidence["scenario"]]
    assert calls, f"{evidence} names a scenario that is not in the fixture"
    return "\n".join(c["stdout"] + "\n" + c["stderr"] for c in calls)


def test_there_are_entries_and_their_ids_are_unique():
    assert len(ENTRIES) >= 4
    assert len({e.id for e in ENTRIES}) == len(ENTRIES)


@pytest.mark.parametrize("entry", ENTRIES, ids=lambda e: e.id)
def test_each_entry_matches_the_real_captured_message_it_cites(entry):
    assert entry.pattern.search(captured_text(entry.evidence)), "the pattern does not match its own evidence"


@pytest.mark.parametrize("entry", ENTRIES, ids=lambda e: e.id)
def test_each_entry_is_short_and_plain(entry):
    assert 0 < len(entry.cause) <= 140 and 0 < len(entry.next_step) <= 200
    assert set(entry.evidence) == {"fixture", "scenario"}


@pytest.mark.parametrize("entry", ENTRIES, ids=lambda e: e.id)
def test_group_references_in_the_text_exist_in_the_pattern(entry):
    for text in (entry.cause, entry.next_step):
        for ref in re.findall(r"\\(\d)", text):
            assert int(ref) <= entry.pattern.groups


def test_explain_fills_in_what_the_pattern_captured():
    hints = explain("build", "ld: cannot find -ldl: No such file or directory")
    assert hints == [{"cause": "QNX has no libdl: its functions are part of libc, which every program already links.",
                      "next": "Remove -ldl from your link flags (LDFLAGS in common.mk)."}]


def test_explain_returns_nothing_for_text_it_has_no_entry_for():
    assert explain("build", "main.c:3:5: error: expected ';' before '}' token") == []


def test_the_process_states_are_explained_in_file_order_and_only_those_present():
    hints = explain("processes", "REPLY RECEIVE", limit=16)
    assert [h["cause"].split(":")[0] for h in hints] == ["RECEIVE", "REPLY"]
    assert explain("processes", "NO_SUCH_STATE") == [] and len(explain("processes", "SEND REPLY RECEIVE", limit=2)) == 2


def test_a_state_name_inside_a_longer_word_is_not_a_match():
    assert explain("processes", "PRESEND SENDING REPLYING") == []  # \b: whole words only


def test_explain_returns_at_most_the_limit():
    text = "cannot find -lrt\nsys/epoll.h: No such file or directory\nundefined reference to `f'\nfatal error: linux/a.h: No such file"
    assert len(explain("build", text)) == MAX_HINTS == 3
    assert len(explain("build", text, limit=1)) == 1
