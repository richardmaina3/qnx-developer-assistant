# QNX Developer Assistant

[![CI](https://github.com/richardmaina3/qnx-developer-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/richardmaina3/qnx-developer-assistant/actions/workflows/ci.yml)

An [MCP](https://modelcontextprotocol.io) server that lets an AI coding agent build, deploy, run and observe software on **QNX SDP 8.0** using the real QNX tooling. It is aimed at newcomers: students, early-career developers, and people arriving from FreeRTOS or Zephyr.

> **Status: work in progress.** Built during the QNX Global Hackathon (Nov 2 to Dec 15, 2026). The command runner, tool registry, stdio server and the `qnx_doctor`, `qnx_build`, `qnx_run`, `qnx_processes`, `qnx_logs`, `qnx_new_project` and `qnx_docs` tools exist and are tested. See [Architecture.md](Architecture.md) and [Changelog.md](Changelog.md).

## Why this exists
QNX Everywhere is bringing a new audience to QNX. Many are first-timers or come from other RTOSs such as FreeRTOS and Zephyr, and their first hours go to the environment, not to QNX: loading the SDP environment, creating a QEMU target, getting key-based SSH working, and decoding errors that assume prior QNX knowledge. Setup friction is the first thing that can turn a newcomer away.

This project is a soft landing. One diagnostic call checks the setup and proposes fixes without changing anything. Agent-driven tools then handle the daily loop of building, deploying, running and observing, and the process tool explains blocked states such as `REPLY` and `RECEIVE` as the message passing they are. The use of agentic workflows is increasing, and this lowers the barrier for developers who work that way, so that more of them go on to build on QNX and join its community.

It is built to grow. More common workflows can be automated by adding tools. Tools arrive by pull request under a documented contract, in toolsets, with a safety class that keeps destructive tools off by default, and with tests that replay captured real QNX output.

What sets it apart:
- Real QNX tooling only: there is no shell and no arbitrary-command tool.
- Bad settings never fail silently.
- Context-aware tooling: this MCP server is built to minimize its context footprint.

## Tools
Seven tools in the default `core` toolset, each calling real QNX tooling:

| Tool | Status | Calls | Purpose |
|---|---|---|---|
| `qnx_doctor` | built | SDP environment, `qcc`, `make`, `ssh`, `uname`, `slog2info` | Diagnose the host, SDP and target; name the cause and print fix steps, never change anything |
| `qnx_build` | built | SDP environment, `make`, `qcc` | Build for x86_64 and aarch64le; return the binaries, or the first errors with file and line and a QNX hint |
| `qnx_run` | built | `ssh`, `timeout`, `slay`, `tail`, `slog2info`, `dumper`, `gdb` | Copy a built program to the target for its architecture (x86_64, or aarch64le with the optional second target) and run it, in the foreground or the background; return the exit code and output, name the signal when one ended the program (exit 129 to 159), return the warnings it logged, read from the system log in the same ssh login, and after a crash say where it crashed (function, file, line and variables, from the core file the target wrote, read with the SDP's `gdb`) |
| `qnx_processes` | built | `pidin` | List processes and threads, name the process each waiting thread waits on, and explain QNX thread states |
| `qnx_logs` | built | `slog2info` | What the target's system log recorded since your last run, without the noise: warnings and errors, plus a count of what new programs logged below that; one program's lines by name or process id; a cursor for new lines |
| `qnx_new_project` | built | `qcc`, `make` | Start from a template and build it for both architectures: a first program, a message-passing server and client, a resource manager that serves a `/dev` path, or a real-time measurement of priority scheduling |
| `qnx_docs` | built | the SDP's HTML help (`target/qnx/usr/help`) | Read the documentation installed with your SDP, offline: open a function or utility by name (summary, synopsis, description, errors), search all 5,000 pages, read one section in full; the search index lives in memory only, nothing is written to disk |

Per-tool pages are generated from the tool specs in [docs/tool-reference/](docs/tool-reference/).

## Requirements
- **QNX SDP 8.0**, tested on 8.0.0, installed with the free QNX Everywhere license. This project never bundles QNX software or documentation. The SDP is found at `QNX_SDP_ROOT`, or `~/qnx800` by default.
- A **QEMU target running QNX 8.0**, reachable over SSH with key authentication through a host alias (default `qnx-qemu`, or set `QNX_TARGET_ALIAS`). The alias used in testing:
  ```
  Host qnx-qemu
      HostName 127.0.0.1
      Port 2222
      User root
      MACs hmac-sha2-256
      IdentityFile <path to your key>
      IdentitiesOnly yes
  ```
  `MACs hmac-sha2-256` is required with Windows OpenSSH against the QNX 8.0.0 sshd (without it the connection fails with "Corrupted MAC on input").
- Optionally, a **second QEMU target running QNX 8.0 on aarch64**: `qnx_run` then sends each program to the target for its architecture. See [docs/guides/aarch64-target.md](docs/guides/aarch64-target.md). Without it everything works with the x86_64 target alone.
- **Python 3.11 or later.** Tested on Windows 11 with Python 3.13. Linux is supported by design; the unit tests also run in CI on Linux but the tool has not been run against a target from Linux yet.

## Install and connect
Run these from a terminal. Installing takes about a minute.
```
git clone https://github.com/richardmaina3/qnx-developer-assistant.git
cd qnx-developer-assistant
python -m venv <somewhere outside synced folders>
<venv>\Scripts\python -m pip install -e ".[dev]"
```
On Linux use `<venv>/bin/python` wherever this page shows `<venv>\Scripts\python.exe`. Check the install before connecting any client (the last line should read `configuration OK`):
```
<venv>\Scripts\qnx-dev-assistant --check
```
Then connect it to **Claude Code** (tested with 2.1.332 on Windows) using the absolute path of that Python:
```
claude mcp add qnx-developer-assistant -- <venv>\Scripts\python.exe -m qnx_dev_assistant
```
Or use a workspace `.mcp.json`, which Claude Code and GitHub Copilot Chat in VS Code both read:
```json
{
  "mcpServers": {
    "qnx-developer-assistant": {
      "type": "stdio",
      "command": "<venv>\\Scripts\\python.exe",
      "args": ["-m", "qnx_dev_assistant"]
    }
  }
}
```
Then ask the agent to run `qnx_doctor`. The Claude Code CLI asks for approval of project servers in an interactive session first.

**Tested by the author:** Claude Code (CLI and the VS Code extension, both 2.1.332) and GitHub Copilot Chat in VS Code 1.148.0, using the workspace `.mcp.json` above: the doctor ran and returned a healthy result, and with a bad setting it returned the error and the valid values. The older `.vscode/mcp.json` format (`servers` key) was tried with Copilot Chat and the tools did not appear. Cursor and other clients are not tested and not claimed.

### Try it without an AI account
The MCP Inspector CLI can call the tools directly (tested with Inspector 2.5.0):
```
npx @modelcontextprotocol/inspector@2.5.0 --cli <venv>\Scripts\qnx-dev-assistant.exe --method tools/list
npx @modelcontextprotocol/inspector@2.5.0 --cli <venv>\Scripts\qnx-dev-assistant.exe --method tools/call --tool-name qnx_doctor
```

### Configuration (environment variables)
| Variable | Meaning |
|---|---|
| `QNX_TOOLSETS` | Comma list of toolsets (default `core`; `all` and `default` work) |
| `QNX_EXCLUDE_TOOLS` | Comma list of tool names to leave out |
| `QNX_MAX_SAFETY` | `observe`, `build`, `deploy` (default) or `destructive`; tools above it are not registered |
| `QNX_MAX_RUN_SECONDS` | The longest `qnx_run` may let a program run, 1 to 120 (default 60); the agent can ask for less, never more |
| `QNX_SDP_ROOT`, `QNX_TARGET_ALIAS` | SDP install folder; ssh host alias of the x86_64 target |
| `QNX_TARGET_ALIAS_AARCH64` | Optional: ssh host alias of an aarch64 target (no default; must differ from `QNX_TARGET_ALIAS`). See the [aarch64 guide](docs/guides/aarch64-target.md) |

**Set these in your client, not in your shell.** MCP clients start the server with a reduced environment, so variables exported in your terminal do not reach it. Put them in the server's entry (tested in Claude Code and GitHub Copilot Chat), for example in the workspace `.mcp.json`:
```json
"qnx-developer-assistant": {
  "type": "stdio",
  "command": "<venv>\\Scripts\\python.exe",
  "args": ["-m", "qnx_dev_assistant"],
  "env": { "QNX_TARGET_ALIAS": "my-board", "QNX_SDP_ROOT": "C:\\path\\to\\qnx800" }
}
```
With the Claude Code CLI: `claude mcp add qnx-developer-assistant -e QNX_TARGET_ALIAS=my-board -- <venv>\Scripts\python.exe -m qnx_dev_assistant`. With the Inspector, use a config file (`inspector.json`) and select the server:
```json
{ "mcpServers": { "qda": { "command": "<venv>\\Scripts\\qnx-dev-assistant.exe", "args": [], "env": { "QNX_TOOLSETS": "all" } } } }
```
```
npx @modelcontextprotocol/inspector@2.5.0 --cli --config inspector.json --server qda --method tools/list
```

A bad value never fails silently: the server starts in a degraded mode that exposes only `qnx_doctor`, which names the error and the valid choices. `qnx-dev-assistant --check` and `--list-toolsets` show the same without starting the server.

## Tests
```
python -m pytest                     # unit tests; replays real captured output, no SDP or target needed
QNX_RUN_INTEGRATION=1 python -m pytest   # also runs the live tests against your running target (the doctor, and the sample programs through qnx_run)
```
Tests that need a real SDP skip themselves when none is installed.

## Evidence of QNX use
| Tool | Code | QNX commands | Real captured output |
|---|---|---|---|
| `qnx_doctor` | [`tools/core/doctor.py`](src/qnx_dev_assistant/tools/core/doctor.py) | `qnxsdp-env`, `qcc`, `make`; `ssh` to the target for `uname`, `slog2info` | [`target-basic.json`](tests/fixtures/target-basic.json): `uname -a` reports `QNX ... 8.0.0 ... x86_64`; [`target-failures.json`](tests/fixtures/target-failures.json): real ssh errors |
| `qnx_build` | [`tools/core/build.py`](src/qnx_dev_assistant/tools/core/build.py) | `make`, `qcc` (QNX recursive make, `-Vgcc_ntox86_64`, `-Vgcc_ntoaarch64`) | [`build-scenarios.json`](tests/fixtures/build-scenarios.json): real `make` and `qcc` output for C and C++ projects, including errors that only happen on QNX |
| `qnx_run` | [`tools/core/run.py`](src/qnx_dev_assistant/tools/core/run.py), [`target/samples/`](target/samples/) | `ssh` to the target for `timeout -s KILL`, `slay`, `tail`; the samples use QNX message passing (`name_attach`, `MsgSend`, `MsgReceive`, `MsgReply`) | [`run-scenarios.json`](tests/fixtures/run-scenarios.json): exit codes, killed programs and lost output as the QNX 8.0 target reported them; [`signals.json`](tests/fixtures/signals.json): the exit status the target gave for each of the 31 signals; the `log_*` scenarios: a program that fails and prints nothing, with its reason read from slogger2 in the same call; [`run-scenarios-aarch64.json`](tests/fixtures/run-scenarios-aarch64.json): the same runs on the aarch64 target, including a message-passing client and server; [`crash-gdb.json`](tests/fixtures/crash-gdb.json) and the crash scenarios in these files: what the target's `dumper` and the SDP's `gdb` gave for a program that crashed, on both architectures |
| `qnx_new_project` | [`tools/core/new_project.py`](src/qnx_dev_assistant/tools/core/new_project.py), [`templates/`](src/qnx_dev_assistant/templates/) | the QNX recursive-make layout and `<name>.use` file; the templates call `name_attach`, `MsgReceive`, `MsgReply`, `name_open`, `MsgSend`, `resmgr_attach` with `iofunc`, and `timer_create` with `SIGEV_PULSE` and `MsgReceivePulse`; built with `qnx_build` (`make`, `qcc`) | [`test_new_project_live.py`](tests/unit/test_new_project_live.py): each template builds for x86_64 and aarch64le with no warnings and runs on the QNX 8.0 target (greeting and OS, a message exchanged, `/dev/<name>` read and written); [`realtime-experiment*.json`](tests/fixtures/realtime-experiment.json): 5 pairs of runs per target, the higher priority has the shorter p99 tail in all ([guide](docs/guides/real-time-measurements.md)) |
| `qnx_processes` | [`tools/core/processes.py`](src/qnx_dev_assistant/tools/core/processes.py) | `pidin` on the target, read for QNX thread states (`RECEIVE`, `SEND`, `REPLY`) and the process each waits on | [`processes-scenarios.json`](tests/fixtures/processes-scenarios.json): `pidin` listings captured while a message-passing server and clients ran |
| `qnx_logs` | [`tools/core/logs.py`](src/qnx_dev_assistant/tools/core/logs.py), [`target/samples/log_writer`](target/samples/log_writer) | `slog2info -S -t` on the target (QNX system logger, slogger2), cut with `awk`; `pidin` start times; the sample writes with `slog2_register` and `slog2f` | [`logs-scenarios.json`](tests/fixtures/logs-scenarios.json): the target's own log, including USB lines that repeat all the time and boot-time driver lines logged at `ERROR` that are normal, and the sample's lines when it worked, failed, crashed and kept running |
| `qnx_docs` | [`tools/core/docs.py`](src/qnx_dev_assistant/tools/core/docs.py), [`qnx/docs.py`](src/qnx_dev_assistant/qnx/docs.py) | reads the SDP's own HTML help (`lib_ref`, `utilities`, `devctl` and the guides) and indexes it with SQLite FTS5, in memory | [`test_docs_live.py`](tests/unit/test_docs_live.py): `MsgSend` opens with its real synopsis and its `Errors` section (`EBADF`, `ESRCH`), and the plain questions a newcomer asks find the page that answers them in the real 5,134-page SDP help |

More rows are added as tools are built.

## About the use of AI
This project was developed with substantial assistance from Claude (Anthropic) through Claude Code. The author directed the design, reviewed the work and takes responsibility for it.

## License
Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
