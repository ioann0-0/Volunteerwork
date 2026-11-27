"""Cut a document into individual requirements, deterministically.

No model is involved here: the same document always gives the same list, every item keeps its
verbatim source text and line number, and the report can show how the cut was made.

Units: a list item, a table row, a paragraph. Code blocks attach to the item before them
(an example belongs to the statement it illustrates). Sections such as the passport table,
the review checklist and the sign-off block are kept as `meta`: they are not requirements,
but the set-level check reads them (version, approvals, rollback).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .reader import Document

META_SECTIONS = ("общие сведения", "ревью требований", "блок согласующих", "лист согласования",
                 "история изменений", "содержание", "оглавление")
ID_RX = re.compile(r"^\s*(?:\*\*)?\s*([A-ZА-ЯЁ]{1,6}[-‐–][A-ZА-ЯЁ]{0,4}\d+(?:\.\d+)*)\.?\s*(?:\*\*)?\s*")
NUM_RX = re.compile(r"^\s*(\d+)[.)]\s+")
BULLET_RX = re.compile(r"^\s*[*\-•]\s+")
TABLE_SEP_RX = re.compile(r"^\s*\|?\s*:?-{3,}")


@dataclass
class Item:
    rid: str                  # id in the report: R-01, R-02, ...
    doc_id: str               # id or position in the document
    section: str              # heading path
    text: str                 # verbatim (markdown marks removed)
    line: int                 # 1-based line in the source
    kind: str = "requirement"  # requirement | meta
    extra: list[str] = field(default_factory=list)

    @property
    def full_text(self) -> str:
        return self.text + ("\n" + "\n".join(self.extra) if self.extra else "")


def clean(s: str) -> str:
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = s.replace("`", "")
    return re.sub(r"\s+", " ", s).strip()


def _cells(row: str) -> list[str]:
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [clean(c) for c in row.split("|")]


def segment(doc: Document) -> list[Item]:
    items: list[Item] = []
    path: list[tuple[int, str]] = []          # (level, title)
    counters: dict[str, int] = {}
    in_code = False
    code_buf: list[str] = []
    table_header: list[str] | None = None
    para: list[tuple[int, str]] = []

    def section() -> str:
        return " › ".join(t for _, t in path) or "Преамбула"

    def leaf() -> str:
        return path[-1][1] if path else "Преамбула"

    def is_meta() -> bool:
        names = [t.lower() for _, t in path]
        return not path or any(n.startswith(META_SECTIONS) for n in names) or len(path) == 1 and path[0][0] == 1

    def add(text: str, line: int, doc_id: str | None = None) -> None:
        text = clean(text)
        if not text:
            return
        key = section()
        counters[key] = counters.get(key, 0) + 1
        items.append(Item(rid="", doc_id=doc_id or f"{leaf()}, п. {counters[key]}", section=key,
                          text=text, line=line, kind="meta" if is_meta() else "requirement"))

    def flush_para() -> None:
        nonlocal para
        if para:
            text = " ".join(t for _, t in para)
            # a lone connective ("или", "либо") joins the alternative to the item before it
            if clean(text).lower() in ("или", "либо", "or") and items and items[-1].section == section():
                items[-1].extra.append(clean(text))
            else:
                add(text, para[0][0])
            para = []

    for no, raw in enumerate(doc.lines, start=1):
        line = raw.rstrip()
        if line.strip().startswith("```"):
            if in_code:
                in_code = False
                if items and items[-1].section == section():
                    items[-1].extra.append("\n".join(code_buf))
                else:
                    add("\n".join(code_buf), no - len(code_buf))
                code_buf = []
            else:
                flush_para()
                in_code = True
            continue
        if in_code:
            code_buf.append(line)
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            flush_para()
            table_header = None
            level, title = len(m.group(1)), clean(m.group(2))
            while path and path[-1][0] >= level:
                path.pop()
            path.append((level, title))
            continue
        s = line.strip()
        if not s or s == "---" or s.startswith(">"):
            flush_para()
            if not s:
                table_header = None
            continue
        if s.startswith("|"):
            flush_para()
            if TABLE_SEP_RX.match(s.lstrip("|")):
                continue
            cells = _cells(s)
            if table_header is None:
                table_header = cells
                continue
            pairs = [f"{h}: {v}" if h else v for h, v in zip(table_header, cells) if v]
            first = cells[0] if cells and cells[0] else f"строка {counters.get(section(), 0) + 1}"
            add("; ".join(pairs), no, doc_id=f"{leaf()}: {first}"[:80])
            continue
        mid = ID_RX.match(s.lstrip("*-• ")) if BULLET_RX.match(s) or ID_RX.match(s) else None
        if mid:
            flush_para()
            body = ID_RX.sub("", s.lstrip("*-• "), count=1)
            add(body, no, doc_id=mid.group(1).replace("‐", "-").replace("–", "-"))
            continue
        mn = NUM_RX.match(s)
        if mn:
            flush_para()
            add(NUM_RX.sub("", s, count=1), no, doc_id=f"{leaf()}, п. {mn.group(1)}")
            continue
        if BULLET_RX.match(s):
            flush_para()
            add(BULLET_RX.sub("", s, count=1), no)
            continue
        para.append((no, s))
    flush_para()

    n = 0
    for it in items:
        if it.kind == "requirement":
            n += 1
            it.rid = f"R-{n:02d}"
    m = 0
    for it in items:
        if it.kind == "meta":
            m += 1
            it.rid = f"M-{m:02d}"
    return items
