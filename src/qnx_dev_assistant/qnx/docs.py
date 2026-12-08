"""Find your way around the SDP's own documentation: open a page by name or id, or search all of it.

Two paths, both over the HTML help the SDP installs (``<sdp>/target/qnx/usr/help/eclipse/plugins``):

* **Opening a page by name** needs no index. A function or utility has one page named after it
  (``neutrino.lib_ref/topic/m/msgsend.html``), so the path is computed and the file read.
* **Searching** needs an index of every page. It is built in a background thread the first time it is wanted and
  lives in memory only: nothing is written to disk, and a new server process builds it again. Pages are read by
  several threads at once (reading thousands of small files is dominated by per-file latency, 7 times faster
  with 16 threads on a cold disk) while one thread parses them and fills an SQLite FTS5 table (porter stemming,
  bm25 ranking with the title and the API names weighted above the body).

An ``id`` is ``<book>/<path of the page below its topic folder, without .html>`` for example
``neutrino.lib_ref/m/msgsend``. It is how a search hit is opened afterwards, and it is validated and confined
to the help folder before any file is read.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .docpage import Page, read_page
from .sdp_env import sdp_root

HELP_PARTS = ("target", "qnx", "usr", "help", "eclipse", "plugins")
BOOK_PREFIX = "com.qnx.doc."
# Books whose pages are named after what they document; a name found in several books is taken from the first of these.
REFERENCE_BOOKS = ("neutrino.lib_ref", "neutrino.utilities", "neutrino.devctl")
READ_THREADS = 16
BATCH = 250                 # pages parsed between progress updates and database inserts
MAX_TERMS = 12
WEIGHTS = (10.0, 8.0, 1.0)  # bm25 column weights: title, API names, body
GLOSSARY_PENALTY = 4.0      # added to a glossary page's bm25 score (lower is better): it matches everything and answers nothing
REFERENCE_BONUS = 0.5
CANDIDATES = 40             # rows fetched from the index before duplicate titles are merged and the ranking is adjusted
SNIPPET_WORDS = 24
_WORD = re.compile(r"[A-Za-z0-9]+")
# Words that carry no meaning in a question ("how do I create a thread"): left in, an all-words match fails on them.
STOPWORDS = frozenset("a an the how do does did i to of in on for and or is are can could what which with when where why it its my me be you "
                      "your should would get make please".split())
_ID_PART = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}(\(\))?$")


def help_root(environ: Mapping[str, str] | None = None) -> Path:
    return sdp_root(environ).joinpath(*HELP_PARTS)


def is_name(query: str) -> bool:
    """Whether the query is one identifier (``MsgSend``, ``slog2info``, ``MsgSend()``): a function or utility name."""
    return bool(_NAME.fullmatch(query.strip()))


def search_terms(query: str) -> list[str]:
    """The words to search for: letters and digits only (so nothing typed can become a search operator), without
    filler words unless that would leave nothing, and at most MAX_TERMS."""
    words = _WORD.findall(query)
    meaningful = [word for word in words if word.lower() not in STOPWORDS]
    return (meaningful or words)[:MAX_TERMS]


def bare(name: str) -> str:
    return name.strip().removesuffix("()")


def valid_id(page_id: str) -> bool:
    book, _, rest = page_id.partition("/")
    return bool(book and rest) and all(_ID_PART.fullmatch(part) and part != ".." for part in (book, *rest.split("/")))


def id_path(root: Path, page_id: str) -> Path | None:
    """The file an id names, or None when the id is malformed, leaves the help folder or does not exist."""
    if not valid_id(page_id):
        return None
    book, _, rest = page_id.partition("/")
    path = root / (BOOK_PREFIX + book) / "topic" / (rest + ".html")
    try:
        resolved, base = path.resolve(), root.resolve()
        if not resolved.is_relative_to(base) or not resolved.is_file():
            return None
    except OSError:
        return None
    return path


def name_path(root: Path, name: str) -> tuple[str, Path] | None:
    """(id, file) of the reference page named ``name`` (a function, a utility, a devctl command), without an index."""
    stem = bare(name).lower()
    if not stem or not _ID_PART.fullmatch(stem):
        return None
    for book in REFERENCE_BOOKS:
        page_id = f"{book}/{stem[0]}/{stem}"
        if path := id_path(root, page_id):
            return page_id, path
    return None


def page_id_of(root: Path, path: Path) -> str:
    relative = path.relative_to(root).parts            # (<com.qnx.doc.book>, "topic", ..., "<page>.html")
    return "/".join([relative[0].removeprefix(BOOK_PREFIX), *relative[2:]]).removesuffix(".html")


def read_id(root: Path, page_id: str) -> Page | None:
    path = id_path(root, page_id)
    if path is None:
        return None
    try:
        return read_page(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None


@dataclass(frozen=True)
class Entry:
    id: str
    book_id: str
    title: str
    names: tuple[str, ...]
    summary: str
    book: str


@dataclass(frozen=True)
class Hit:
    entry: Entry
    snippet: str
    score: float
    also: int = 0           # other pages with the same title that were merged into this hit


def _book_rank(book_id: str) -> int:
    return REFERENCE_BOOKS.index(book_id) if book_id in REFERENCE_BOOKS else len(REFERENCE_BOOKS)


class DocsIndex:
    """The documentation search index of one SDP, built in the background and kept in memory."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.entries: list[Entry] = []
        self.by_name: dict[str, list[int]] = {}
        self.done = 0
        self.total = 0
        self.error = ""
        self.seconds = 0.0
        self._state = "idle"           # idle -> building -> ready | failed
        self._finished = threading.Event()
        self._lock = threading.Lock()
        self._connection: sqlite3.Connection | None = None

    # -- state ------------------------------------------------------------------------------------------------------
    @property
    def state(self) -> str:
        return self._state

    @property
    def ready(self) -> bool:
        return self._state == "ready"

    def start(self) -> None:
        """Begin building (once); returns at once."""
        with self._lock:
            if self._state != "idle":
                return
            self._state = "building"
        threading.Thread(target=self._build, name="qnx-docs-index", daemon=True).start()

    def wait(self, timeout: float) -> bool:
        """Block until the build has finished (either way) or ``timeout`` seconds pass; True when it has finished."""
        return self._finished.wait(timeout)

    # -- build ------------------------------------------------------------------------------------------------------
    def _build(self) -> None:
        began = time.monotonic()
        try:
            self._fill()
            self._state = "ready"
        except Exception as exc:   # noqa: BLE001 - the build runs in a thread: any failure must end as a state, never an exception
            self.error = f"{type(exc).__name__}: {exc}"
            self._state = "failed"
        finally:
            self.seconds = round(time.monotonic() - began, 1)
            self._finished.set()

    def _fill(self) -> None:
        files = sorted(self.root.glob("*/topic/**/*.html"))
        self.total = len(files)
        if not files:
            raise FileNotFoundError(f"no documentation pages under {self.root}")
        connection = sqlite3.connect(":memory:", check_same_thread=False)
        try:
            connection.execute("create virtual table d using fts5(title, names, body, tokenize='porter unicode61')")
        except sqlite3.OperationalError as exc:
            raise RuntimeError(f"this Python's SQLite has no FTS5 full-text search ({exc})") from exc
        rows: list[tuple[int, str, str, str]] = []
        with ThreadPoolExecutor(READ_THREADS, thread_name_prefix="qnx-docs-read") as pool:
            for path, raw in zip(files, pool.map(_read_bytes, files)):
                if raw is None:
                    self.done += 1
                    continue
                page = read_page(raw.decode("utf-8", errors="replace"))
                self._add(path, page, rows)
                self.done += 1
                if len(rows) >= BATCH:
                    self._flush(connection, rows)
        self._flush(connection, rows)
        self._connection = connection

    def _add(self, path: Path, page: Page, rows: list[tuple[int, str, str, str]]) -> None:
        page_id = page_id_of(self.root, path)
        book_id = page_id.split("/", 1)[0]
        entry = Entry(page_id, book_id, page.title or path.stem, page.names, page.summary, page.book)
        number = len(self.entries)
        self.entries.append(entry)
        keys = {name.lower() for name in page.names} | {path.stem.lower()}
        if not page.names and page.title and len(page.title) <= 64:
            keys.add(page.title.lower())
        for key in keys:
            self.by_name.setdefault(key, []).append(number)
        rows.append((number, entry.title, " ".join(page.names), page.text()))

    @staticmethod
    def _flush(connection: sqlite3.Connection, rows: list[tuple[int, str, str, str]]) -> None:
        if rows:
            connection.executemany("insert into d(rowid, title, names, body) values (?, ?, ?, ?)", rows)
            connection.commit()
            rows.clear()

    # -- queries (only after the build has finished) ---------------------------------------------------------------
    def lookup(self, name: str) -> list[Entry]:
        """The pages named ``name``, the reference books first."""
        found = [self.entries[number] for number in self.by_name.get(bare(name).lower(), [])]
        return sorted(found, key=lambda entry: (_book_rank(entry.book_id), entry.id))

    def search(self, query: str, limit: int) -> tuple[list[Hit], str]:
        """(hits, how): the best pages for the words of ``query``, all the words first and then any of them."""
        terms = search_terms(query)
        if not terms or self._connection is None:
            return [], "none"
        for joiner, how in ((" AND ", "all words"), (" OR ", "some words")):
            if how == "some words" and len(terms) == 1:
                break
            hits = self._ranked(joiner.join(f'"{term}"' for term in terms), limit)
            if hits:
                return hits, how
        return [], "none"

    def _ranked(self, match: str, limit: int) -> list[Hit]:
        assert self._connection is not None
        cursor = self._connection.execute(
            "select rowid, bm25(d, ?, ?, ?), snippet(d, 2, '', '', ' ... ', ?) from d where d match ? order by 2 limit ?",
            (*WEIGHTS, SNIPPET_WORDS, match, CANDIDATES))
        scored = []
        for number, score, snippet in cursor.fetchall():
            entry = self.entries[number]
            if "glossary" in entry.id.lower() or entry.title.lower().startswith("glossary"):
                score += GLOSSARY_PENALTY
            if entry.book_id in REFERENCE_BOOKS:
                score -= REFERENCE_BONUS
            scored.append((score, entry, snippet))
        scored.sort(key=lambda item: (item[0], item[1].id))
        hits: list[Hit] = []
        seen: dict[str, int] = {}
        for score, entry, snippet in scored:
            key = entry.title.lower()
            if key in seen:
                first = hits[seen[key]]
                hits[seen[key]] = Hit(first.entry, first.snippet, first.score, first.also + 1)
                continue
            seen[key] = len(hits)
            hits.append(Hit(entry, " ".join(snippet.split()), score))
        return hits[:limit]


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None
