# qnx_new_project

Start a QNX project from a template and build it for x86_64 and aarch64le: hello (layout and a first program), message_passing (a server and a client using MsgSend and MsgReply), resource_manager (a /dev/<name> device) or realtime (a timer-pulse thread whose lateness is measured at your priority). Writes inside the workspace and never overwrites. Returns what to edit and what to run next.

- **Toolset:** `core`
- **Safety class:** build (read-only: False, destructive: False)
- **QNX tooling it calls:** `qnxsdp-env`, `make`, `qcc`, `recurse.mk`, `name_attach`, `resmgr_attach`, `timer_create`, `MsgReceivePulse`

## Parameters
| Name | Type | Required | Description |
|---|---|---|---|
| `template` | `hello` or `message_passing` or `resource_manager` or `realtime` | yes | hello, message_passing (a server and a client), resource_manager or realtime |
| `name` | string | yes | Project name: lowercase letters, digits, underscores; at most 24 |
| `build` | boolean | no | Build it for both architectures after writing it |

## Success metric
Each template builds with no edits for both architectures, with no warnings, and runs on the QEMU target: hello prints its greeting and the operating system it runs on, the message-passing pair exchanges a message (the server reports ready, the client prints the reply), and the resource manager serves /dev/<name> so that reading returns its text and writing replaces it, and realtime prints its lateness figures with a lower p99 at a high priority than at the load's priority 5 under load. A folder that exists is never overwritten, and names are limited to lowercase letters, digits and underscores.

## Example output
```json
{"status": "ok", "template": "hello", "projects": [{"project": "greeter", "edit": ["greeter/greeter.cpp", "greeter/greeter.use"], "binary": "greeter/nto/x86_64/o/greeter", "built": true}], "built_for": "x86_64 and aarch64le", "next": ["qnx_run binary=greeter/nto/x86_64/o/greeter args=[world]"], "teaches": "A QNX project is recursive make plus a <name>.use file; this one builds for x86_64 and aarch64le. Edit greeter/greeter.cpp."}
```

*Generated from the tool spec by `scripts/gen_tool_docs.py`; do not edit by hand.*
