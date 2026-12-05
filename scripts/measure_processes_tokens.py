"""Measure how many tokens qnx_processes saves against the raw output of pidin.

It replays the process listings captured from a real QNX 8.0 target (tests/fixtures/processes-scenarios.json),
runs the tool on each, and counts tokens (with Anthropic's token-counting endpoint) for the plain ``pidin``
output an agent would otherwise read and for the result as the server sends it (compact JSON).

It needs an Anthropic API key in the environment variable ANTHROPIC_API_KEY and no QNX software or target:
only the captured listings are sent, and the key is never printed.

    python scripts/measure_processes_tokens.py [--model MODEL]

To capture the listings again from your own running target: python scripts/capture_fixture.py
processes-scenarios --processes target/samples
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from measure_build_tokens import DEFAULT_MODEL, Counter  # the token counter, shared with the build measurement

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx.replay import ReplayRunner, load_fixture
from qnx_dev_assistant.server.app import compact
from qnx_dev_assistant.tools.core import processes

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "processes-scenarios.json"


def scenarios(fixture: dict) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for call in fixture["calls"]:
        grouped.setdefault(call["scenario"], []).append(call)
    return grouped


async def main(model: str) -> int:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print("Set ANTHROPIC_API_KEY in the environment: it is only used to count tokens.", file=sys.stderr)
        return 2
    count = Counter(model, key)
    fixture = load_fixture(FIXTURE)
    print(f"{'situation':26} {'raw pidin':>10} {'result':>7} {'times fewer':>12}   (tokens)")
    for name, calls in scenarios(fixture).items():
        raw = next(c["stdout"] for c in calls if c["argv"][-1] == "pidin")
        tool = compact(processes.make(ToolContext(ReplayRunner({"calls": calls}), environ={})))
        result = await tool()
        raw_tokens, result_tokens = count(raw), count(result)
        print(f"{name:26} {raw_tokens:>10} {result_tokens:>7} {raw_tokens / result_tokens:>11.1f}x   {fixture['meta'].get('sdp_version', '')}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default=DEFAULT_MODEL, help="model whose tokenizer counts (default: %(default)s)")
    sys.exit(asyncio.run(main(parser.parse_args().model)))
