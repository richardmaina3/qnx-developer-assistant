import asyncio
import os
import subprocess
import sys
import time

import pytest

from qnx_dev_assistant.qnx.runner import CommandRunner, RunnerError, ShellRefused, check_argv

PY = sys.executable
CHILD = "import subprocess,sys,time;c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);{emit};time.sleep(60)"


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def wait_dead(pid: int, seconds: float = 5.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if not pid_alive(pid):
            return True
        time.sleep(0.2)
    return not pid_alive(pid)


def run(coro):
    return asyncio.run(coro)


def test_runs_and_captures_output():
    r = run(CommandRunner().run([PY, "-c", "import sys;print('hi');print('oops',file=sys.stderr);sys.exit(3)"]))
    assert r.stdout.strip() == "hi" and r.stderr.strip() == "oops"
    assert r.returncode == 3 and not r.ok and not r.timed_out


def test_stdin_is_delivered():
    r = run(CommandRunner().run([PY, "-c", "import sys;print(sys.stdin.read().upper())"], stdin=b"abc"))
    assert r.stdout.strip() == "ABC"


def test_environment_is_passed():
    env = dict(os.environ, QDA_TEST="42")
    r = run(CommandRunner().run([PY, "-c", "import os;print(os.environ['QDA_TEST'])"], env=env))
    assert r.stdout.strip() == "42"


def test_output_is_capped():
    r = run(CommandRunner().run([PY, "-c", "print('x'*1000000)"], max_output=1000))
    assert r.truncated and len(r.stdout) <= 1000


def test_timeout_kills_the_whole_tree():
    code = CHILD.format(emit="print(c.pid,flush=True)")
    r = run(CommandRunner().run([PY, "-c", code], timeout=2))
    assert r.timed_out and not r.ok
    child_pid = int(r.stdout.split()[0])
    assert wait_dead(child_pid), "grandchild survived the timeout"


def test_cancellation_kills_the_whole_tree(tmp_path):
    pidfile = tmp_path / "child.pid"
    code = CHILD.format(emit=f"open(r'{pidfile}','w').write(str(c.pid))")

    async def scenario():
        task = asyncio.create_task(CommandRunner().run([PY, "-c", code], timeout=60))
        for _ in range(50):
            await asyncio.sleep(0.2)
            if pidfile.exists() and pidfile.read_text():
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(scenario())
    assert wait_dead(int(pidfile.read_text())), "grandchild survived the cancellation"


@pytest.mark.parametrize("argv", [["cmd", "/c", "echo x"], ["C:\\Windows\\System32\\cmd.exe", "/c", "x"], ["powershell", "-c", "1"],
                                  ["bash", "-c", "x"], ["tool.bat"], ["C:\\x\\TOOL.CMD", "arg"]])
def test_shells_and_batch_files_are_refused(argv):
    with pytest.raises(ShellRefused):
        check_argv(argv)


def test_shell_allowed_only_when_explicit():
    assert check_argv(["cmd.exe", "/c", "x"], allow_shell=True)[0] == "cmd.exe"


@pytest.mark.parametrize("argv", ["echo hi", b"echo", [], ["ok", 3], ["ok", "a\x00b"]])
def test_bad_argv_is_rejected(argv):
    with pytest.raises(RunnerError):
        check_argv(argv)


def test_missing_executable_is_a_clear_error():
    with pytest.raises(RunnerError, match="not found"):
        run(CommandRunner().run(["definitely-not-a-real-program-qda"]))
