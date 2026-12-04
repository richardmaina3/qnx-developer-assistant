# Architecture

> Status: **early implementation.** The command runner, ssh templates, SDP environment capture, tool registry, stdio server, fixture tooling, generated docs, `qnx_doctor`, `qnx_build` and `qnx_run` exist and are tested; the other three tools are planned. The client, SDK language, transport, security approach and extensibility model are settled (see "Architecture decisions").

## Overview
QNX Developer Assistant is an MCP server that lets an AI coding agent (Claude Code is the primary client and VS Code the secondary one) do agentic development for QNX 8.0. The server runs on the developer's host: Windows 11 (verified) or Linux, the host operating systems QNX lists for SDP 8.0 (macOS and ARM hosts are not supported by the SDP). Each MCP tool wraps real QNX SDP 8.0 tooling (for example `qcc`, `mkifs`, QEMU targets, `pidin`, `slog2info`, `gdb`) and returns structured, compact output the agent can act on. The target is QEMU; there is no Raspberry Pi hardware. Category: Developer Tooling & Host Tools.

The QNX SDP is never bundled in this repo. The server discovers the user's local SDP install at runtime and reads docs and tools from it.

```
AI client  --MCP (stdio)-->  MCP server (host)  --argument lists / ssh-->  QNX SDP tools  -->  QEMU target (QNX 8.0)
(Claude Code, VS Code)       tool registry,        command runner            qcc, mkifs, qemu,    pidin, slog2info, gdb,
                             safety classes                                  pidin, slog2info     user apps / resource managers
```

## Components
One entry per major component. All are **planned**; update status and responsibilities as they are built.

| Component | Planned location | Responsibility | Status |
|---|---|---|---|
| MCP server core | `src/server/` | Entry point and stdio transport (Python 3.11+, official `mcp` SDK). Builds the tool list once at process start from the selected toolsets and safety cap. On a configuration error it starts in a degraded mode that exposes only the doctor tool, which reports the error and the valid names. Keeps tool descriptions and server instructions lean to limit context-window cost. Results are returned as one compact JSON text block (no structured output, no indentation: the SDK would otherwise indent by two spaces, which cost 19 to 44 percent more tokens in the build measurements) so nothing is sent twice. | Built |
| Tool registry | `src/server/` | Scans tool modules in a stable order; each module exports one tool spec (name, toolset, safety class, constrained parameters, the QNX tooling it calls, success metric, example output). Toolsets are chosen by environment variable; a maximum safety class (observe, build, deploy, destructive; default deploy) removes higher-class tools from the registry. | Built |
| Tools | `src/tools/` | One module per tool, grouped by toolset. Each calls real QNX tooling and favours QNX-specific technology (message passing, resource managers, boot customization, security policies). A small default toolset (`core`); others opt-in. Tools: `qnx_doctor` (built: checks the configuration, SDP and its version, SSH reachability with the cause of each failure, the target release and the target's boot log, and prints fix steps; never edits the user's SSH config or the target), `qnx_build` (built: runs the SDP's recursive `make` once per architecture, `nto/x86_64` and `nto/aarch64`, and returns the binaries, or the first compiler and linker errors with file and line, listed once when every architecture fails the same way), `qnx_run` (built: refuses anything but an x86_64 program built for the QEMU target, copies it to `/tmp` over an ssh pipe and checks the size with `ls -l`, then runs it under the target's own `timeout -s KILL`, because killing the local ssh leaves the program running and plain `timeout` does not stop a program that ignores SIGTERM; in the foreground it returns the exit code and output, in the background it starts the program detached with its output and exit status in `/tmp/<name>.log` and reports the process ids from `slay -p`; one deploy or run at a time; the time limit has three layers: 120 s in code, the user's `QNX_MAX_RUN_SECONDS` (default 60), and the agent's `timeout_s` within that), planned: `qnx_processes` (`pidin`), `qnx_logs` (`slog2info`) and `qnx_new_project` (QNX-specific templates). Sample programs for the target live in `target/samples/`: one program with four behaviours for exercising `qnx_run`, and a message-passing server and client (`name_attach`, `MsgReceive`, `MsgReply`, `name_open`, `MsgSend`). Short plain-language explanations of QNX states and common errors are embedded in tool results from a data-driven lookup (`src/qnx_dev_assistant/explanations/`, one JSON file per area) whose entries must match real captured output; `qnx_build` uses it for Linux habits that fail on QNX (`sys/epoll.h`, `linux/` headers, `-lpthread`, `-lrt`, `-ldl`), a missing `<name>.use` file and undefined references. New tools arrive through pull requests under a contribution contract (tests on replayed real output, schema snapshot, token-budget check, generated tool reference). | `qnx_doctor`, `qnx_build` and `qnx_run` built; three tools planned |
| Resources | `src/resources/` | Read-only context for the agent, for example docs read from the local SDP at runtime. Optional: essential function is always available as a tool because client support for resources varies. | Planned (optional) |
| Prompts | `src/prompts/` | At most a light workflow prompt (for example the doctor). Not relied on, since some clients do not expose prompts. | Planned |
| QNX wrapper layer and command runner | `src/qnx/` | SDP environment discovery, invoking `qcc` / `mkifs` / QEMU / `pidin` / `slog2info` / `gdb`, and parsing their output into structured results. Tools never use a shell or call subprocess directly: the single command runner takes an argument list, working directory, environment and timeout, kills the whole process tree on timeout or cancel, and is where OS differences live. | Built (runner, ssh templates, SDP capture, output sanitiser); per-tool parsers planned |
| Target samples | `target/` | Code that runs on QNX (sample apps, resource managers, mkifs buildfiles) used for demos and integration tests. | Planned |
| Tests and eval | `tests/` | Unit tests per component (replaying captured real output through the runner), integration tests against a real SDP + QEMU, and the with/without-MCP evaluation suite. A fixture capture script and scrubber produce the recorded outputs, noting the SDP version. | Built: unit and replay tests, snapshot, lint, live integration tests; evaluation harness planned |

## Data flow
Draft; revise once the tool list exists.

1. The user gives the agent a QNX task (for example "build this app and run it on QEMU").
2. The agent calls an MCP tool.
3. The tool uses the command runner to find the local SDP and run the relevant QNX tool on the host or against the QEMU target.
4. The wrapper parses the raw output (compiler errors, `pidin` listings, `slog2info` logs, `gdb` state) into a compact structured result. Output from the target is treated as untrusted data: marked, stripped of control characters and size-capped.
5. The result returns to the agent, which decides the next step: fix and rebuild, inspect a process, read logs.

## Architecture decisions
Decided:
- **Client and primitives:** Claude Code (primary) and VS Code (secondary) are the supported clients; only tested clients are claimed. Tools are the core primitive; resources and prompts only enhance.
- **SDK and transport:** Python 3.11+ with the official `mcp` SDK; stdio only for now.
- **Security:** no shell and no arbitrary-command tool; fixed command templates run with argument lists; batch files are treated as a shell, so the SDP environment is captured once and tools are then run directly; typed, constrained parameters; workspace path confinement; one fixed target alias; target output treated as untrusted; least privilege through safety classes; secrets only through the environment or the SSH agent, never in tool arguments or output.
- **Extensibility:** new tools are added through pull requests, not runtime user configuration (see the Tools and Tool registry components). The default toolset stays small to keep the context footprint lean.
- **Target access:** SSH via a configurable host alias (default `qnx-qemu`) with key-based auth, because tool subprocesses cannot answer password prompts. The manual loop has been run end to end on a Windows host (`make`/`qcc` build, deploy over an ssh stdin pipe, run, `pidin` / `slog2info`); still to be validated through the server itself.
- **QEMU lifecycle:** the first release assumes a target is already running and checks its status; starting and stopping QEMU is a possible later tool. On native Windows `mkqnximage --stop` does not stop QEMU, so a safe stop is `shutdown -b` on the guest, wait for it to go quiet, then force-kill the QEMU process.
- **Host support:** native Windows 11 is the primary host. Linux is supported by design by keeping OS differences (environment discovery, path handling, process control) inside command-runner adapters. WSL2 is not documented by QNX and is treated as unofficial until tested. The server is developed against SDP 8.0.0 and compatibility with 8.0.5 is checked before release; only tested versions are claimed.
- **SDP environment:** the wrapper layer builds the SDP environment itself by running `qnxsdp-env` once and capturing the resulting variables, then passes them to every subprocess. All tool execution goes through the single command-runner seam so unit tests can replay captured real output.

- **Evaluation:** a task suite run with and without the MCP server in fresh agent sessions, judged by a script that checks the end state, reporting success, tool calls, time and tokens, including runs where the server does not help. Agent sessions run in isolated sandbox directories, and any agent-based evaluator runs as a fresh, isolated session that receives only the task, the rubric and the evidence; API credentials are read from environment variables only. Results and task definitions are published under `tests/eval/`.

Still open:
- Evaluation harness details
