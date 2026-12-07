"""Measure how many tokens qnx_logs saves against the raw output of slog2info.

It replays the logs captured from a real QNX 8.0 target (tests/fixtures/logs-scenarios.json), runs the tool on
each situation, and counts tokens (with Anthropic's token-counting endpoint) for the plain ``slog2info`` output
an agent would otherwise read and for the result as the server sends it (compact JSON).

The raw listing in the fixture is cut at its first 500 lines (a real target holds over a thousand and the
number grows), so every figure here understates the saving.

It needs an Anthropic API key in the environment variable ANTHROPIC_API_KEY and no QNX software or target:
only the captured listings are sent, and the key is never printed.

    python scripts/measure_logs_tokens.py [--model MODEL]

To capture the listings again from your own running target: python scripts/capture_fixture.py
logs-scenarios --logs target/samples
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from measure_build_tokens import DEFAULT_MODEL, Counter  # the token counter, shared with the build measurement

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx.replay import ReplayRunner, load_fixture
from qnx_dev_assistant.server.app import compact
from qnx_dev_assistant.tools.core import logs

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "logs-scenarios.json"
RAN = {"ran_ok", "ran_fail", "ran_crash", "running", "poll"}  # scenarios where qnx_run started log_writer first
# (scenario, what the agent asks for, tool arguments, scenario holding the raw listing it would otherwise read)
SITUATIONS = (
    ("idle_system", "the system, nothing of yours running", {}, "idle_system"),
    ("idle_system", "one noisy source (io_sock)", {"program": "io_sock"}, "idle_system"),
    ("ran_ok", "a program ran and worked", {}, "ran_ok"),
    ("ran_fail", "a program failed, its reason is in the log", {}, "ran_ok"),
    ("running", "a running program, by process id", {"pid": None}, "running"),
)


def _dt(text: str) -> datetime:
    return datetime.strptime("2000 " + text, "%Y %m %d %H:%M:%S")


def elapsed_seconds(calls: list[dict]) -> float:
    """How long the run had been going when the recorded call was made, worked out from the recorded clock and window start."""
    clock = next(c for c in calls if c["argv"][-1].startswith("date "))
    awk = next(c for c in calls if "awk -v s=" in c["argv"][-1])
    start = re.search(r"awk -v s='([^']+)'", awk["argv"][-1]).group(1)
    return (_dt(clock["stdout"].splitlines()[0].strip()) - _dt(start)).total_seconds() - logs.MARGIN_S


async def main(model: str) -> int:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print("Set ANTHROPIC_API_KEY in the environment: it is only used to count tokens.", file=sys.stderr)
        return 2
    count = Counter(model, key)
    fixture = load_fixture(FIXTURE)
    print(f"{'situation':44} {'raw (500 lines)':>16} {'result':>7} {'times fewer':>12}   (tokens)")
    for scenario, label, arguments, raw_scenario in SITUATIONS:
        calls = [c for c in fixture["calls"] if c["scenario"] == scenario]
        raw = next(c["stdout"] for c in fixture["calls"] if c["scenario"] == raw_scenario and c["argv"][-1] == "slog2info")
        if "pid" in arguments:
            arguments = {"pid": int(re.search(r'\."?(\d+)"', next(c for c in calls if "grep -F" in c["argv"][-1])["argv"][-1]).group(1))}
        ctx = ToolContext(ReplayRunner({"calls": calls}), environ={})
        if scenario in RAN:
            ctx.note_run("x86_64", 0.0)
            logs.CLOCK = lambda seconds=elapsed_seconds(calls): seconds
        result = await compact(logs.make(ctx))(**arguments)
        raw_tokens, result_tokens = count(raw), count(result)
        print(f"{label:44} {raw_tokens:>16} {result_tokens:>7} {raw_tokens / result_tokens:>11.1f}x   {fixture['meta'].get('sdp_version', '')}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default=DEFAULT_MODEL, help="model whose tokenizer counts (default: %(default)s)")
    sys.exit(asyncio.run(main(parser.parse_args().model)))
