# Changelog

## [Unreleased]
- Project named QNX Developer Assistant
- Initial project setup
- Added `Architecture.md` (planned design) and this changelog
- Architecture: corrected the supported host list (Windows 11 and Linux; macOS is not supported by the SDP) and recorded the host-support approach
- Architecture: recorded the client, SDK, transport, security and extensibility decisions (Claude Code and VS Code, Python with the official `mcp` SDK, stdio only, tool registry with safety classes and a degraded doctor-only mode on configuration errors)
- Architecture: recorded the planned MVP tools (doctor, build, run, processes, logs, new project), the embedded-explanations approach and the evaluation approach
- Architecture: recorded the evaluation isolation approach (isolated agent sandboxes, fresh isolated evaluator sessions, deterministic checker as the primary measure)
- Architecture: recorded the target-access decision (SSH alias with key auth), the running-target MVP assumption, SDP environment discovery and the single command-runner seam; noted the Windows QEMU stop caveat
