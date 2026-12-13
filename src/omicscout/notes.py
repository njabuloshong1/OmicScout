"""Notes from a paper's marks: grouped by label, in reading order, with the citation on top.

Exported as Markdown (Obsidian, Notion, GitHub) or as a Word document.
"""
from __future__ import annotations

import io
import re
from typing import Any, Dict, List, Optional

LABELS = {"important": "Important", "method": "Methods", "result": "Results", "cite": "To cite",
          "question": "Questions"}


def _order(mark: Dict[str, Any]) -> int:
    nums = [int(s[1:]) for s in mark.get("sentences", []) if re.fullmatch(r"s\d+", s)]
    return min(nums) if nums else 10 ** 9


def section_titles(doc: Optional[Dict[str, Any]]) -> Dict[str, str]:
    return {s["id"]: s["title"] for s in (doc or {}).get("sections", [])}


def grouped(marks: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {k: [] for k in LABELS}
    for m in sorted(marks, key=_order):
        out.setdefault(m["label"], []).append(m)
    return {k: v for k, v in out.items() if v}


def markdown(title: str, citation: str, marks: List[Dict[str, Any]], doc: Optional[Dict[str, Any]] = None) -> str:
    secs = section_titles(doc)
    lines = [f"# Notes: {title}", "", citation, ""]
    for label, items in grouped(marks).items():
        lines += [f"## {LABELS.get(label, label)}", ""]
        for m in items:
            where = secs.get(m.get("section") or "", "")
            quote = m["quote"].replace("\n", " ")
            lines.append(f"- “{quote}”" + (f" *({where})*" if where else ""))
            if m.get("comment"):
                lines.append(f"  - {m['comment']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _runs(par, html_text: str) -> None:
    """Add text with <i> and <b> from a formatted citation as Word runs."""
    for part in re.split(r"(<[ib]>.*?</[ib]>)", html_text):
        if not part:
            continue
        m = re.fullmatch(r"<([ib])>(.*?)</[ib]>", part)
        text = re.sub(r"<[^>]+>", "", m.group(2) if m else part)
        import html
        run = par.add_run(html.unescape(text))
        if m and m.group(1) == "i":
            run.italic = True
        elif m:
            run.bold = True


def docx_bytes(title: str, citation_html: str, marks: List[Dict[str, Any]], doc: Optional[Dict[str, Any]] = None) -> bytes:
    try:
        from docx import Document
        from docx.shared import Pt, RGBColor
    except ImportError as exc:
        raise ImportError('Word export needs python-docx: pip install "omicscout[reader]"') from exc
    secs = section_titles(doc)
    d = Document()
    d.add_heading(f"Notes: {title}", level=1)
    _runs(d.add_paragraph(), citation_html)
    for label, items in grouped(marks).items():
        d.add_heading(LABELS.get(label, label), level=2)
        for m in items:
            p = d.add_paragraph(style="List Bullet")
            p.add_run(f"“{m['quote']}”")
            where = secs.get(m.get("section") or "", "")
            if where:
                r = p.add_run(f"  ({where})")
                r.italic = True
                r.font.color.rgb = RGBColor(0x66, 0x77, 0x77)
            if m.get("comment"):
                c = d.add_paragraph(style="List Bullet 2")
                c.add_run(m["comment"]).font.size = Pt(10)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
