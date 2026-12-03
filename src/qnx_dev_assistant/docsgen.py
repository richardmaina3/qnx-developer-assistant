"""Generate the per-tool reference pages from the tool specs, so docs cannot drift from code."""

from __future__ import annotations

from typing import Any

from .registry import discover
from .snapshot import tools_list_payload
from .spec import ToolSpec


def _params(schema: dict[str, Any]) -> str:
    props = schema.get("properties") or {}
    if not props:
        return "None.\n"
    required = set(schema.get("required") or [])
    rows = ["| Name | Type | Required | Description |", "|---|---|---|---|"]
    for name, p in props.items():
        # An optional parameter is {"anyOf": [<type>, {"type": "null"}]}: show the type itself.
        inner = next((o for o in p.get("anyOf", []) if o.get("type") != "null"), p)
        kind = inner.get("type", "")
        if "enum" in inner:
            kind = " or ".join(f"`{v}`" for v in inner["enum"])
        rows.append(f"| `{name}` | {kind} | {'yes' if name in required else 'no'} | {p.get('description', '')} |")
    return "\n".join(rows) + "\n"


def render(spec: ToolSpec, tool: dict[str, Any]) -> str:
    ann = tool.get("annotations", {})
    return f"""# {spec.name}

{spec.description}

- **Toolset:** `{spec.toolset}`
- **Safety class:** {spec.safety.name.lower()} (read-only: {ann.get('readOnlyHint')}, destructive: {ann.get('destructiveHint')})
- **QNX tooling it calls:** {', '.join(f'`{t}`' for t in spec.qnx_tooling)}

## Parameters
{_params(tool.get('inputSchema', {}))}
## Success metric
{spec.success_metric}

## Example output
```json
{spec.example_output or '(none yet)'}
```

*Generated from the tool spec by `scripts/gen_tool_docs.py`; do not edit by hand.*
"""


def render_all() -> dict[str, str]:
    """Map of file name to page text for every discovered tool."""
    payload = {t["name"]: t for t in tools_list_payload({"QNX_TOOLSETS": "all", "QNX_MAX_SAFETY": "destructive"})}
    return {f"{s.name}.md": render(s, payload[s.name]) for s in discover()}
