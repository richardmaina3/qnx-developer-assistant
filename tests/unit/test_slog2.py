"""The slog2info parser and the cursor, on real captured lines and on built text for the odd cases."""

import json
from pathlib import Path

import pytest

from qnx_dev_assistant.qnx.slog2 import (
    Record, after_cursor, make_cursor, order_key, parse_cursor, parse_log,
)

FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "logs-scenarios.json").read_text(encoding="utf-8"))


def captured(scenario, index=0):
    return [c for c in FIXTURE["calls"] if c["scenario"] == scenario][index]["stdout"]


def line(stamp, program="prog", pid=7, severity="INFO", message="hello", code=0, buffer="slog", tid=1):
    return f"{stamp}  {program}.{pid}  {buffer}  {tid}  {code}  SLOG2_{severity}  {message}"


# ---- real lines ------------------------------------------------------------------------------
def test_a_real_listing_is_read_into_records_with_every_field():
    records = parse_log(captured("idle_system", 3))  # every line the target has from the disk driver
    assert len(records) >= 20 and all(r.program == "devb_eide" and r.pid > 0 for r in records)
    first = next(r for r in records if r.severity == "warning")
    assert (first.program, first.pid, first.code) == ("devb_eide", 65544, 0)
    assert first.stamp.startswith("Dec 0") and first.message.startswith("PCI WARN [65544]: _pci_")
    assert {r.severity for r in records} == {"info", "warning", "error"}


def test_the_programs_own_event_code_and_its_pid_are_read_from_the_sample_lines():
    records = [r for r in parse_log(captured("running", 0)) if r.program == "log_writer"]
    assert {(r.severity, r.code) for r in records} >= {("error", 1), ("warning", 1), ("info", 1), ("info", 2)}
    assert len({r.pid for r in records}) == 1 and all(r.pid > 0 for r in records)


def test_every_line_of_the_real_noisy_listing_is_read_none_is_dropped():
    raw = captured("idle_system", 4)  # the plain listing as the baseline recorded it, without -S so no severity word
    assert parse_log(raw) == []       # it lacks the format the tool asks for: nothing is guessed from it
    noisy = captured("idle_system", 2)
    assert len(parse_log(noisy)) == len([l for l in noisy.splitlines() if l.strip()])


# ---- built cases ---------------------------------------------------------------------------------
def test_a_process_field_with_a_buffer_set_suffix_still_gives_the_program_and_pid():
    [record] = parse_log(line("Dec 04 08:04:33.142", program="sshd_session", pid="66342914..1"))
    assert (record.program, record.pid) == ("sshd_session", 66342914)


def test_a_program_name_that_contains_dots_keeps_them():
    [record] = parse_log(line("Dec 04 08:04:33.142", program="my.app.v2", pid=12))
    assert (record.program, record.pid) == ("my.app.v2", 12)


def test_text_that_continues_a_message_on_the_next_line_is_joined_to_it():
    text = line("Dec 04 08:04:33.142", message="first part") + "\n  second part\n" + line("Dec 04 08:04:34.000", message="next")
    records = parse_log(text)
    assert [r.message for r in records] == ["first part / second part", "next"]


def test_lines_that_are_not_records_are_ignored_and_never_raise():
    assert parse_log("") == [] and parse_log("garbage\n\n   \nSLOG2_ERROR only") == []
    assert parse_log(line("Dec 04 08:04:33.142", message="")) [0].message == ""


def test_records_are_sorted_by_time_and_equal_times_keep_their_order():
    text = "\n".join([line("Dec 04 08:00:02.000", message="c"), line("Dec 04 08:00:01.000", message="a"),
                      line("Dec 04 08:00:01.000", message="b"), line("Dec 03 23:59:59.999", message="old")])
    assert [r.message for r in parse_log(text)] == ["old", "a", "b", "c"]


def test_a_new_month_sorts_after_the_old_one_within_a_year():
    assert order_key("Nov 30 23:59:59.999") < order_key("Dec 01 00:00:00.000")
    assert order_key("Dec 04 08:04:44.084") < order_key("Dec 04 08:04:44.085")


@pytest.mark.parametrize("severity,rank", [("SHUTDOWN", 0), ("ERROR", 2), ("WARNING", 3), ("NOTICE", 4), ("INFO", 5), ("DEBUG2", 7)])
def test_severity_words_rank_from_most_to_least_serious(severity, rank):
    [record] = parse_log(line("Dec 04 08:04:33.142", severity=severity))
    assert record.rank == rank and record.severity == severity.lower()


def test_numbers_and_addresses_are_blanked_so_lines_that_differ_only_in_them_are_one_kind():
    a = parse_log(line("Dec 04 08:04:33.142", message="attach 0x3f4 failed, retry 12"))[0]
    b = parse_log(line("Dec 04 08:04:34.142", message="attach 0x1f0 failed, retry 13"))[0]
    assert a.pattern == b.pattern == "attach # failed, retry #"


# ---- the cursor ------------------------------------------------------------------------------
def records(*stamps):
    return [Record(s, "p", 1, "info", 0, f"m{i}") for i, s in enumerate(stamps)]


def test_a_cursor_names_the_last_time_and_how_many_records_share_it():
    assert make_cursor(records("Dec 04 08:00:01.000", "Dec 04 08:00:02.000", "Dec 04 08:00:02.000")) == "Dec 04 08:00:02.000#2"
    assert make_cursor([]) is None


def test_a_cursor_is_read_back_and_a_malformed_one_is_refused():
    assert parse_cursor("Dec 04 08:00:02.000#2") == ("Dec 04 08:00:02.000", 2)
    for bad in ("", "Dec 04 08:00:02#2", "Dec 04 08:00:02.000", "2026-12-04T08:00:02.000#2", "Dec 04 08:00:02.000#x"):
        assert parse_cursor(bad) is None


def test_only_records_after_the_cursor_come_back():
    log = records("Dec 04 08:00:01.000", "Dec 04 08:00:02.000", "Dec 04 08:00:03.000", "Dec 04 08:00:04.000")
    assert [r.message for r in after_cursor(log, ("Dec 04 08:00:02.000", 1))] == ["m2", "m3"]
    assert after_cursor(log, ("Dec 04 08:00:04.000", 1)) == []


def test_records_written_in_the_same_millisecond_as_the_cursor_are_not_lost_or_repeated():
    log = records("Dec 04 08:00:01.000", "Dec 04 08:00:02.000", "Dec 04 08:00:02.000")
    cursor = make_cursor(log)                      # two records at :02.000 have been seen
    assert after_cursor(log, parse_cursor(cursor)) == []
    log += records("Dec 04 08:00:02.000")          # a third arrives in that same millisecond
    assert [r.message for r in after_cursor(log, parse_cursor(cursor))] == ["m0"]
    log += records("Dec 04 08:00:03.000")
    assert len(after_cursor(log, parse_cursor(cursor))) == 2


def test_a_cursor_from_before_the_oldest_record_returns_everything():
    log = records("Dec 04 08:00:05.000", "Dec 04 08:00:06.000")
    assert len(after_cursor(log, ("Dec 04 07:00:00.000", 1))) == 2


# ---- the time window ---------------------------------------------------------------------------------
from qnx_dev_assistant.qnx.slog2 import (  # noqa: E402
    parse_clock_and_processes, parse_window, split_process, stamp_of_start, start_of_cursor, window_start,
)


def test_the_window_start_is_the_targets_clock_minus_the_seconds_asked_for():
    assert window_start("12 04 10:03:35", 5) == "12 04 10:03:30"
    assert window_start("12 04 00:00:03", 5) == "12 03 23:59:58"      # back across midnight
    assert window_start("03 01 00:00:03", 5) == "02 29 23:59:58"      # and across a leap day: the log has no year
    assert window_start("12 04 10:03:35", -4) == "12 04 10:03:35"     # never forward


@pytest.mark.parametrize("bad", ["", "garbage", "12 04 10:03", "13 04 10:03:35", "12 32 10:03:35", "Dec 04 10:03:35"])
def test_a_clock_that_is_not_a_time_gives_no_window(bad):
    assert window_start(bad, 5) is None


def test_a_cursor_gives_the_window_start_of_its_own_second_and_a_start_reads_back_as_a_log_time():
    assert start_of_cursor("Dec 04 08:04:44.084") == "12 04 08:04:44"
    assert start_of_cursor("Foo 04 08:04:44.084") is None
    assert stamp_of_start("12 04 08:04:44") == "Dec 04 08:04:44" and stamp_of_start("nonsense") is None


def test_the_window_commands_answer_is_read_into_serious_lines_counts_and_what_came_before():
    text = "\n".join(["E 20", "T 0",
                      "L " + line("Dec 04 09:37:41.161", "demo", 99, "ERROR", "boom", 7),
                      "C 3 demo.99 SLOG2_INFO", "C 40 io_usb_otg.282643 SLOG2_NOTICE", "C 1 demo.99..1 SLOG2_INFO", "junk", "C x y"])
    window = parse_window(text)
    assert window.earlier == 20 and not window.cut and [(r.program, r.severity, r.message) for r in window.serious] == [("demo", "error", "boom")]
    assert window.counts == {("demo", 99, "info"): 4, ("io_usb_otg", 282643, "notice"): 40}


def test_a_cut_flag_and_an_empty_answer_are_read():
    assert parse_window("E 0\nT 1\n").cut and not parse_window("").cut and parse_window("").serious == []


def test_processes_that_started_before_the_window_are_the_old_ones_to_the_minute():
    clock, older = parse_clock_and_processes(
        "12 04 10:03:35\n  pid, start time\n  1,Dec 03 12:06\n 5,Dec 04 09:59\n 7,Dec 04 10:02\n 9,Dec 04 10:03\n 11,Nov 30 23:59\n bad row", "12 04 10:02:30")
    assert clock == "12 04 10:03:35" and older == {1, 5, 11}   # 7 started in the window's own minute: not taken for a service


def test_without_a_start_no_process_is_called_old_and_a_bad_clock_is_none():
    assert parse_clock_and_processes("12 04 10:03:35\n1,Dec 03 12:06")[1] == set()
    assert parse_clock_and_processes("nope")[0] is None and parse_clock_and_processes("")[0] is None


def test_the_process_column_splits_into_a_program_and_an_id():
    assert split_process("sshd_session.66342914..1") == ("sshd_session", 66342914)
    assert split_process("weird") == ("weird", 0)
