"""Citations for papers: complete the details from Crossref, then format them.

Styles: APA 7, Vancouver, IEEE, Nature and Harvard, as plain text and as HTML
(with italics and bold, so pasting into Word keeps the formatting). Reference
lists are sorted the way each style expects: alphabetically for APA and
Harvard, in the order given (citation order) for the numbered styles.
Also BibTeX and RIS files for Zotero, EndNote, Mendeley and LaTeX.
"""
from __future__ import annotations

import html
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

from . import http
from .config import env
from .papers import Paper, surname

STYLES = {
    "apa": "APA 7th",
    "vancouver": "Vancouver",
    "ieee": "IEEE",
    "nature": "Nature",
    "harvard": "Harvard",
}
NUMBERED = {"vancouver", "ieee", "nature"}


# ---------------------------------------------------------------- details

def enrich(p: Paper) -> Paper:
    """Fill in volume, issue, pages and structured author names from Crossref (needs a DOI)."""
    if not p.doi or p.enriched:
        return p
    try:
        msg = http.get_json(f"https://api.crossref.org/works/{p.doi}",
                            params={"mailto": env("EMAIL")}, timeout=20, retries=2).get("message", {})
    except http.HttpError:
        return p
    p.volume = p.volume or str(msg.get("volume") or "")
    p.issue = p.issue or str(msg.get("issue") or "")
    p.pages = p.pages or str(msg.get("page") or msg.get("article-number") or "")
    short = (msg.get("short-container-title") or [""])[0]
    if short:
        p.journal_abbrev = short
    container = (msg.get("container-title") or [""])[0]
    if container and not p.journal:
        p.journal = container
    if not p.year:
        parts = (msg.get("published") or msg.get("issued") or {}).get("date-parts") or [[None]]
        p.year = parts[0][0]
    people = [[a.get("family", ""), a.get("given", "")] for a in msg.get("author", []) if a.get("family")]
    if people:
        p.author_parts = people
    p.enriched = True
    if msg.get("type") == "posted-content":
        p.kind = "preprint"
        p.journal = p.journal or (msg.get("institution") or [{}])[0].get("name", "") or msg.get("publisher", "")
    return p


def people(p: Paper) -> List[Tuple[str, str]]:
    """(family, given) for each author, from Crossref when available, else parsed from the display names."""
    if p.author_parts:
        return [(f, g) for f, g in p.author_parts]
    out = []
    for a in p.authors:
        if not a:
            continue
        fam = surname(a)
        rest = a.replace(",", " ").replace(fam, "", 1).strip()
        if rest.replace(".", "").replace(" ", "").isupper() and len(rest.replace(".", "").replace(" ", "")) <= 3:
            given = " ".join(rest.replace(".", ""))  # 'Shongwe NS' -> 'N S'
        else:
            given = rest
        out.append((fam, given))
    return out


def initials(given: str, dots: bool = True, space: bool = True) -> str:
    parts = [w for w in re.split(r"[\s.]+", given) if w]
    out = []
    for w in parts:
        sub = [s[0].upper() for s in w.split("-") if s]
        out.append("-".join(s + ("." if dots else "") for s in sub))
    return (" " if space and dots else "").join(out)


def _doi_url(p: Paper) -> str:
    return f"https://doi.org/{p.doi}" if p.doi else (p.url or "")


def _pages(p: Paper) -> str:
    return (p.pages or "").replace("--", "–").replace("-", "–")


def _title(p: Paper) -> str:
    return re.sub(r"\s+", " ", p.title).strip().rstrip(".")


# ---------------------------------------------------------------- styles
# Each returns (plain, html). In html, the journal is italic; for Nature, the volume is bold.

def _apa(p: Paper) -> Tuple[str, str]:
    names = [f"{f}, {initials(g)}".strip().rstrip(",") for f, g in people(p)]
    if len(names) > 20:
        names = names[:19] + ["…", names[-1]]
        auth = ", ".join(names[:-2]) + ", … " + names[-1]
    elif len(names) > 1:
        auth = ", ".join(names[:-1]) + ", & " + names[-1]
    else:
        auth = names[0] if names else ""
    year = f"({p.year or 'n.d.'})"
    vol = p.volume or ""
    issue = f"({p.issue})" if p.issue else ""
    pre = " [Preprint]" if p.kind == "preprint" else ""
    if p.kind == "preprint":
        tail_plain, tail_html = p.journal, html.escape(p.journal)
    else:
        tail_plain = ", ".join(x for x in (p.journal, f"{vol}{issue}" if vol else "", _pages(p)) if x)
        tail_html = ", ".join(x for x in (f"<i>{html.escape(p.journal)}</i>" if p.journal else "",
                                          f"<i>{html.escape(vol)}</i>{html.escape(issue)}" if vol else "",
                                          html.escape(_pages(p))) if x)
    url = _doi_url(p)
    plain = f"{auth} {year}. {_title(p)}{pre}. {tail_plain}{'.' if tail_plain else ''} {url}".strip()
    h = (f"{html.escape(auth)} {year}. {html.escape(_title(p))}{pre}. {tail_html}{'.' if tail_html else ''} "
         f"{html.escape(url)}").strip()
    return plain, h


def _vancouver(p: Paper) -> Tuple[str, str]:
    names = [f"{f} {initials(g, dots=False, space=False)}".strip() for f, g in people(p)]
    auth = ", ".join(names[:6]) + (", et al." if len(names) > 6 else ".") if names else ""
    loc = f"{p.year or ''}"
    if p.volume:
        loc += f";{p.volume}" + (f"({p.issue})" if p.issue else "")
    if p.pages:
        loc += f":{p.pages}"
    doi = f" doi:{p.doi}" if p.doi else (f" Available from: {p.url}" if p.url else "")
    journal = (p.journal_abbrev or p.journal) + (" [Preprint]" if p.kind == "preprint" else "")
    plain = f"{auth} {_title(p)}. {journal}. {loc}.{doi}".replace(" . ", " ").strip()
    h = f"{html.escape(auth)} {html.escape(_title(p))}. {html.escape(journal)}. {html.escape(loc)}.{html.escape(doi)}"
    return plain, h.replace(" . ", " ").strip()


def _ieee(p: Paper) -> Tuple[str, str]:
    names = [f"{initials(g)} {f}".strip() for f, g in people(p)]
    if len(names) > 6:
        auth = names[0] + " et al."
    elif len(names) > 2:
        auth = ", ".join(names[:-1]) + ", and " + names[-1]
    else:
        auth = " and ".join(names)
    bits = [f"vol. {p.volume}" if p.volume else "", f"no. {p.issue}" if p.issue else "",
            (f"pp. {_pages(p)}" if "-" in (p.pages or "") or "–" in (p.pages or "") else f"Art. no. {p.pages}")
            if p.pages else "", str(p.year or "")] + (["preprint"] if p.kind == "preprint" else [])
    rest = ", ".join(b for b in bits if b)
    doi = f", doi: {p.doi}." if p.doi else "."
    plain = f'{auth}, "{_title(p)}," {p.journal}, {rest}{doi}'
    h = f'{html.escape(auth)}, "{html.escape(_title(p))}," <i>{html.escape(p.journal)}</i>, {html.escape(rest)}{html.escape(doi)}'
    return plain, h


def _nature(p: Paper) -> Tuple[str, str]:
    names = [f"{f}, {initials(g, space=False)}".strip().rstrip(",") for f, g in people(p)]
    if len(names) > 5:
        auth = names[0] + " et al."
    elif len(names) > 1:
        auth = ", ".join(names[:-1]) + " & " + names[-1]
    else:
        auth = names[0] if names else ""
    vol, pages = p.volume or "", _pages(p)
    if p.kind == "preprint":
        vol = "(preprint)"
    plain = f"{auth} {_title(p)}. {p.journal} {vol}{', ' + pages if pages else ''} ({p.year or 'n.d.'})."
    h = (f"{html.escape(auth)} {html.escape(_title(p))}. <i>{html.escape(p.journal)}</i> <b>{html.escape(vol)}</b>"
         f"{', ' + html.escape(pages) if pages else ''} ({p.year or 'n.d.'}).")
    return re.sub(r"\s+", " ", plain), re.sub(r"\s+", " ", h)


def _harvard(p: Paper) -> Tuple[str, str]:
    names = [f"{f}, {initials(g, space=False)}".strip().rstrip(",") for f, g in people(p)]
    if len(names) > 3:
        auth = names[0] + " et al."
    elif len(names) > 1:
        auth = ", ".join(names[:-1]) + " and " + names[-1]
    else:
        auth = names[0] if names else ""
    vi = (p.volume + (f"({p.issue})" if p.issue else "")) if p.volume else ""
    pg = f"pp. {_pages(p)}" if p.pages and ("-" in p.pages or "–" in p.pages) else (p.pages or "")
    tail = ", ".join(x for x in (vi, pg) if x)
    doi = f" doi:{p.doi}." if p.doi else (f" Available at: {p.url}." if p.url else "")
    if p.kind == "preprint":
        tail = "Preprint"
    plain = f"{auth} ({p.year or 'n.d.'}) '{_title(p)}', {p.journal}{', ' + tail if tail else ''}.{doi}"
    h = (f"{html.escape(auth)} ({p.year or 'n.d.'}) '{html.escape(_title(p))}', <i>{html.escape(p.journal)}</i>"
         f"{', ' + html.escape(tail) if tail else ''}.{html.escape(doi)}")
    return plain, h


FORMATTERS = {"apa": _apa, "vancouver": _vancouver, "ieee": _ieee, "nature": _nature, "harvard": _harvard}


def _sort_key(p: Paper):
    fam = people(p)[0][0] if people(p) else p.title
    plain = unicodedata.normalize("NFKD", fam).encode("ascii", "ignore").decode().lower()
    return (plain, p.year or 0, p.title.lower())


def reference_list(papers: List[Paper], style: str = "apa") -> List[Dict[str, str]]:
    """Formatted references in the order the style expects, numbered where it numbers them."""
    if style not in FORMATTERS:
        raise ValueError(f"Unknown style {style!r}. Choose from: {', '.join(STYLES)}")
    ordered = papers if style in NUMBERED else sorted(papers, key=_sort_key)
    out = []
    for i, p in enumerate(ordered, 1):
        plain, h = FORMATTERS[style](p)
        if style in NUMBERED:
            label = f"[{i}] " if style == "ieee" else f"{i}. "
            plain, h = label + plain, label + h
        out.append({"key": p.key, "text": plain, "html": h})
    return out


def in_text(p: Paper, style: str = "apa", number: Optional[int] = None) -> str:
    """How to cite it in the text: (Shongwe et al., 2026), [3] or superscript number."""
    if style in NUMBERED:
        return f"[{number or 1}]" if style == "ieee" else f"({number or 1})" if style == "vancouver" else str(number or 1)
    names = [f for f, _ in people(p)]
    year = p.year or "n.d."
    if not names:
        who = _title(p)[:30]
    elif len(names) == 1:
        who = names[0]
    elif len(names) == 2:
        who = f"{names[0]} {'&' if style == 'apa' else 'and'} {names[1]}"
    else:
        who = f"{names[0]} et al."
    return f"({who}, {year})" if style == "apa" else f"({who} {year})"


# ---------------------------------------------------------------- files

def _bibkey(p: Paper, used: set) -> str:
    fam = people(p)[0][0] if people(p) else "anon"
    fam = unicodedata.normalize("NFKD", fam).encode("ascii", "ignore").decode()
    word = (re.findall(r"[A-Za-z]{4,}", p.title) or ["paper"])[0].lower()
    base = re.sub(r"\W", "", f"{fam.lower()}{p.year or ''}{word}") or "ref"
    key, n = base, 0
    while key in used:
        n += 1
        key = base + "abcdefghijklmnopqrstuvwxyz"[(n - 1) % 26]
    used.add(key)
    return key


def bibtex(papers: List[Paper]) -> str:
    used: set = set()
    out = []
    for p in papers:
        names = " and ".join(f"{f}, {g}".strip().rstrip(",") for f, g in people(p))
        fields = [("title", "{" + _title(p) + "}"), ("author", names), ("journal", p.journal),
                  ("year", str(p.year or "")), ("volume", p.volume), ("number", p.issue),
                  ("pages", (p.pages or "").replace("-", "--")), ("doi", p.doi or ""), ("pmid", p.pmid or ""),
                  ("url", p.url)]
        body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields if v)
        kind = "misc" if p.kind == "preprint" else "article"
        out.append(f"@{kind}{{{_bibkey(p, used)},\n{body}\n}}\n")
    return "\n".join(out)


def ris(papers: List[Paper]) -> str:
    out = []
    for p in papers:
        lines = ["TY  - " + ("UNPB" if p.kind == "preprint" else "JOUR"), f"TI  - {_title(p)}"]
        lines += [f"AU  - {f}, {g}".rstrip(", ") for f, g in people(p)]
        sp, _, ep = (p.pages or "").replace("–", "-").partition("-")
        for tag, val in (("JO", p.journal), ("PY", p.year), ("VL", p.volume), ("IS", p.issue), ("SP", sp),
                         ("EP", ep), ("DO", p.doi), ("UR", p.url), ("AB", p.abstract)):
            if val:
                lines.append(f"{tag}  - {val}")
        out.append("\n".join(lines + ["ER  - ", ""]))
    return "\n".join(out)
