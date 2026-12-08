"""Read one page of the SDP's own documentation (an HTML file) into plain text and its parts.

The SDP ships its help as HTML under ``target/qnx/usr/help/eclipse/plugins/<book>/topic/``. Every page has a title
(``h1``; a function page names every function it covers), a one-line summary (the ``abstract`` meta tag), and, on
reference pages, labelled sections (``div.section`` with an ``h2.sectiontitle``: Synopsis, Arguments, Description,
Returns, Errors, ...). Guide pages are an ``h1`` and running text, sometimes with sub-headings. Nothing here is
specific to one book: a page that has no sections is its introduction.

The reader is tolerant on purpose: a missing title, a missing summary or an unknown layout gives an emptier
``Page``, never an exception. Nothing from the documentation is stored in this repository; pages are read from the
user's own SDP at run time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

_BLOCK = frozenset({"p", "div", "ul", "ol", "dl", "tr", "table", "br", "h2", "h3", "h4", "h5", "h6", "section",
                    "blockquote", "caption", "body", "article", "figure"})
# A title that is never closed ends where the page's body starts, so one broken tag cannot make the whole page its title.
_ENDS_TITLE = frozenset({"p", "div", "ul", "ol", "dl", "table", "pre", "h2", "h3", "section"})
_SKIP = frozenset({"script", "style", "nav", "noscript", "svg"})
_BLANK_RUNS = re.compile(r"\n{3,}")
_SPACES = re.compile(r"[ \t\r\f\v\n]+")
_NO_BOOK = ""


@dataclass
class Page:
    title: str = ""                   # the h1, for example "MsgSend(), MsgSend_r()"
    names: tuple[str, ...] = ()       # the API names in the title, without parentheses: ("MsgSend", "MsgSend_r")
    summary: str = ""                 # one line: what it is for
    book: str = ""                    # the book's own name, from the page's subject metadata ("" when absent)
    intro: str = ""                   # the text before the first labelled section
    sections: list[tuple[str, str]] = field(default_factory=list)   # (heading without its colon, text)
    related: list[tuple[str, str, str]] = field(default_factory=list)   # (text, href, title) of the page's "Related" links

    def section(self, wanted: str) -> tuple[str, str] | None:
        """The section whose heading is ``wanted`` (ignoring case and a trailing colon), or whose heading starts with it."""
        key = _heading_key(wanted)
        if not key:
            return None
        for heading, text in self.sections:
            if _heading_key(heading) == key:
                return heading, text
        for heading, text in self.sections:
            if _heading_key(heading).startswith(key):
                return heading, text
        return None

    def text(self) -> str:
        """Everything on the page as plain text: summary, introduction, then each section under its heading."""
        parts = [self.summary if self.summary and not self.intro.startswith(self.summary) else "", self.intro]
        parts.extend(f"{heading}\n{text}" for heading, text in self.sections)
        return "\n\n".join(part for part in parts if part)


def _heading_key(heading: str) -> str:
    return heading.strip().rstrip(":").strip().lower()


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title_text: list[str] = []
        self.h1_text: list[str] = []
        self.names: list[str] = []
        self._api: list[str] | None = None
        self.intro: list[str] = []
        self.sections: list[tuple[str, list[str]]] = []
        self._target = self.intro
        self._skip = 0
        self._in_title = False
        self._h1 = False
        self._h1_done = False
        self._heading: list[str] | None = None
        self._pre = 0
        self._first_cell = True
        self.related: list[tuple[str, str, str]] = []
        self._related_depth = 0          # > 0 while inside div.related-links (navigation, not content)
        self._parent_depth = 0           # > 0 inside div.parentlink (the page's parent topic: not a related page)
        self._link: list[str] | None = None
        self._link_attrs: tuple[str, str] = ("", "")

    # -- tags ---------------------------------------------------------------------------------------------
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._h1 and tag in _ENDS_TITLE:
            self._h1, self._h1_done, self._api = False, True, None
        if tag == "meta":
            values = dict(attrs)
            name, content = values.get("name"), values.get("content")
            if name and content and name not in self.meta:
                self.meta[name] = content
        elif tag == "title":
            self._in_title = True
        elif self._related_depth or (tag == "div" and "related-links" in (dict(attrs).get("class") or "")):
            self._related(tag, attrs)
        elif tag in _SKIP:
            self._skip += 1
        elif tag == "h1" and not self._h1_done:
            self._h1 = True
        elif tag == "span" and self._h1 and "apiname" in (dict(attrs).get("class") or ""):
            self._api = []
        elif tag == "h2" and "sectiontitle" in (dict(attrs).get("class") or ""):
            self._heading = []
        elif tag == "pre":
            self._pre += 1
            self._put("\n")
        elif tag == "li":
            self._put("\n- ")
        elif tag in ("dt", "tr"):
            self._put("\n")
            self._first_cell = True
        elif tag in ("td", "th"):
            if not self._first_cell and not (self._skip or self._h1 or self._heading is not None):
                if self._target and self._target[-1].endswith(" "):
                    self._target[-1] = self._target[-1].rstrip(" ")
                self._target.append(" | ")
            self._first_cell = False
        elif tag in _BLOCK:
            self._put("\n")

    def _related(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "div":
            self._related_depth += 1
            if self._parent_depth or "parentlink" in (values.get("class") or ""):
                self._parent_depth += 1
        elif tag == "a" and not self._parent_depth and values.get("href"):
            self._link = []
            self._link_attrs = (values.get("href") or "", values.get("title") or "")

    def handle_endtag(self, tag: str) -> None:
        if self._related_depth:
            if tag == "div":
                self._related_depth -= 1
                self._parent_depth = max(0, self._parent_depth - 1)
            elif tag == "a" and self._link is not None:
                text = _SPACES.sub(" ", "".join(self._link)).strip()
                if text:
                    self.related.append((text, *self._link_attrs))
                self._link = None
            return
        if tag == "title":
            self._in_title = False
        elif tag in _SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "h1" and self._h1:
            self._h1, self._h1_done = False, True
        elif tag == "span" and self._api is not None:
            name = "".join(self._api).strip().removesuffix("()").strip()
            if name and name not in self.names:
                self.names.append(name)
            self._api = None
        elif tag == "h2" and self._heading is not None:
            heading = _SPACES.sub(" ", "".join(self._heading)).strip()
            self._heading = None
            self.sections.append((heading, []))
            self._target = self.sections[-1][1]
        elif tag == "pre":
            self._pre = max(0, self._pre - 1)
            self._put("\n")
        elif tag == "dt":
            self._put(": ")
        elif tag in ("tr", "td", "th"):
            pass                      # a row starts on its own line; its cells are joined with " | "
        elif tag in ("dd", "li"):
            pass                      # the next term or item starts its own line
        elif tag in _BLOCK:
            self._put("\n")

    def handle_data(self, data: str) -> None:
        if self._related_depth:
            if self._link is not None:
                self._link.append(data)
            return
        if self._in_title:
            self.title_text.append(data)
        elif self._h1:
            self.h1_text.append(data)
            if self._api is not None:
                self._api.append(data)
        elif self._heading is not None:
            self._heading.append(data)
        elif not self._skip:
            if self._pre:
                self._target.append(data)
            else:
                text = _SPACES.sub(" ", data.replace("\xa0", " "))
                if not self._target or self._target[-1][-1:] in ("", "\n", " "):
                    text = text.lstrip()
                if text:
                    self._target.append(text)

    def _put(self, text: str) -> None:
        if self._skip or self._h1 or self._heading is not None:
            return
        self._target.append(text)


def _tidy(parts: list[str]) -> str:
    lines = "".join(parts).split("\n")
    text = "\n".join(line.rstrip() for line in lines)
    return _BLANK_RUNS.sub("\n\n", text).strip("\n").rstrip()


def read_page(html: str) -> Page:
    """The parts of one documentation page. Never raises for odd markup: it returns what it found."""
    reader = _Reader()
    try:
        reader.feed(html)
        reader.close()
    except Exception:   # noqa: BLE001 - html.parser can raise on broken markup; keep what was read
        pass
    title = _SPACES.sub(" ", "".join(reader.h1_text)).strip() or _SPACES.sub(" ", "".join(reader.title_text)).strip()
    intro = _tidy(reader.intro)
    summary = _SPACES.sub(" ", reader.meta.get("abstract") or reader.meta.get("description") or "").strip()
    if not summary and intro:
        summary = intro.split("\n", 1)[0].strip()
    subject = [part.strip() for part in reader.meta.get("DC.subject", "").split(",")]
    book = subject[2] if len(subject) >= 3 and subject[2] else _NO_BOOK
    sections = [(heading, _tidy(parts)) for heading, parts in reader.sections]
    return Page(title=title, names=tuple(reader.names), summary=summary, book=book, intro=intro,
                sections=[(heading, text) for heading, text in sections if heading], related=reader.related)
