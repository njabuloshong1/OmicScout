"""Key points of a paper without any AI: the authors' own sentences, picked by rules.

* Structured abstracts (Background / Methods / Results / Conclusions) are split
  into their sections.
* Other abstracts get an extractive summary: sentences are scored for findings
  language, numbers and overlap with the title, and the best three are kept in
  their original order.
* Tags list the platforms, tissues, diseases and data accessions mentioned.

Nothing is reworded, so nothing can be made up.
"""
from __future__ import annotations

import re
from typing import Dict, List

from .papers import Paper, find_accessions
from .query import parse_query

SECTION_NAMES = {
    "background": "Background", "introduction": "Background", "motivation": "Background",
    "context": "Background", "purpose": "Aim", "aim": "Aim", "aims": "Aim", "objective": "Aim",
    "objectives": "Aim", "methods": "Methods", "method": "Methods", "design": "Methods",
    "materials and methods": "Methods", "approach": "Methods", "results": "Results",
    "findings": "Results", "conclusion": "Conclusions", "conclusions": "Conclusions",
    "interpretation": "Conclusions", "significance": "Conclusions", "availability": "Data and code",
    "availability and implementation": "Data and code",
}
_HEADING = re.compile(r"(?:^|(?<=[.!?]\s)|(?<=\n))(" + "|".join(sorted(map(re.escape, SECTION_NAMES), key=len,
                                                                            reverse=True)) + r")\s*[:.\-]\s*",
                      flags=re.IGNORECASE)
CUES = ("we show", "we found", "we find", "we demonstrate", "we identify", "we identified", "we reveal",
        "we report", "we present", "we propose", "we develop", "we introduce", "here we", "results show",
        "revealed", "reveals", "identified", "demonstrate", "outperform", "achiev", "significant",
        "enables", "improv", "suggest", "indicate", "in summary", "together", "overall", "our results")
_STOP = {"the", "a", "an", "of", "and", "in", "for", "with", "to", "on", "by", "from", "using", "at", "is",
         "are", "as", "its", "their", "into", "via", "based"}


def sentences(text: str) -> List[str]:
    text = re.sub(r"\s+", " ", text or "").strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])", text)
    return [s.strip() for s in parts if len(s.strip()) > 25]


def structured(abstract: str) -> Dict[str, str]:
    """Split a structured abstract into its labelled sections (empty if it isn't one)."""
    hits = list(_HEADING.finditer(abstract or ""))
    if len(hits) < 2:
        return {}
    out: Dict[str, str] = {}
    for h, nxt in zip(hits, hits[1:] + [None]):
        name = SECTION_NAMES[h.group(1).lower()]
        body = abstract[h.end(): nxt.start() if nxt else len(abstract)].strip()
        if body:
            out[name] = (out.get(name, "") + " " + body).strip()
    return out


def score(sentence: str, index: int, total: int, title_words: set) -> float:
    s = sentence.lower()
    value = 2.0 * sum(c in s for c in CUES[:16]) + 1.0 * sum(c in s for c in CUES[16:])
    value += 1.5 * min(len(re.findall(r"\d+(?:\.\d+)?\s*(?:%|-fold|fold|cells|genes|samples|patients)?", s)), 3)
    words = {w for w in re.findall(r"[a-z0-9\-]+", s)} - _STOP
    value += 1.0 * len(words & title_words)
    if index == total - 1:
        value += 1.5  # the last sentence usually states the conclusion
    if index == 0:
        value -= 1.0  # the first is usually background
    return value


def tags(p: Paper) -> List[str]:
    text = f"{p.title}. {p.abstract}"
    q = parse_query(text)
    out = list(q.platforms) + list(q.tissues) + list(q.diseases)
    if q.species:
        out.append(q.species)
    for kind, ids in {**find_accessions(text), **(p.accessions or {})}.items():
        out += [f"{kind}: {a}" for a in ids[:3]]
    seen, uniq = set(), []
    for t in out:
        if t.lower() not in seen:
            seen.add(t.lower())
            uniq.append(t)
    return uniq[:12]


def key_points(p: Paper, n: int = 3) -> dict:
    if not p.abstract:
        return {"method": "none", "points": [], "sections": {}, "tags": tags(p),
                "note": "No abstract available for this paper."}
    sections = structured(p.abstract)
    if sections:
        order = ["Background", "Aim", "Methods", "Results", "Conclusions", "Data and code"]
        points = [f"{k}: {sections[k]}" for k in order if k in sections and k in ("Results", "Conclusions")]
        return {"method": "structured", "points": points, "sections": {k: sections[k] for k in order if k in sections},
                "tags": tags(p)}
    sents = sentences(p.abstract)
    title_words = {w for w in re.findall(r"[a-z0-9\-]+", p.title.lower())} - _STOP
    ranked = sorted(range(len(sents)), key=lambda i: -score(sents[i], i, len(sents), title_words))[:n]
    return {"method": "extractive", "points": [sents[i] for i in sorted(ranked)], "sections": {},
            "tags": tags(p)}
