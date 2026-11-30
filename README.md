# QNX Developer Assistant

An [MCP](https://modelcontextprotocol.io) server that lets an AI coding agent build, deploy, run and observe software on **QNX SDP 8.0** using the real QNX tooling. It is aimed at newcomers: students, early-career developers, and people arriving from FreeRTOS or Zephyr.

> **Status: work in progress.** Built during the QNX Global Hackathon (Nov 2 to Dec 15, 2026). See [Architecture.md](Architecture.md) for the design and [Changelog.md](Changelog.md) for what exists so far.

## What it will do
Six tools in the default `core` toolset, each calling real QNX tooling:

| Tool | Calls | Purpose |
|---|---|---|
| `qnx_doctor` | SDP environment, `ssh`, `pidin`, `slog2info` | Diagnose the host, SDP, SSH and target; print labelled fix commands |
| `qnx_build` | `make`, `qcc` | Build for x86_64 or aarch64le with a compact error summary |
| `qnx_run` | `ssh`, `chmod`, the built binary | Deploy to the target, run, return output and exit code |
| `qnx_processes` | `pidin` | List processes and explain QNX thread states |
| `qnx_logs` | `slog2info` | Filtered log triage |
| `qnx_new_project` | `qcc` | Start from QNX-specific templates (message passing, resource manager) |

## Requirements
- QNX SDP 8.0 (tested on 8.0.0) installed locally with the free QNX Everywhere license. This project never bundles QNX software or documentation.
- A QEMU target running QNX 8.0, reachable over SSH with key authentication through a host alias (default `qnx-qemu`).
- Python 3.11 or later. Windows 11 is the primary, tested host.

## Evidence of QNX use
To be filled in as tools are built: one row per tool naming the file, function, QNX command and a captured real output.

## Build and run instructions
To be written when the first tools run end to end.

## About the use of AI
This project was developed with substantial assistance from Claude (Anthropic) through Claude Code. The author directed the design, reviewed the work and takes responsibility for it.

## License
Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
