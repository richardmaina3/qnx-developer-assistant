"""Measure how many tokens qnx_build's result saves against the output of make.

It generates test projects in QNX's recursive-make layout, builds each one with the real SDP, and
counts tokens (with Anthropic's token-counting endpoint) for:

  * what make prints, once per architecture and added together (the same ground the result covers),
  * what a plain top-level ``make`` prints (it stops at the first failing architecture),
  * the qnx_build result as the server sends it (compact JSON).

It needs a QNX SDP install and an Anthropic API key in the environment variable ANTHROPIC_API_KEY.
Only the compiler output of the generated projects is sent, and the key is never printed.

    python scripts/measure_build_tokens.py [--model MODEL]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx.runner import CommandRunner
from qnx_dev_assistant.qnx.sdp_env import SdpNotFound, find_tool
from qnx_dev_assistant.server.app import compact
from qnx_dev_assistant.tools.core import build

DEFAULT_MODEL = "claude-sonnet-4-6"
COUNT_URL = "https://api.anthropic.com/v1/messages/count_tokens"

RECURSE = """\
ifndef QRECURSE
QRECURSE=recurse.mk
ifdef QCONFIG
QRDIR=$(dir $(QCONFIG))
endif
endif
include $(QRDIR)$(QRECURSE)
"""
COMMON = """\
ifndef QCONFIG
QCONFIG=qconfig.mk
endif
include $(QCONFIG)

NAME=live
%s
include $(MKFILES_ROOT)/qtargets.mk
"""
HELLO = '#include <stdio.h>\nint main(void) {\n    printf("Hello QNX!\\n");\n    return 0;\n}\n'


@dataclass(frozen=True)
class Scenario:
    name: str
    group: str
    sources: dict[str, str]
    extra_common: str = ""
    use_file: bool = True
    note: str = field(default="", compare=False)


def module(i: int, bad: bool = False) -> str:
    body = (
        "#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n\n"
        f"static int table_{i}[8] = {{1, 2, 3, 4, 5, 6, 7, 8}};\n\n"
        f"int work_{i}(int n) {{\n    int total = 0;\n    for (int k = 0; k < 8; k++) {{\n"
        f"        total += table_{i}[k] * n;\n    }}\n"
    )
    if bad:
        body += "    total += missing_helper(n);\n"
    return body + f'    printf("module {i}: %d\\n", total);\n    return total;\n}}\n'


def eight_files() -> dict[str, str]:
    main = ("#include <stdio.h>\n" + "".join(f"int work_{i}(int);\n" for i in range(1, 8))
            + "int main(void) {\n    int sum = 0;\n" + "".join(f"    sum += work_{i}({i});\n" for i in range(1, 8))
            + '    printf("%d\\n", sum);\n    return 0;\n}\n')
    return {"main.c": main, **{f"mod{i}.c": module(i, bad=(i == 5)) for i in range(1, 8)}}


def many_errors() -> str:
    """Eight functions that return an undeclared name, five of them with an unused variable."""
    functions = "".join(
        f"int f{i}(void) {{\n" + (f"    int unused_{i};\n" if i <= 5 else "") + f"    return undefined_name_{i};\n}}\n"
        for i in range(1, 9))
    return "#include <stdio.h>\n" + functions + 'int main(void) {\n    printf("x\\n");\n    return 0;\n}\n'


def long_name(tag: str, i: int) -> str:
    return f"{tag}_a_rather_long_identifier_name_that_goes_on_and_on_to_use_up_the_message_limit_{i}_" + "x" * 60


def different_per_architecture() -> str:
    """Every architecture fails with its own long messages, past every cap the tool applies."""
    def side(tag: str) -> str:
        return "".join(
            f"int e_{tag}_{i}(void) {{\n    int {long_name(tag + 'w', i)};\n    return {long_name(tag + 'e', i)};\n}}\n"
            for i in range(1, 8))
    return ("#include <stdio.h>\n#ifdef __x86_64__\n" + side("x") + "#else\n" + side("a") + "#endif\n"
            + 'int main(void) {\n    printf("x\\n");\n    return 0;\n}\n')


SCENARIOS = [
    Scenario("clean build", "one file", {"live.c": HELLO}),
    Scenario("compile error", "one file",
             {"live.c": '#include <stdio.h>\nint main(void) {\n    int x = undefined_thing;\n    return 0\n}\n'}),
    Scenario("link error", "one file", {"live.c": 'void missing_fn(void);\nint main(void) {\n    missing_fn();\n    return 0;\n}\n'}),
    Scenario("missing .use file", "one file", {"live.c": HELLO}, use_file=False),
    Scenario("Linux-only link flag", "one file", {"live.c": HELLO}, extra_common="LDFLAGS+=-lpthread\n"),
    Scenario("warning only", "one file",
             {"live.c": '#include <stdio.h>\nint main(void) {\n    int unused_variable;\n    printf("hi\\n");\n    return 0;\n}\n'}),
    Scenario("8 files, 1 error", "larger", eight_files()),
    Scenario("8 errors, 13 warnings", "larger", {"live.c": many_errors()}),
    Scenario("largest result", "larger", {"live.c": different_per_architecture()}),
]


def write_project(root: Path, scenario: Scenario) -> None:
    root.mkdir()
    (root / "Makefile").write_text("LIST=OS\n" + RECURSE)
    (root / "common.mk").write_text(COMMON % scenario.extra_common)
    if scenario.use_file:
        (root / "live.use").write_text("Use message for live\n")  # QNX's makefiles need NAME.use
    for name, text in scenario.sources.items():
        (root / name).write_text(text)
    (root / "nto").mkdir()
    (root / "nto" / "Makefile").write_text("LIST=CPU\n" + RECURSE)
    for cpu, variant in (("x86_64", "o"), ("aarch64", "o-le")):
        (root / "nto" / cpu / variant).mkdir(parents=True)
        (root / "nto" / cpu / "Makefile").write_text("LIST=VARIANT\n" + RECURSE)
        (root / "nto" / cpu / variant / "Makefile").write_text("include ../../../common.mk\n")


def remove_build_products(root: Path) -> None:
    for makefile in root.glob("nto/*/*/Makefile"):
        for item in makefile.parent.iterdir():
            if item.is_file() and item.name != "Makefile":
                item.unlink()


class Counter:
    """Token counts from the API, less the fixed cost of a request with one character."""

    def __init__(self, model: str, key: str) -> None:
        self.model, self.key = model, key
        self.overhead = self._raw(".")

    def _raw(self, text: str) -> int:
        body = json.dumps({"model": self.model, "messages": [{"role": "user", "content": text}]}).encode()
        request = urllib.request.Request(
            COUNT_URL, data=body,
            headers={"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return int(json.loads(response.read())["input_tokens"])
        except urllib.error.HTTPError as exc:  # never echo headers: they hold the key
            raise SystemExit(f"the token-counting request failed: HTTP {exc.code}") from None

    def __call__(self, text: str) -> int:
        return self._raw(text) - self.overhead


async def measure(scenario: Scenario, workspace: Path, count: Counter) -> dict[str, int | str]:
    root = workspace / "live"
    write_project(root, scenario)
    ctx = ToolContext(CommandRunner(), workspace=workspace)
    env = await ctx.sdp_env()
    make_exe = find_tool(env, "make")
    if not make_exe:
        raise SystemExit("make was not found on the SDP path")
    per_arch = []
    for folder in ("x86_64", "aarch64"):
        run = await ctx.runner.run([make_exe, "-C", f"nto/{folder}"], cwd=root, env=env, timeout=240)
        per_arch.append(run.stderr + "\n" + run.stdout)
    remove_build_products(root)
    top = await ctx.runner.run([make_exe], cwd=root, env=env, timeout=240)
    remove_build_products(root)
    sent = await compact(build.make(ctx))(project="live")
    pretty = json.dumps(json.loads(sent), indent=2, ensure_ascii=False)
    texts = {"raw": "\n".join(per_arch), "top": top.stderr + "\n" + top.stdout, "compact": sent, "pretty": pretty}
    row: dict[str, int | str] = {"status": json.loads(sent)["status"]}
    for label, text in texts.items():
        row[label] = count(text)
    return row


def report(rows: list[tuple[Scenario, dict[str, int | str]]]) -> None:
    print(f"{'scenario':24} {'build':7} {'make, both archs':>17} {'plain make':>11} {'result':>7} {'vs both':>8} {'vs plain':>9} {'vs pretty':>10}")
    group = ""
    for scenario, row in rows:
        if scenario.group != group:
            group = scenario.group
            print(f"-- {group}")
        raw, top, small, pretty = (int(row[k]) for k in ("raw", "top", "compact", "pretty"))
        print(f"{scenario.name:24} {row['status']:7} {raw:>17} {top:>11} {small:>7} "
              f"{raw / small:>7.1f}x {top / small:>8.1f}x {1 - small / pretty:>9.0%}")
    print("\nAll counts are tokens. 'vs pretty' is how much compact JSON saves over indented JSON.")


async def main(model: str) -> int:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print("Set ANTHROPIC_API_KEY in the environment: it is only used to count tokens.", file=sys.stderr)
        return 2
    count = Counter(model, key)
    rows: list[tuple[Scenario, dict[str, int | str]]] = []
    for scenario in SCENARIOS:
        with tempfile.TemporaryDirectory(prefix="qda-tokens-") as tmp:
            try:
                rows.append((scenario, await measure(scenario, Path(tmp), count)))
            except SdpNotFound as exc:
                print(f"{exc}. Install the QNX SDP first (run qnx_doctor for help).", file=sys.stderr)
                return 2
    report(rows)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default=DEFAULT_MODEL, help="model whose tokenizer counts (default: %(default)s)")
    sys.exit(asyncio.run(main(parser.parse_args().model)))
