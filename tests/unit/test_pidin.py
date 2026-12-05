"""Reading the target's pidin listing: real rows from the captured fixture, and rows that do not fit."""

import json
from pathlib import Path

from qnx_dev_assistant.qnx.pidin import Thread, parse_table

FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "processes-scenarios.json").read_text(encoding="utf-8"))


def table(scenario):
    call = next(c for c in FIXTURE["calls"] if c["scenario"] == scenario and "-F" in c["argv"][-1])
    return call["stdout"]


def test_a_real_listing_is_read_one_thread_per_row():
    threads = parse_table(table("client_waiting"))
    raw_rows = [line for line in table("client_waiting").splitlines() if line.split(",")[0].strip().isdigit()]
    assert len(threads) == len(raw_rows) > 100
    server = next(t for t in threads if t.name == "message_server")
    client = next(t for t in threads if t.name == "client_a")
    assert (server.tid, server.state, server.blocked, server.path) == (1, "NANOSLEEP", "", "tmp/message_server")
    assert (client.state, client.blocked, client.prio) == ("REPLY", str(server.pid), "10r")


def test_the_header_is_not_a_thread_and_an_empty_blocked_field_stays_empty():
    threads = parse_table(table("idle_target"))
    assert all(isinstance(t, Thread) and t.pid > 0 and t.tid > 0 for t in threads)
    assert next(t for t in threads if t.state == "INTR").blocked == ""
    assert any(t.state == "RECEIVE" and t.blocked.isdigit() for t in threads)  # a channel number


def test_one_process_has_several_threads_in_order():
    threads = [t for t in parse_table(table("idle_target")) if t.name == "io-sock"]
    assert len(threads) > 20 and [t.tid for t in threads] == sorted(t.tid for t in threads)
    assert len({t.pid for t in threads}) == 1


def test_the_name_is_the_last_part_of_the_path_and_may_hold_spaces_or_commas():
    (thread,) = parse_table("  12,  1, 10r,RECEIVE      ,1                           ,tmp/my, odd name  ")
    assert thread.path == "tmp/my, odd name" and thread.name == "my, odd name" and thread.blocked == "1"


def test_rows_that_do_not_fit_are_skipped_not_guessed():
    text = "\n".join([
        "     pid,tid,prio,STATE         ,Blocked                     ,name",   # header
        "",
        "not a row at all",
        "12,1,10r,RECEIVE",                                                   # too few fields
        "x12,1,10r,RECEIVE,1,tmp/a",                                         # pid is not a number
        "12,y,10r,RECEIVE,1,tmp/a",                                          # tid is not a number
        "13, 1, 10r,REPLY,12,tmp/ok",
    ])
    assert [(t.pid, t.name) for t in parse_table(text)] == [(13, "ok")]
    assert parse_table("") == []
