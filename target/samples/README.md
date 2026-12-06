# Samples that run on the QNX target

Small C++17 programs for QNX 8.0, written for this project. Each folder is a complete QNX
recursive-make project: build it with the `qnx_build` tool, or run `make` in the folder with the
SDP environment loaded. They run on the x86_64 QEMU target.

| Folder | What it shows |
|---|---|
| `run_modes` | One program, four behaviours chosen by argument: exit 0, exit 3, hang, and hang with block-buffered output (the output is lost when the program is killed) |
| `message_server`, `message_client` | QNX native message passing: the server registers a name and answers with `MsgReceive` and `MsgReply`; the client finds it with `name_open` and sends with `MsgSend`. A reply delay keeps the client blocked waiting for its reply |
| `log_writer` | Writes to the QNX system log with `slog2_register` and `slog2f`: an error, a warning and an info line at the start, then a heartbeat line every period and a warning every third, until stopped |

Each project has the files QNX's makefiles expect: `Makefile`, `common.mk`, the `nto/<cpu>/<variant>/`
folders, and a `<name>.use` usage message (the build fails without it).

Try them with the tools: build, then run `run_modes` with each argument, start `message_server` in the
background and run `message_client` while it is up, or start `log_writer` in the background and read the log.
