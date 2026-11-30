"""Regenerate docs/tool-reference/*.md from the tool specs, and the schema snapshot.

    python scripts/gen_tool_docs.py
"""

from __future__ import annotations

import json
from pathlib import Path

from qnx_dev_assistant.docsgen import render_all
from qnx_dev_assistant.snapshot import tools_list_payload

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    out = ROOT / "docs" / "tool-reference"
    out.mkdir(parents=True, exist_ok=True)
    for name, text in render_all().items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
        print("wrote", out / name)
    snap = ROOT / "tests" / "snapshots" / "tools_list.json"
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_text(json.dumps(tools_list_payload(), indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print("wrote", snap)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
