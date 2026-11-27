"""Read a requirements document (PDF, DOCX, Markdown, TXT) into Markdown-like lines.

Everything downstream works on one representation: a list of text lines where headings start
with `#`, list items with `* ` / `1. `, and table rows with `|`. Markdown and TXT pass through;
DOCX keeps its heading styles and tables; PDF text gets heading and table hints from layout.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Document:
    path: str
    title: str
    fmt: str
    lines: list[str]

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _read_docx(path: Path) -> list[str]:
    import docx  # python-docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = docx.Document(str(path))
    out: list[str] = []
    for block in d.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(block, d)
            text = p.text.strip()
            if not text:
                out.append("")
                continue
            style = (p.style.name or "").lower() if p.style is not None else ""
            m = re.search(r"(heading|заголовок)\s*(\d)", style)
            if m:
                out.append("#" * int(m.group(2)) + " " + text)
            elif "list" in style or "спис" in style:
                out.append("* " + text)
            else:
                out.append(text)
        elif tag == "tbl":
            t = Table(block, d)
            for i, row in enumerate(t.rows):
                cells = [c.text.strip().replace("\n", " ").replace("|", "/") for c in row.cells]
                out.append("| " + " | ".join(cells) + " |")
                if i == 0:
                    out.append("|" + " --- |" * len(cells))
            out.append("")
    return out


_HEADING_HINTS = re.compile(
    r"^(часть\s+[a-zа-я]\b|\d+(\.\d+)*\.?\s+\S|общие сведения|цели|архитектура|дизайн|требования|"
    r"функциональные|нефункциональные|критерии|ревью|блок|логика|особые правила|схема|параметры|"
    r"ответ|статусы|sequence|bpmn|request body|path-|query-)", re.I)


def _read_pdf(path: Path) -> list[str]:
    """PDF -> Markdown. pymupdf4llm keeps headings and tables; pypdf is the fallback."""
    try:
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):  # it prints layout hints to stdout
            import pymupdf4llm  # type: ignore
            md = pymupdf4llm.to_markdown(str(path), show_progress=False)
        if md and md.strip():
            return _normalize_pymupdf(md.splitlines())
    except Exception:  # not installed or failed on this file: fall back to plain text
        pass
    return _read_pdf_plain(path)


_BOLD_LINE = re.compile(r"^\*\*([^*]{1,120})\*\*$")
_COLN = re.compile(r"^col\d+$", re.I)


def _normalize_pymupdf(raw: list[str]) -> list[str]:
    """pymupdf4llm marks headings as bold lines when the font size does not change, splits cells
    with <br> and puts a merged caption row (`|Caption|Col2|Col3|`) on top of a table.
    Turn those into the shape the segmenter expects: `#` headings and plain table rows."""
    out: list[str] = []
    seen_heading = False
    in_code = False
    i = 0
    while i < len(raw):
        s = raw[i].strip()
        m = _BOLD_LINE.match(s)
        if m and not s.startswith("|"):
            out.append(("## " if seen_heading else "# ") + m.group(1).strip())
            seen_heading = True
        elif s.startswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            nxt = raw[i + 1].strip() if i + 1 < len(raw) else ""
            if len(cells) > 1 and all(_COLN.match(c) for c in cells[1:]) and TABLE_SEP.match(nxt):
                # merged caption row: caption becomes a heading, the next row is the real header
                out.append("## " + cells[0].replace("<br>", " "))
                seen_heading = True
                i += 2
                if i < len(raw) and raw[i].strip().startswith("|"):
                    out.append(raw[i].strip().replace("<br>", " "))
                    out.append(nxt)
                    i += 1
                continue
            out.append(s.replace("<br>", " "))
        else:
            if s.startswith("```"):
                in_code = not in_code
            prev = out[-1].strip() if out else ""
            if (not in_code and s[:1].islower() and prev and not prev.startswith(("#", "|", "```"))
                    and not prev.endswith((".", ":", ";", "!", "?"))):
                out[-1] = out[-1].rstrip() + " " + s   # PDF line break inside a sentence
            else:
                out.append(raw[i])
        i += 1
    return out


TABLE_SEP = re.compile(r"^\|?\s*:?-{3,}")


_ITEM_START = re.compile(r"^([*•●▪–-]\s|\d+[.)]\s|[A-ZА-ЯЁ]{1,6}-\d+|#)")


def _read_pdf_plain(path: Path) -> list[str]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    raw: list[str] = []
    for page in reader.pages:
        raw.extend((page.extract_text() or "").splitlines())
    out: list[str] = []
    for line in raw:
        s = line.strip()
        if not s:
            out.append("")
            continue
        if s.startswith(("•", "●", "▪", "–", "- ")):
            out.append("* " + s.lstrip("•●▪–- ").strip())
        elif len(s) <= 70 and not s.endswith((".", ",", ";", ":")) and _HEADING_HINTS.match(s) \
                and not re.match(r"^\d+\.\s", s):
            out.append("## " + s)
        elif out and out[-1] and not out[-1].startswith("#") and not _ITEM_START.match(s) \
                and (s[:1].islower() or not out[-1].rstrip().endswith((".", ":", ";", "!", "?"))):
            out[-1] = out[-1].rstrip() + " " + s   # wrapped line: continue the previous one
        else:
            out.append(s)
    return out


def read_document(path: str | Path) -> Document:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Файл требований не найден: {p}")
    ext = p.suffix.lower()
    if ext == ".pdf":
        lines, fmt = _read_pdf(p), "PDF"
    elif ext == ".docx":
        lines, fmt = _read_docx(p), "DOCX"
    elif ext in (".md", ".markdown", ".txt", ""):
        lines, fmt = _decode(p.read_bytes()).splitlines(), ("Markdown" if ext != ".txt" else "TXT")
    else:
        raise ValueError(f"Формат {ext} не поддерживается: нужен PDF, DOCX, MD или TXT")
    lines = [ln.replace(" ", " ").rstrip() for ln in lines]
    title = next((re.sub(r"^#+\s*", "", ln).replace("**", "").strip() for ln in lines if ln.strip()), p.stem)
    return Document(path=str(p), title=title, fmt=fmt, lines=lines)
