"""Turn a plain-language request into a structured search query.

The rule-based parser below needs no API key and handles requests such as
"human lung cancer Xenium datasets with at least 1,000 genes". An optional LLM
parser (see ``llm.py``) can refine it, but the agent never depends on one.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from . import vocab

STOPWORDS = {
    "a", "an", "and", "any", "are", "at", "be", "by", "data", "dataset", "datasets",
    "find", "for", "from", "get", "give", "i", "in", "is", "least", "me", "more",
    "most", "need", "of", "on", "or", "please", "public", "publicly", "available",
    "search", "show", "some", "spatial", "than", "that", "the", "to", "transcriptomics",
    "transcriptomic", "want", "which", "with", "without", "existing", "corresponding",
    "genes", "gene", "cells", "cell", "samples", "minimum", "min", "over", "plus",
    "having", "has", "have", "all", "download", "analyse", "analyze", "suitable",
    "only", "also", "it", "its", "like",
}


COMMON_SPECIES = {"Homo sapiens": "human", "Mus musculus": "mouse", "Rattus norvegicus": "rat",
                  "Danio rerio": "zebrafish", "Macaca mulatta": "macaque"}


@dataclass
class Query:
    text: str
    platforms: List[str] = field(default_factory=list)
    species: Optional[str] = None
    tissues: List[str] = field(default_factory=list)
    diseases: List[str] = field(default_factory=list)
    min_genes: Optional[int] = None
    min_cells: Optional[int] = None
    require_annotations: bool = False
    require_reference: bool = False
    preservation: Optional[str] = None
    modality: str = "spatial"  # "spatial", "single-cell" or "cancer-genomics"
    data_types: List[str] = field(default_factory=list)  # cancer-genomics: expression, mutation, ...
    keywords: List[str] = field(default_factory=list)  # words not covered above
    parsed_by: str = "rules"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def search_text(self, include_species: bool = True) -> str:
        """A compact keyword string for repositories with free-text search."""
        parts: List[str] = []
        for p in self.platforms:
            parts.append(vocab.PLATFORM_SEARCH_TERMS.get(p, [p])[0])
        parts += self.tissues
        parts += [d for d in self.diseases if d != "healthy"]
        parts += self.keywords
        if include_species and self.species:
            parts.append(COMMON_SPECIES.get(self.species, self.species))
        if not self.platforms:
            parts.append({"single-cell": "single-cell RNA-seq", "cancer-genomics": "cancer genomics"}.get(
                self.modality, "spatial transcriptomics"))
        return " ".join(dict.fromkeys(parts))

    def describe(self) -> str:
        bits = [{"single-cell": "single-cell reference data", "cancer-genomics": "cancer genomics data"}.get(
            self.modality, "spatial data")]
        if self.data_types:
            bits.append("data: " + ", ".join(d.replace("_", " ") for d in self.data_types))
        if self.platforms:
            bits.append("platform: " + " or ".join(self.platforms))
        if self.species:
            bits.append("species: " + self.species)
        if self.tissues:
            bits.append("tissue: " + ", ".join(self.tissues))
        if self.diseases:
            bits.append("condition: " + ", ".join(self.diseases))
        if self.min_genes:
            bits.append(f"at least {self.min_genes:,} genes")
        if self.min_cells:
            bits.append(f"at least {self.min_cells:,} cells")
        if self.require_annotations:
            bits.append("cell-type labels required")
        if self.require_reference:
            bits.append("matching scRNA-seq reference wanted")
        if self.preservation:
            bits.append(self.preservation)
        if self.keywords:
            bits.append("keywords: " + " ".join(self.keywords))
        return "; ".join(bits)


_NUM = r"(\d[\d,\.]*)\s*(k|K|thousand)?"
_MIN_WORDS = r"(?:at\s+least|>=|≥|more\s+than|over|minimum(?:\s+of)?|min\.?|>)"


def _to_int(num: str, suffix: Optional[str]) -> int:
    value = float(num.replace(",", ""))
    if suffix:
        value *= 1000
    return int(value)


def _extract_min(text: str, noun: str) -> Optional[int]:
    patterns = [
        rf"{_MIN_WORDS}\s*{_NUM}\s*{noun}",
        rf"{_NUM}\s*\+\s*{noun}",
        rf"{_NUM}\s*{noun}\s*(?:or\s+more|minimum|\+)",
    ]
    for pat in patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            return _to_int(m.group(1), m.group(2))
    return None


def parse_query(text: str, modality: Optional[str] = None) -> Query:
    """modality: force "spatial" or "single-cell"; by default it is read from the text."""
    q = Query(text=text.strip())
    low = text.lower()

    q.platforms = vocab.find_platforms(low)
    q.species = vocab.find_first(low, vocab.SPECIES)
    q.tissues = vocab.find_all(low, vocab.TISSUES)
    q.diseases = vocab.find_all(low, vocab.DISEASES)
    q.min_genes = _extract_min(low, r"(?:genes?|targets?|plex)")
    q.min_cells = _extract_min(low, r"cells?")
    if q.min_genes is None and re.search(r"\b(?:prime\s*)?5k\b", low) and "Xenium" in q.platforms:
        q.min_genes = 5000
    q.require_annotations = any(vocab.has_phrase(low, p) for p in vocab.ANNOTATION_PHRASES)
    q.require_reference = any(vocab.has_phrase(low, p) for p in vocab.REFERENCE_PHRASES)
    q.preservation = vocab.find_first(low, vocab.PRESERVATION)

    # Spatial wins whenever a spatial platform or the word "spatial" appears; then a mention of
    # scRNA-seq means "with a matching reference". Otherwise single-cell words switch modes.
    found = vocab.modalities(low)
    if modality in ("spatial", "single-cell", "cancer-genomics"):
        q.modality = modality
    elif "spatial" in found or not found:
        q.modality = "spatial"
    elif "single-cell" in found:
        q.modality = "single-cell"
    else:
        q.modality = "cancer-genomics"
    if q.modality == "cancer-genomics":
        q.require_reference = False
        q.data_types = [k for k, ps in vocab.GENOMICS_DATA_TYPES.items() if any(vocab.has_phrase(low, p) for p in ps)]
        if not q.data_types or q.data_types == ["cell_line"]:
            q.data_types += ["expression", "mutation", "copy_number", "clinical"]
    if q.modality == "single-cell":
        q.require_reference = False
        if re.search(r"\breferences?\b", low):
            q.require_annotations = True  # a reference is only useful for annotation if it has labels

    # Whatever is left over becomes free-text keywords (e.g. "Atera", "TLS").
    covered = set()
    for table in (vocab.PLATFORMS, vocab.SPECIES, vocab.TISSUES, vocab.DISEASES, vocab.PRESERVATION):
        for phrases in table.values():
            for p in phrases:
                covered.update(p.split())
    for p in (vocab.ANNOTATION_PHRASES + vocab.REFERENCE_PHRASES + vocab.SINGLE_CELL_PHRASES + vocab.SPATIAL_PHRASES
              + vocab.GENOMICS_PHRASES):
        covered.update(re.split(r"[\s-]+", p))
        covered.add(p)
    covered.update({"reference", "references", "atlas", "rna-seq", "rna", "seq", "sc", "sn", "data", "databases",
                    "database", "copy", "number", "profiling"})
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9\-\+]*", text)
    for tok in tokens:
        t = tok.lower()
        if t in STOPWORDS or t in covered or len(t) < 2:
            continue
        if re.fullmatch(r"\d+k?", t) or t in {"k", "thousand", "prime"}:
            continue
        if tok not in q.keywords:
            q.keywords.append(tok)
    return q
