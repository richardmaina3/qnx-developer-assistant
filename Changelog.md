# Changelog

## [Unreleased]
- Added `qnx_build`: builds a QNX project with the SDP's `make` and `qcc` for x86_64 and aarch64le (one `make` per architecture), returning the binaries or the first errors with file and line, with identical messages listed once; refuses folders outside the workspace; stops a build that runs too long and ends the whole `make` and compiler tree
- Added a data-driven explanation lookup (`explanations/build.json`): `qnx_build` explains `sys/epoll.h`, `linux/` headers, `-lpthread`, `-lrt` and `-ldl` (which do not exist on QNX), a missing `<name>.use` file and undefined references; a test replays every entry against the real captured message it cites
- `capture_fixture.py --build <project>` runs `qnx_build` on a copy of a real project for each scenario and records what `make` and `qcc` print; `tests/fixtures/build-scenarios.json` holds the result
- The generated tool reference shows the type of optional parameters
- Added the initial package: command runner (argument lists only, timeouts, output caps, process-tree kill), output sanitiser, validation types, fixed ssh templates and SDP environment capture
- Added the tool registry (toolsets, exclusions, safety cap, degraded doctor-only mode), the stdio server, `--check` and `--list-toolsets`
- Added `qnx_doctor`: checks configuration, SDP environment and version, ssh reachability, target release and the target's boot log
- Added fixture capture and scrubbing tools, a first fixture captured from QNX 8.0.0 on QEMU, generated tool reference pages, a schema snapshot test, a token-budget estimate test and a no-shell lint
- Added CI workflow, README with evidence table and the MCP Inspector try-out, and CONTRIBUTING
- README records the clients tested (Claude Code CLI and VS Code extension, GitHub Copilot Chat in VS Code) and the working `.mcp.json` configuration
- README gains clone and install steps with a check command, guidance that environment variables belong in the client's server entry (with `.mcp.json`, Claude Code CLI and Inspector examples), and a CI badge
- Added bug report and tool proposal issue templates and a pull request template
- CI workflow moved to `actions/checkout@v7` and `actions/setup-python@v7`
- `qnx_doctor` no longer mentions project-plan wording in its docstring or output
- `qnx_doctor` names the cause of an ssh failure (MAC mismatch, no usable key, nothing listening, unknown alias) and prints the fix as steps for the user; it flags a corrupted `/data` from the boot log, a target release that differs from the SDP, and gives concrete steps for configuration errors
- The doctor's ssh probe now logs at INFO, because the default ERROR level hides "Corrupted MAC on input"
- `capture_fixture.py --failures` records real ssh failures induced on the host; `tests/fixtures/target-failures.json` holds them
- ssh now runs from the temporary folder: with Git for Windows' ssh and a `UserKnownHostsFile NUL` line in the SSH config, ssh wrote a file named `NUL` into the server's working folder
- Project named QNX Developer Assistant
- Initial project setup
- Added `Architecture.md` (planned design) and this changelog
- Architecture: corrected the supported host list (Windows 11 and Linux; macOS is not supported by the SDP) and recorded the host-support approach
- Architecture: recorded the client, SDK, transport, security and extensibility decisions (Claude Code and VS Code, Python with the official `mcp` SDK, stdio only, tool registry with safety classes and a degraded doctor-only mode on configuration errors)
- Architecture: recorded the planned tools (doctor, build, run, processes, logs, new project), the embedded-explanations approach and the evaluation approach
- Architecture: recorded the evaluation isolation approach (isolated agent sandboxes, fresh isolated evaluator sessions, deterministic checker as the primary measure)
- Architecture: recorded the target-access decision (SSH alias with key auth), the running-target assumption, SDP environment discovery and the single command-runner seam; noted the Windows QEMU stop caveat
