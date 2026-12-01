# Changelog

## [Unreleased]
- Added the package scaffold: command runner (argument lists only, timeouts, output caps, process-tree kill), output sanitiser, validation types, fixed ssh templates and SDP environment capture
- Added the tool registry (toolsets, exclusions, safety cap, degraded doctor-only mode), the stdio server, `--check` and `--list-toolsets`
- Added `qnx_doctor` (skeleton): checks configuration, SDP environment and target reachability
- Added fixture capture and scrubbing tools, a first fixture captured from QNX 8.0.0 on QEMU, generated tool reference pages, a schema snapshot test, a token-budget estimate test and a no-shell lint
- Added CI workflow, README with evidence table and the MCP Inspector try-out, and CONTRIBUTING
- README records the clients tested (Claude Code CLI and VS Code extension, GitHub Copilot Chat in VS Code) and the working `.mcp.json` configuration
- Project named QNX Developer Assistant
- Initial project setup
- Added `Architecture.md` (planned design) and this changelog
- Architecture: corrected the supported host list (Windows 11 and Linux; macOS is not supported by the SDP) and recorded the host-support approach
- Architecture: recorded the client, SDK, transport, security and extensibility decisions (Claude Code and VS Code, Python with the official `mcp` SDK, stdio only, tool registry with safety classes and a degraded doctor-only mode on configuration errors)
- Architecture: recorded the planned MVP tools (doctor, build, run, processes, logs, new project), the embedded-explanations approach and the evaluation approach
- Architecture: recorded the evaluation isolation approach (isolated agent sandboxes, fresh isolated evaluator sessions, deterministic checker as the primary measure)
- Architecture: recorded the target-access decision (SSH alias with key auth), the running-target MVP assumption, SDP environment discovery and the single command-runner seam; noted the Windows QEMU stop caveat
