"""Capture real output from your running QNX target into a scrubbed test fixture.

    python scripts/capture_fixture.py target-basic
    python scripts/capture_fixture.py my-tool --templates uname pidin
    python scripts/capture_fixture.py build-scenarios --build <path to a QNX project>
    python scripts/capture_fixture.py run-scenarios --run target/samples
    python scripts/capture_fixture.py run-scenarios-aarch64 --run target/samples --arch aarch64le   # needs QNX_TARGET_ALIAS_AARCH64
    python scripts/capture_fixture.py target-basic-aarch64 --arch aarch64le
    python scripts/capture_fixture.py signals --signals target/samples
    python scripts/capture_fixture.py processes-scenarios --processes target/samples
    python scripts/capture_fixture.py logs-scenarios --logs target/samples

Only the fixed ssh templates in qnx_dev_assistant.qnx.ssh are run (with --build, the build
runs on a temporary copy of the project; with --run, the sample programs are copied to /tmp
on the target and deleted again afterwards). Output is truncated,
scrubbed (paths, names, addresses, emails; key material and tokens are refused) and
verified clean before anything is written. Review the file before you commit it.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from qnx_dev_assistant.fixtures.capture import (
    DEFAULT_TEMPLATES, SIGNAL_SCENARIOS, capture_build, capture_failures, capture_logs, capture_processes, capture_realtime, capture_run, capture_target, write_fixture,
)
from qnx_dev_assistant.fixtures.scrub import ScrubError
from qnx_dev_assistant.qnx.runner import CommandRunner

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="fixture name, written to tests/fixtures/<name>.json")
    parser.add_argument("--templates", nargs="+", default=list(DEFAULT_TEMPLATES), help="ssh templates to run")
    parser.add_argument("--arch", choices=("x86_64", "aarch64le"), default="x86_64",
                        help="the target to capture from: x86_64 (QNX_TARGET_ALIAS) or aarch64le (QNX_TARGET_ALIAS_AARCH64 must be set); "
                             "applies to the default capture and to --run, which then uses the aarch64 scenarios and the programs built "
                             "for aarch64le")
    parser.add_argument("--max-lines", type=int, default=200, help="keep at most this many lines per stream")
    parser.add_argument("--failures", action="store_true",
                        help="instead record the ssh failures that can be induced on the host (wrong MAC, no key, "
                             "nothing listening, unknown alias); the target is not changed")
    parser.add_argument("--build", metavar="PROJECT",
                        help="instead run qnx_build on a copy of this QNX project (a folder with a Makefile and nto/) "
                             "for each scenario in BUILD_SCENARIOS; your project is not changed")
    parser.add_argument("--run", metavar="SAMPLES",
                        help="instead run qnx_run on your running target for each scenario in RUN_SCENARIOS, using the built "
                             "projects in this samples folder (target/samples); the programs are copied to /tmp on the "
                             "target and removed afterwards")
    parser.add_argument("--signals", metavar="SAMPLES",
                        help="instead run qnx_run on your running target with run_modes raising each signal that ends a program "
                             "(SIGNAL_SCENARIOS), to record the exit status each one gives; the program is copied to /tmp on the "
                             "target and removed afterwards")
    parser.add_argument("--realtime", action="store_true",
                        help="instead write and build the real-time template, and run it on your running target (--arch chooses which) "
                             "five times at priority 60 and five at 5, alternating, to record how late its wake-ups are; the "
                             "program is copied to /tmp on the target and removed afterwards")
    parser.add_argument("--processes", metavar="SAMPLES",
                        help="instead record the process listing on your running target for each scenario in PROCESS_SCENARIOS, "
                             "starting the built sample programs in this folder (target/samples) in the background; they are "
                             "copied to /tmp on the target and removed afterwards")
    parser.add_argument("--logs", metavar="SAMPLES",
                        help="instead record the system log on your running target for each scenario in LOG_SCENARIOS, "
                             "starting the built log_writer sample in this folder (target/samples) in the background; it is "
                             "copied to /tmp on the target and removed afterwards (keeps up to 500 lines per stream)")
    args = parser.parse_args()
    try:
        if args.logs:
            fixture = asyncio.run(capture_logs(CommandRunner(), args.logs, max_lines=max(args.max_lines, 500)))
        elif args.processes:
            fixture = asyncio.run(capture_processes(CommandRunner(), args.processes, max_lines=args.max_lines))
        elif args.realtime:
            fixture = asyncio.run(capture_realtime(CommandRunner(), arch=args.arch, max_lines=args.max_lines))
        elif args.signals:
            fixture = asyncio.run(capture_run(CommandRunner(), args.signals, max_lines=args.max_lines, scenarios=SIGNAL_SCENARIOS))
        elif args.run:
            fixture = asyncio.run(capture_run(CommandRunner(), args.run, max_lines=args.max_lines, arch=args.arch))
        elif args.build:
            fixture = asyncio.run(capture_build(CommandRunner(), args.build, max_lines=args.max_lines))
        elif args.failures:
            fixture = asyncio.run(capture_failures(CommandRunner(), max_lines=args.max_lines))
        else:
            fixture = asyncio.run(capture_target(CommandRunner(), args.templates, max_lines=args.max_lines, arch=args.arch))
    except (ScrubError, ValueError) as exc:
        print(f"not written: {exc}", file=sys.stderr)
        return 1
    path = write_fixture(fixture, FIXTURES / f"{args.name}.json")
    print(f"wrote {path} ({len(fixture['calls'])} calls, meta {fixture['meta']}). Review it before committing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
