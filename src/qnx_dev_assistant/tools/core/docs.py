"""qnx_docs: the documentation installed with your SDP, answered from the SDP itself, offline.

An agent that has to guess QNX function signatures and error codes from memory gets them wrong; the SDP ships the
real reference (5,000 pages: the C library, the utilities, the devctl commands, the guides) as HTML under
``target/qnx/usr/help``. This tool reads it at run time. Nothing of it is copied into this repository.

Three ways in, from cheapest:

* a **function or utility name** (``MsgSend``, ``slog2info``) opens that page: its summary, synopsis, the start of
  its description, the names of its other sections and what the page lists as related. No index is needed.
* an **id** from an earlier search (``neutrino.lib_ref/m/msgsend``) opens that page. With ``section`` it returns
  one section (``Errors``, ``Options``) in full, up to a size limit.
* **words** search every page: the best few hits, each with its id, summary and the line that matched. The search
  index is built in a background thread the first time it is needed and kept in memory (nothing is written to
  disk, so a new server process builds it again, about 10 s with the files cached and longer on a cold disk).
  Until it is ready the call waits up to ``WAIT_S`` seconds, then says it is still indexing; names and ids work
  meanwhile.

The tool only reads files under the SDP's help folder, so it is in the observe safety class.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Awaitable, Callable

from pydantic import Field, StringConstraints

from ...context import ToolContext
from ...qnx.docpage import Page
from ...qnx.docs import DocsIndex, help_root, is_name, name_path, read_id, valid_id
from ...qnx.output import sanitize
from ...spec import SafetyClass, ToolSpec

WAIT_S = 20.0               # how long a search waits for the index before saying it is still being built
HITS = 5
SYNOPSIS_CHARS = 1200
DESCRIPTION_CHARS = 1500
INTRO_CHARS = 2500          # a guide page has no sections: this much of its text
SECTION_CHARS = 4000        # one section asked for by name
SNIPPET_CHARS = 160
SEE_ALSO = 8
ALSO_IN = 3
SYNOPSIS_HEADINGS = ("synopsis", "syntax")
Query = Annotated[str, StringConstraints(min_length=1, max_length=120)]
Section = Annotated[str, StringConstraints(min_length=1, max_length=48)]


def _error(problem: str, fix: str) -> dict[str, Any]:
    return {"status": "error", "problem": problem, "fix": fix}


def _clip(text: str, limit: int) -> tuple[str, bool]:
    """Plain text cut at a line end (or a space) before ``limit`` characters, and whether anything was cut."""
    clean, _ = sanitize(text, 10**9)
    if len(clean) <= limit:
        return clean, False
    cut = clean[:limit]
    for mark in ("\n", " "):
        at = cut.rfind(mark)
        if at >= limit // 2:
            cut = cut[:at]
            break
    return cut.rstrip() + " ...", True


def _section_names(page: Page) -> list[str]:
    return [heading.rstrip(":").strip() for heading, _ in page.sections]


def _page_result(page_id: str, page: Page, section: str | None, also_in: list[str]) -> dict[str, Any]:
    title = sanitize(page.title, 120)[0]
    if section:
        found = page.section(section)
        if found is None:
            names = _section_names(page)
            return _error(f"{title} has no section {section!r}",
                          ("sections of this page: " + ", ".join(names)) if names else "this page has no labelled sections: omit section")
        heading, text = found
        shown, cut = _clip(text, SECTION_CHARS)
        result: dict[str, Any] = {"status": "ok", "id": page_id, "title": title, "section": heading.rstrip(":").strip(), "text": shown}
        if cut:
            result["cut"] = True
        return result
    result = {"status": "ok", "id": page_id, "title": title}
    if page.book:
        result["book"] = sanitize(page.book, 80)[0]
    if page.summary:
        result["summary"] = _clip(page.summary, 200)[0]
    cut: list[str] = []
    synopsis = next((text for heading, text in page.sections if heading.rstrip(":").strip().lower() in SYNOPSIS_HEADINGS), "")
    description = page.section("description")
    if synopsis:
        result["synopsis"], was_cut = _clip(synopsis, SYNOPSIS_CHARS)
        if was_cut:
            cut.append("synopsis")
    if description:
        result["description"], was_cut = _clip(description[1], DESCRIPTION_CHARS)
        if was_cut:
            cut.append("description")
    elif not page.sections and page.intro:
        result["text"], was_cut = _clip(page.intro, INTRO_CHARS)
        if was_cut:
            cut.append("text")
    if page.sections:
        result["sections"] = _section_names(page)
    related = list(dict.fromkeys(sanitize(text, 80)[0] for text, _href, _title in page.related))[:SEE_ALSO]
    if related:
        result["see_also"] = related
    if also_in:
        result["also_in"] = also_in
    if cut:
        result["cut"] = cut
    return result


def make(ctx: ToolContext) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def _index_ready(index: DocsIndex) -> dict[str, Any] | None:
        """None when the search index is ready; otherwise the result to return (still building, or failed)."""
        index.start()
        if not index.ready:
            await asyncio.to_thread(index.wait, WAIT_S)
        if index.state == "failed":
            return _error(f"the documentation search index could not be built: {sanitize(index.error, 200)[0]}",
                          "Names and ids still work: ask for a function or utility name such as MsgSend.")
        if not index.ready:
            return {"status": "indexing", "pages_read": index.done, "of": index.total,
                    "message": "the search index is still being built (once per session). Function and utility names such as "
                               "MsgSend and ids work now; search again in a few seconds."}
        return None

    def _also_in(index: DocsIndex, name: str, page_id: str) -> list[str]:
        if not index.ready:
            return []
        return [entry.id for entry in index.lookup(name) if entry.id != page_id][:ALSO_IN]

    async def qnx_docs(
        query: Annotated[Query, Field(description="A function or utility name, an id from a search hit, or words to search for")],
        section: Annotated[Section | None, Field(description="Read this section of the page in full, e.g. Errors")] = None,
    ) -> dict[str, Any]:
        root = help_root(ctx.environ)
        if not root.is_dir():
            return _error(f"the SDP documentation was not found at {root}",
                          "Install the SDP with its documentation, or set QNX_SDP_ROOT to the SDP's folder.")
        index = ctx.docs_index(root)
        index.start()                               # a search often follows a lookup: build in the background meanwhile
        query = query.strip()

        if "/" in query:                            # an id from an earlier result
            if not valid_id(query):
                return _error("that is not a documentation id", "Use the id of a search hit, such as neutrino.lib_ref/m/msgsend.")
            page = read_id(root, query)
            if page is None:
                return _error(f"no documentation page has the id {query!r}", "Search for words to find the page's id.")
            return _page_result(query, page, section, [])

        if is_name(query):                          # a function or utility name: no index needed
            found = name_path(root, query)
            if found:
                page = read_id(root, found[0])
                if page is not None:
                    return _page_result(found[0], page, section, _also_in(index, query, found[0]))
            if (blocked := await _index_ready(index)) is not None:
                return blocked
            entries = index.lookup(query)
            if entries:
                page = read_id(root, entries[0].id)
                if page is not None:
                    return _page_result(entries[0].id, page, section, [e.id for e in entries[1:ALSO_IN + 1]])

        if section:
            return _error("section needs a page", "Give a function or utility name, or an id from a search hit, together with section.")
        if (blocked := await _index_ready(index)) is not None:
            return blocked
        hits, how = index.search(query, HITS)
        if not hits:
            return {"status": "ok", "query": query, "hits": [], "message": "nothing matched: try fewer or different words, or a function name"}
        shown = []
        for hit in hits:
            entry: dict[str, Any] = {"id": hit.entry.id, "title": sanitize(hit.entry.title, 80)[0]}
            if hit.entry.summary:
                entry["summary"] = _clip(hit.entry.summary, 100)[0]
            if hit.snippet and not hit.snippet.startswith(hit.entry.summary or "\0"):
                entry["match"] = _clip(hit.snippet, SNIPPET_CHARS)[0]
            if hit.also:
                entry["same_title_pages"] = hit.also
            shown.append(entry)
        return {"status": "ok", "query": query, "words": how, "hits": shown,
                "next": "qnx_docs query=<id> opens a page; add section=<name> (e.g. Errors) to read one section"}

    return qnx_docs


SPEC = ToolSpec(
    name="qnx_docs",
    toolset="core",
    description=(
        "Read the QNX documentation installed with your SDP, offline. Give a function or utility name (MsgSend, slog2info) "
        "to open its page: summary, synopsis, description and section names. Give words to search every book. Give an id "
        "from a hit to open that page; section reads one part in full (Errors, Options). Read-only."
    ),
    safety=SafetyClass.OBSERVE,
    factory=make,
    qnx_tooling=("SDP help (target/qnx/usr/help)", "lib_ref", "utilities", "devctl"),
    success_metric=(
        "Opening a function or utility by name returns its real page (summary, synopsis, the start of the description, the section "
        "names) in well under a second, before any index exists; section returns one section in full up to a size limit; a search "
        "over all pages ranks the page that answers a plain question first or near it (priority inversion and mutex finds the "
        "mutex page of the system architecture guide), builds its index in the background without blocking exact lookups, and "
        "says when it is still indexing; nothing is written to disk, and only files under the SDP's help folder are read."
    ),
    example_output=(
        '{"status": "ok", "id": "neutrino.lib_ref/m/msgsend", "title": "MsgSend(), MsgSend_r()", "book": "C Library Reference", '
        '"summary": "Send a message to a channel", "synopsis": "#include <sys/neutrino.h>\\n\\nlong MsgSend( int coid, ...", '
        '"description": "The MsgSend() and MsgSend_r() kernel calls send a message ...", "sections": ["Synopsis", "Arguments", '
        '"Library", "Description", "Returns", "Errors", "Classification"], "see_also": ["ConnectAttach(), ConnectAttach_r()", '
        '"MsgReceive(), MsgReceive_r()"]}'
    ),
)
