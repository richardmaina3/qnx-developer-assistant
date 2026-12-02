# qnx_doctor

Check the QNX setup (SDP install and version, ssh key and alias, target reachable, target /data healthy) and say what to fix. Run it first, and whenever a QNX tool fails. Reads only; prints fix commands, never changes anything.

- **Toolset:** `core`
- **Safety class:** observe (read-only: True, destructive: False)
- **QNX tooling it calls:** `qnxsdp-env`, `qcc`, `make`, `ssh`, `uname`, `slog2info`

## Parameters
None.

## Success metric
Names the right cause and a working fix command for at least 5 of 6 known failure states; healthy passes in under 10 s.

## Example output
```json
{"status": "ok", "passed": ["config", "sdp", "target", "version", "data"], "problems": [], "info": {"sdp": "8.0", "target": "QNX 8.0.0"}}
```

*Generated from the tool spec by `scripts/gen_tool_docs.py`; do not edit by hand.*
