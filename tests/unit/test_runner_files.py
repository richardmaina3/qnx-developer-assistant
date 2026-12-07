"""The runner's stdout_file option: a command's output, byte for byte, in a file, with a cap.

It is how a binary core file comes off the target (the runner's normal text capture would damage it), so it is checked
with real processes: bytes that are not valid text, a cap, a timeout, and the replay and recording runners that stand in
for it in tests.
"""

import asyncio
import sys

import pytest

from qnx_dev_assistant.fixtures.scrub import scrub_fixture
from qnx_dev_assistant.qnx.replay import RecordingRunner, ReplayRunner
from qnx_dev_assistant.qnx.runner import CommandRunner

EVERY_BYTE = bytes(range(256)) * 40   # 10,240 bytes: NULs, invalid UTF-8, line-end bytes


def python(code):
    return [sys.executable, "-I", "-c", code]


def test_every_byte_arrives_exactly_and_the_text_result_is_empty(tmp_path):
    target = tmp_path / "out.bin"
    result = asyncio.run(CommandRunner().run(python("import sys; sys.stdout.buffer.write(bytes(range(256)) * 40)"), stdout_file=target))
    assert target.read_bytes() == EVERY_BYTE and result.stdout == "" and result.saved_bytes == len(EVERY_BYTE) and result.ok and not result.truncated


def test_the_cap_stops_the_file_and_says_so(tmp_path):
    target = tmp_path / "out.bin"
    result = asyncio.run(CommandRunner().run(python("import sys; sys.stdout.buffer.write(b'x' * 100000)"), stdout_file=target, max_output=4096))
    assert result.truncated and result.saved_bytes == 4096 and target.stat().st_size == 4096


def test_stderr_stays_text_and_the_exit_code_is_kept_when_the_output_goes_to_a_file(tmp_path):
    target = tmp_path / "out.bin"
    result = asyncio.run(CommandRunner().run(python("import sys; sys.stderr.write('boom'); sys.stdout.buffer.write(b'abc'); sys.exit(3)"), stdout_file=target))
    assert (result.returncode, result.stderr, result.saved_bytes, target.read_bytes()) == (3, "boom", 3, b"abc")


def test_a_command_that_times_out_leaves_a_closed_file_that_can_be_removed(tmp_path):
    target = tmp_path / "out.bin"
    result = asyncio.run(CommandRunner().run(python("import sys, time; sys.stdout.buffer.write(b'part'); sys.stdout.flush(); time.sleep(30)"), stdout_file=target, timeout=2))
    assert result.timed_out and target.read_bytes() == b"part"
    target.unlink()   # fails on Windows if the runner still holds the file open


def test_without_the_option_nothing_changes(tmp_path):
    result = asyncio.run(CommandRunner().run(python("print('hello')")))
    assert result.stdout.strip() == "hello" and result.saved_bytes == 0


def test_replay_writes_a_placeholder_of_the_recorded_length_up_to_a_small_limit(tmp_path):
    runner = ReplayRunner({"calls": [{"argv": ["tool", "x"], "returncode": 0, "stdout": "", "stderr": "", "saved_bytes": 3_400_000},
                                     {"argv": ["tool", "y"], "returncode": 0, "stdout": "", "stderr": "", "saved_bytes": 10}]})
    big, small = tmp_path / "big", tmp_path / "small"
    one = asyncio.run(runner.run(["tool", "x"], stdout_file=big))
    two = asyncio.run(runner.run(["tool", "y"], stdout_file=small))
    assert one.saved_bytes == 3_400_000 and big.stat().st_size == 4096 and two.saved_bytes == 10 and small.stat().st_size == 10


def test_replay_matches_a_host_program_by_its_name_when_its_arguments_hold_temporary_paths():
    calls = [{"argv": ["C:/sdp/bin/ntox86_64-gdb.EXE", "-batch", "old-temp-path/crash.core"], "returncode": 0, "stdout": "first", "stderr": ""},
             {"argv": ["C:/sdp/bin/ntox86_64-gdb.EXE", "-batch", "old-temp-path/crash.core"], "returncode": 0, "stdout": "second", "stderr": ""},
             {"argv": ["ssh", "alias", "echo ok"], "returncode": 0, "stdout": "ok\n", "stderr": ""}]
    runner = ReplayRunner({"calls": calls}, by_program=("ntox86_64-gdb",))
    first = asyncio.run(runner.run(["D:/elsewhere/ntox86_64-gdb.exe", "-batch", "new/crash.core"]))
    second = asyncio.run(runner.run(["/usr/bin/ntox86_64-gdb", "-batch", "other/crash.core"]))
    assert (first.stdout, second.stdout) == ("first", "second")   # in the order recorded, whatever the paths
    with pytest.raises(LookupError):   # a program not named in by_program must match exactly
        asyncio.run(ReplayRunner({"calls": calls}).run(["D:/elsewhere/ntox86_64-gdb.exe", "-batch", "new/crash.core"]))
    assert asyncio.run(runner.run(["ssh", "alias", "echo ok"])).stdout == "ok\n"   # other commands still match exactly


def test_recording_keeps_the_size_of_a_streamed_file_and_the_scrubber_keeps_it(tmp_path):
    recorder = RecordingRunner(CommandRunner())
    asyncio.run(recorder.run(python("import sys; sys.stdout.buffer.write(b'x' * 5000)"), stdout_file=tmp_path / "f"))
    assert recorder.calls[0]["saved_bytes"] == 5000 and recorder.calls[0]["stdout"] == ""
    scrubbed = scrub_fixture({"meta": {}, "calls": [{**recorder.calls[0], "argv": ["tool"]}]})
    assert scrubbed["calls"][0]["saved_bytes"] == 5000
