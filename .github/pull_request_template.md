## What this changes

## Why

## Checklist
- [ ] One tool (or one focused change) per pull request, with the issue linked
- [ ] The tool calls real QNX tooling and its spec names it
- [ ] No shell and no direct subprocess: it uses the command runner and the validation types
- [ ] Unit tests replay captured real output; fixtures were scrubbed and reviewed
- [ ] `python scripts/gen_tool_docs.py` was run and the generated docs and snapshot are committed
- [ ] `python -m pytest` passes
- [ ] No QNX documentation, binaries or SDK files were added
- [ ] A line was added to `Changelog.md`
