"""Turn a paper into a readable document: sections, paragraphs and sentences.

Two inputs:

* open-access papers: the full text from Europe PMC (JATS XML), which keeps the
  authors' own sections, figures and captions;
* any PDF on your computer: text extracted with pypdf, cleaned up (page
  headers and footers, hyphenation, line breaks) and split into sections by
  their headings (Abstract, Introduction, Methods, Results, ...).

Every sentence gets a stable id (``s12``) so the reader can highlight it while
reading aloud and so notes can point back to it. The reference list is left
out of the reading text.
"""
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import http

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"

ABBREV = ("et al.", "e.g.", "i.e.", "Fig.", "Figs.", "fig.", "Ref.", "Refs.", "vs.", "approx.", "ca.", "No.", "Eq.",
          "Eqs.", "Suppl.", "Supplementary Fig.", "Dr.", "Prof.", "St.", "cf.", "resp.", "Inc.", "Ltd.", "Co.",
          "U.S.", "Ext.", "Tab.", "Sect.", "Chap.", "vol.", "pp.")
_SPLIT = re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[\"'(\[]?[A-Z0-9])")


def split_sentences(text: str) -> List[str]:
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return []
    protected = text
    for i, a in enumerate(ABBREV):
        protected = protected.replace(a, a.replace(".", f"\u2063{i}\u2063"))
    protected = re.sub(r"\b([A-Z])\. (?=[A-Z][a-z])", "\\1\u2064 ", protected)  # initials: J. Smith
    protected = re.sub(r"(\d)\.(\d)", "\\1\u2065\\2", protected)  # decimals
    parts = _SPLIT.split(protected)
    out = []
    for p in parts:
        p = re.sub("\u2063(\\d+)\u2063", lambda m: ".", p).replace("\u2064", ".").replace("\u2065", ".")
        if p.strip():
            out.append(p.strip())
    return out


class _Builder:
    """Collects sections and numbers every paragraph and sentence."""

    def __init__(self):
        self.sections: List[Dict[str, Any]] = []
        self.figures: List[Dict[str, Any]] = []
        self.n_par = 0
        self.n_sent = 0

    def section(self, title: str, level: int = 1, kind: str = "") -> Dict[str, Any]:
        sec = {"id": f"sec{len(self.sections) + 1}", "title": title.strip(), "level": level, "kind": kind,
               "paragraphs": []}
        self.sections.append(sec)
        return sec

    def paragraph(self, sec: Dict[str, Any], text: str, kind: str = "text") -> None:
        sents = split_sentences(text)
        if not sents:
            return
        self.n_par += 1
        par = {"id": f"p{self.n_par}", "kind": kind, "sentences": []}
        for s in sents:
            self.n_sent += 1
            par["sentences"].append({"id": f"s{self.n_sent}", "text": s})
        sec["paragraphs"].append(par)

    def result(self, **meta) -> Dict[str, Any]:
        self.sections = [s for s in self.sections if s["paragraphs"] or s["level"] == 1 and s["title"]]
        meta.update(sections=self.sections, figures=self.figures, n_sentences=self.n_sent)
        return meta


# ---------------------------------------------------------------- Europe PMC (JATS XML)

def _text(el: Optional[ET.Element], skip: Tuple[str, ...] = ("table-wrap", "fig", "disp-formula", "supplementary-material")) -> str:
    """Visible text of an element; citations kept as [n]; figures and tables skipped (shown separately)."""
    if el is None:
        return ""
    out = [el.text or ""]
    for child in el:
        tag = child.tag.split("}")[-1]
        if tag in skip:
            pass
        elif tag == "xref" and child.get("ref-type") == "bibr":
            out.append("[" + "".join(child.itertext()).strip() + "]")
        elif tag in ("title", "p", "sec", "list-item", "label"):
            out.append(" " + _text(child, skip) + " ")
        else:
            out.append(_text(child, skip))
        out.append(child.tail or "")
    text = re.sub(r"\s+", " ", "".join(out)).replace("[[", "[").replace("]]", "]")
    text = re.sub(r"\]\s*,?\s*\[", ",", text)  # [1],[2] -> [1,2]
    return re.sub(r"\s+([.,;:])", "\\1", text).strip()


def _figure_url(pmcid: str, href: str) -> str:
    if not href:
        return ""
    name = href if re.search(r"\.(jpe?g|png|gif)$", href, re.I) else href + ".jpg"
    return f"https://europepmc.org/articles/{pmcid}/bin/{name}"


def parse_jats(xml: str, pmcid: str = "") -> Dict[str, Any]:
    root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    b = _Builder()
    for el in root.iter():  # namespaced attributes (xlink:href) are easier without prefixes
        for k in list(el.attrib):
            if "}" in k:
                el.attrib[k.split("}")[-1]] = el.attrib.pop(k)
    art = root.find(".//article-meta")
    title = _text(art.find(".//article-title")) if art is not None else ""
    abstracts = [a for a in root.iter("abstract") if a.get("abstract-type") in (None, "", "abstract")]
    if abstracts:
        sec = b.section("Abstract", 1, "abstract")
        for a in abstracts[:1]:
            parts = a.findall("./sec")
            if parts:
                for p in parts:
                    label = _text(p.find("title"))
                    body = " ".join(_text(x) for x in p.findall(".//p"))
                    b.paragraph(sec, (label + ": " if label else "") + body)
            else:
                for p in a.findall(".//p"):
                    b.paragraph(sec, _text(p))

    seen_figs: set = set()

    def add_fig(fig: ET.Element, section: str = "") -> None:
        fid = fig.get("id", "") or f"fig{len(b.figures) + 1}"
        if fid in seen_figs:
            return
        seen_figs.add(fid)
        g = fig.find(".//graphic")
        cap = fig.find("caption")
        b.figures.append({"id": fid, "label": _text(fig.find("label")), "section": section,
                          "caption": _text(cap, skip=()) if cap is not None else "",
                          "url": _figure_url(pmcid, g.get("href", "")) if g is not None and pmcid else ""})

    def walk(sec_el: ET.Element, level: int) -> None:
        sec = b.section(_text(sec_el.find("title")) or "Section", level, (sec_el.get("sec-type") or "").lower())
        for child in sec_el:
            tag = child.tag.split("}")[-1]
            if tag == "p":
                b.paragraph(sec, _text(child))
            elif tag == "sec":
                walk(child, min(level + 1, 3))
            elif tag in ("list",):
                for item in child.iter("list-item"):
                    b.paragraph(sec, _text(item))
            elif tag == "fig":
                add_fig(child, sec["id"])

    body = root.find(".//body")
    if body is not None:
        loose = [c for c in body if c.tag.split("}")[-1] == "p"]
        if loose:
            sec = b.section("Main text", 1)
            for p in loose:
                b.paragraph(sec, _text(p))
        for s_el in body.findall("./sec"):
            if "supplementary" not in _text(s_el.find("title")).lower():
                walk(s_el, 1)
    back = root.find(".//back")
    if back is not None:  # availability statements etc. are worth reading; the reference list is not
        for el in back:
            tag = el.tag.split("}")[-1]
            if tag not in ("sec", "notes", "ack"):
                continue
            t = (_text(el.find("title")) or ("Acknowledgements" if tag == "ack" else "")).lower()
            kind = (el.get("notes-type") or "").lower()
            if any(w in t or w in kind for w in ("availab", "contribution", "acknowledg", "competing", "coi", "funding")):
                if el.find("title") is None:
                    ET.SubElement(el, "title").text = "Acknowledgements"
                walk(el, 1)
    for fig in root.iter("fig"):  # figures kept at the end of the article (floats-group)
        add_fig(fig)
    return b.result(title=title, source="Europe PMC full text (open access)")


def find_pmcid(p) -> Optional[str]:
    if p.pmcid:
        return p.pmcid
    q = f'DOI:"{p.doi}"' if p.doi else (f"EXT_ID:{p.pmid} AND SRC:MED" if p.pmid else "")
    if not q:
        return None
    try:
        res = http.get_json(f"{EPMC}/search", params={"query": q, "format": "json", "resultType": "lite"}, timeout=30)
    except http.HttpError:
        return None
    for r in (res.get("resultList") or {}).get("result", []):
        if r.get("pmcid"):
            return r["pmcid"]
    return None


def from_europepmc(p) -> Optional[Dict[str, Any]]:
    pmcid = find_pmcid(p)
    if not pmcid:
        return None
    try:
        xml = http.get_text(f"{EPMC}/{pmcid}/fullTextXML", timeout=60)
    except http.HttpError:
        return None
    if "<body" not in xml:
        return None  # some records carry only the abstract
    doc = parse_jats(xml, pmcid)
    doc["pmcid"] = pmcid
    return doc


# ---------------------------------------------------------------- PDF

HEADINGS = ["abstract", "summary", "introduction", "background", "results", "results and discussion", "discussion",
            "conclusion", "conclusions", "methods", "materials and methods", "methods and materials",
            "experimental procedures", "online methods", "star methods", "experimental section", "materials",
            "data availability", "code availability", "data and code availability", "availability",
            "acknowledgements", "acknowledgments", "author contributions", "competing interests",
            "declaration of interests", "funding", "limitations", "related work", "experiments",
            "supplementary information", "significance", "main"]
STOP = {"references", "bibliography", "literature cited", "references and notes", "works cited"}
_NUMBERED = re.compile(r"^(?:\d+(?:\.\d+)*\.?|[IVX]+\.)\s+([A-Z][A-Za-z ,\-:&/()]{2,70})$")


def _heading(line: str) -> Optional[Tuple[str, int]]:
    s = line.strip().rstrip(":").strip()
    if not s or len(s) > 80:
        return None
    low = re.sub(r"^(?:\d+(?:\.\d+)*\.?|[ivx]+\.)\s+", "", s.lower()).strip()
    if low in STOP:
        return ("References", -1)
    if low in HEADINGS:
        return (s if not s.isupper() else s.title(), 1)
    m = _NUMBERED.match(s)
    words = m.group(1).split() if m else []
    plausible = bool(words) and len(words[0]) >= 3 and any(len(w) >= 4 and w[0].isalpha() for w in words) \
        and not (len(words) == 1 and words[0].isupper()) and not re.search(r"\bparams?\b", s, re.I)
    if m and plausible and not s.endswith(".") and len(words) <= 10:
        depth = s.split()[0].count(".") + (0 if s.split()[0].endswith(".") else 1)
        return (s, 1 if depth <= 1 else 2)
    return None


def _pdf_pages(path: Path) -> Tuple[List[str], Dict[str, str]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ImportError('Reading PDFs needs pypdf: pip install "omicscout[reader]"') from exc
    r = PdfReader(str(path))
    meta = {}
    try:
        info = r.metadata or {}
        meta = {"title": str(info.get("/Title") or ""), "author": str(info.get("/Author") or "")}
    except Exception:
        pass
    pages = []
    for pg in r.pages:
        try:
            pages.append(pg.extract_text() or "")
        except Exception:
            pages.append("")
    return pages, meta


_TRAIL_NUM = re.compile(r"^(.*?\D)(\d{1,4})$")


def strip_line_numbers(lines_by_page: List[List[str]]) -> List[List[str]]:
    """Manuscripts number every line (or every 5th); pypdf glues the number to the text ('low-dose20').
    Remove numbers that form a steady sequence, and leave ordinary numbers (IL6, CD8) alone."""
    cands = []
    for pi, pl in enumerate(lines_by_page):
        for li, ln in enumerate(pl):
            m = _TRAIL_NUM.match(ln)
            if m:
                cands.append((pi, li, int(m.group(2))))
    if len(cands) < 8:
        return lines_by_page
    diffs = Counter(b[2] - a[2] for a, b in zip(cands, cands[1:]))
    step = max((1, 5, 10), key=lambda d: diffs.get(d, 0))
    if diffs.get(step, 0) < max(8, 0.25 * len(cands)):
        return lines_by_page
    drop = set()
    for i, (pi, li, n) in enumerate(cands):
        prev_ok = i > 0 and n - cands[i - 1][2] == step
        next_ok = i + 1 < len(cands) and cands[i + 1][2] - n == step
        if prev_ok or next_ok:
            drop.add((pi, li))
    out = []
    for pi, pl in enumerate(lines_by_page):
        out.append([_TRAIL_NUM.match(ln).group(1).rstrip() if (pi, li) in drop else ln for li, ln in enumerate(pl)])
    return out


def parse_pdf_text(pages: List[str], meta: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    meta = meta or {}
    lines_by_page = strip_line_numbers([[ln.strip() for ln in p.splitlines()] for p in pages])
    # lines repeated on many pages are running headers/footers
    counts = Counter(k for pl in lines_by_page for k in {re.sub(r"\d+", "#", ln) for ln in pl if ln})  # pages per line
    repeated = {k for k, c in counts.items() if len(pages) >= 3 and c >= max(3, len(pages) // 2)}
    lines: List[str] = []
    for pl in lines_by_page:
        for ln in pl:
            if not ln or re.sub(r"\d+", "#", ln) in repeated or re.fullmatch(r"\d{1,4}", ln):
                continue
            lines.append(ln)
    title = meta.get("title") or ""
    if not title or len(title) < 8 or title.lower().startswith(("microsoft word", "untitled")) or title.endswith((".pdf", ".docx")):
        title = next((ln for ln in lines[:15] if 15 < len(ln) < 250 and not _heading(ln)), lines[0] if lines else "")
    b = _Builder()
    sec = b.section("Beginning", 1, "front")
    buf: List[str] = []

    def flush():
        if buf:
            text = ""
            for ln in buf:
                if text.endswith("-") and ln[:1].islower():
                    text = text[:-1] + ln  # re-join hyphenated words
                else:
                    text = (text + " " + ln) if text else ln
            b.paragraph(sec, text)
            buf.clear()

    for i, ln in enumerate(lines):
        h = _heading(ln)
        if h:
            flush()
            if h[1] == -1:
                break  # the reference list: stop reading
            sec = b.section(h[0], h[1])
            continue
        buf.append(ln)
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        # a short line ending a sentence, followed by a capitalized line, usually ends a paragraph
        if ln.endswith((".", ":", "?", "!")) and len(ln) < 0.75 * max(len(x) for x in buf) and nxt[:1].isupper():
            flush()
    flush()
    return b.result(title=title, source="PDF on this computer (text extracted; layout may be imperfect)")


def from_pdf(path: Path) -> Dict[str, Any]:
    pages, meta = _pdf_pages(Path(path))
    if not any(p.strip() for p in pages):
        raise ValueError("This PDF has no text layer (it is probably a scan), so it can't be read aloud.")
    doc = parse_pdf_text(pages, meta)
    m = re.search(r"\b(10\.\d{4,9}/[^\s\"<>]+[^\s\"<>.,;)\]])", " ".join(pages[:2]))
    if m:
        doc["doi_guess"] = m.group(1)
    doc["pdf_path"] = str(path)
    doc["pages"] = len(pages)
    return doc


def pdf_key(path: Path) -> str:
    p = Path(path).resolve()
    return "file:" + hashlib.sha1(str(p).lower().encode()).hexdigest()[:16]


def document(p=None, pdf: Optional[Path] = None) -> Dict[str, Any]:
    """The readable document for a paper (open-access full text first, then its PDF) or for a PDF file."""
    if pdf is not None:
        return from_pdf(pdf)
    doc = from_europepmc(p)
    if doc:
        return doc
    if p.pdf_path and Path(p.pdf_path).exists():
        return from_pdf(Path(p.pdf_path))
    if p.abstract:
        b = _Builder()
        sec = b.section("Abstract", 1, "abstract")
        b.paragraph(sec, p.abstract)
        return b.result(title=p.title, source="Abstract only (no open-access full text or PDF found)",
                        abstract_only=True)
    raise LookupError("No open-access full text, PDF or abstract found for this paper. Open its PDF instead.")
