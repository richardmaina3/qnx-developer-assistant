"""Schema changes and doc drift must be deliberate: regenerate with scripts/gen_tool_docs.py."""

import json
from pathlib import Path

from qnx_dev_assistant.docsgen import render_all
from qnx_dev_assistant.snapshot import tools_list_payload

ROOT = Path(__file__).resolve().parents[2]
HINT = "run `python scripts/gen_tool_docs.py` and commit the result if the change is intended"


def test_tools_list_matches_the_committed_snapshot():
    expected = json.loads((ROOT / "tests" / "snapshots" / "tools_list.json").read_text(encoding="utf-8"))
    actual = json.loads(json.dumps(tools_list_payload(), sort_keys=True))
    assert actual == expected, f"tool definitions changed: {HINT}"


def test_generated_tool_reference_is_up_to_date():
    for name, text in render_all().items():
        path = ROOT / "docs" / "tool-reference" / name
        assert path.exists(), f"{name} missing: {HINT}"
        assert path.read_text(encoding="utf-8").replace("\r\n", "\n") == text, f"{name} is stale: {HINT}"


def test_every_tool_page_names_the_qnx_tooling():
    for name, text in render_all().items():
        assert "QNX tooling it calls" in text and "Success metric" in text, name


def test_an_optional_enum_parameter_shows_its_values_in_the_reference():
    from qnx_dev_assistant.docsgen import render_all

    row = next(line for line in render_all()["qnx_build.md"].splitlines() if line.startswith("| `arch`"))
    assert "`x86_64` or `aarch64le`" in row and "One architecture" in row
