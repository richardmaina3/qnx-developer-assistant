# Contributing a tool

New tools arrive as pull requests. Please open an issue describing the use case first (use the "Tool proposal" template), and send one tool per pull request (the pull request template has the checklist).

## What a tool is
One module in `src/qnx_dev_assistant/tools/<toolset>/<tool>.py` that exports `SPEC`, a `ToolSpec` (see `spec.py`). The registry finds it by scanning the folder; there is no list to edit. `tools/core/doctor.py` is a complete example.

The spec must give: a `qnx_` name, a short description (400 characters at most), a safety class (`observe`, `build`, `deploy`, `destructive`), the **real QNX tooling it calls**, a success metric, and an example output. The generated tool page and the CI checks read the same spec.

## Rules enforced by tests
- **No shell and no direct subprocess.** Run everything through the command runner (`qnx/runner.py`) with an argument list. A lint test fails the build otherwise. Batch files count as a shell.
- **Constrained parameters.** Use the types in `validation.py` (`Identifier`, `Arch`, `TimeoutSeconds`, `TargetFile`, ...) and `confine_path` for paths. Remote commands on the target come only from the fixed templates in `qnx/ssh.py`; add a template there if you need a new one.
- **Treat target output as untrusted.** Wrap it with `qnx/output.py` before returning it.
- **Stay lean.** Descriptions short, results compact, defaults small. A token-budget test limits each tool and the total. The server sends results as compact JSON; to measure what a tool saves against the raw output, see `scripts/measure_build_tokens.py` (needs an SDP) and `scripts/measure_processes_tokens.py` (replays captured listings); both need an Anthropic API key in `ANTHROPIC_API_KEY`.
- **Safety class honest.** Annotations are derived from it; destructive tools are off by default.

## Tests and fixtures
Every tool needs unit tests that replay **captured real output**:
```
python scripts/capture_fixture.py my-tool --templates uname pidin
```
This runs fixed commands on your running target and writes a scrubbed fixture to `tests/fixtures/` (paths, names, addresses and emails replaced; key material and tokens refused). Read the file before committing it. A test checks that every committed fixture is clean and records the SDP version.

Then regenerate the docs and schema snapshot, and run the tests:
```
python scripts/gen_tool_docs.py
python -m pytest
```

## Other expectations
- No QNX documentation, binaries or SDK files in the repository; read them from the user's local SDP at run time.
- New dependencies need a short justification in the pull request.
- Add a line to `Changelog.md`.
- Report security problems privately to the maintainer rather than in a public issue.
