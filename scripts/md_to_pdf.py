"""Render a Markdown requirements file to PDF (for testing the PDF input path).

Usage: python scripts/md_to_pdf.py docs/requirements.md docs/requirements.pdf
Needs Playwright with Chromium (`pip install playwright && playwright install chromium`).
"""
from __future__ import annotations

import html
import re
import sys


def md_to_html(md: str) -> str:
    out, in_table, in_code, in_list = [], False, False, False
    for line in md.splitlines():
        if line.strip().startswith("```"):
            out.append("</pre>" if in_code else "<pre>")
            in_code = not in_code
            continue
        if in_code:
            out.append(html.escape(line))
            continue
        s = line.strip()
        inline = lambda t: re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", re.sub(r"`(.+?)`", r"<code>\1</code>", html.escape(t)))
        if s.startswith("|"):
            if re.match(r"^\|\s*:?-{3,}", s):
                continue
            cells = [c.strip() for c in s.strip("|").split("|")]
            if not in_table:
                out.append("<table border=1 cellspacing=0 cellpadding=4>")
                in_table = True
            out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in cells) + "</tr>")
            continue
        if in_table:
            out.append("</table>")
            in_table = False
        if re.match(r"^[*-]\s+", s):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{inline(s[2:])}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        m = re.match(r"^(#{1,6})\s+(.*)", s)
        if m:
            n = len(m.group(1))
            out.append(f"<h{n}>{inline(m.group(2))}</h{n}>")
        elif s and s != "---":
            out.append(f"<p>{inline(s)}</p>")
    return "<html><head><meta charset='utf-8'><style>body{font-family:Arial;font-size:11px}</style></head><body>" \
        + "\n".join(out) + "</body></html>"


def main() -> None:
    from playwright.sync_api import sync_playwright
    src, dst = sys.argv[1], sys.argv[2]
    page_html = md_to_html(open(src, encoding="utf-8").read())
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.set_content(page_html)
        pg.pdf(path=dst, format="A4", margin={"top": "15mm", "bottom": "15mm", "left": "15mm", "right": "15mm"})
        b.close()


if __name__ == "__main__":
    main()
