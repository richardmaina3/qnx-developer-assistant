# qnx_docs

Read the QNX documentation installed with your SDP, offline. Give a function or utility name (MsgSend, slog2info) to open its page: summary, synopsis, description and section names. Give words to search every book. Give an id from a hit to open that page; section reads one part in full (Errors, Options). Read-only.

- **Toolset:** `core`
- **Safety class:** observe (read-only: True, destructive: False)
- **QNX tooling it calls:** `SDP help (target/qnx/usr/help)`, `lib_ref`, `utilities`, `devctl`

## Parameters
| Name | Type | Required | Description |
|---|---|---|---|
| `query` | string | yes | A function or utility name, an id from a search hit, or words to search for |
| `section` | string | no | Read this section of the page in full, e.g. Errors |

## Success metric
Opening a function or utility by name returns its real page (summary, synopsis, the start of the description, the section names) in well under a second, before any index exists; section returns one section in full up to a size limit; a search over all pages ranks the page that answers a plain question first or near it (priority inversion and mutex finds the mutex page of the system architecture guide), builds its index in the background without blocking exact lookups, and says when it is still indexing; nothing is written to disk, and only files under the SDP's help folder are read.

## Example output
```json
{"status": "ok", "id": "neutrino.lib_ref/m/msgsend", "title": "MsgSend(), MsgSend_r()", "book": "C Library Reference", "summary": "Send a message to a channel", "synopsis": "#include <sys/neutrino.h>\n\nlong MsgSend( int coid, ...", "description": "The MsgSend() and MsgSend_r() kernel calls send a message ...", "sections": ["Synopsis", "Arguments", "Library", "Description", "Returns", "Errors", "Classification"], "see_also": ["ConnectAttach(), ConnectAttach_r()", "MsgReceive(), MsgReceive_r()"]}
```

*Generated from the tool spec by `scripts/gen_tool_docs.py`; do not edit by hand.*
