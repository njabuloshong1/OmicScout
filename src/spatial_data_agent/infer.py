"""Infer dataset metadata from free text (titles, descriptions, keywords).

Everything set here is labeled ``inferred``: it is a hint for ranking, never a
fact. File inspection (``inspector.py``) later replaces it with ``verified``
values.
"""
from __future__ import annotations

import re
from typing import Optional

from . import vocab
from .models import INFERRED, Dataset

_GENE_PATTERNS = [
    r"(\d[\d,]*)\s*-?\s*(?:gene|genes)\s+(?:panel|targets?)",
    r"panel\s+of\s+(\d[\d,]*)\s+genes",
    r"(\d[\d,]*)\s*-?\s*plex",
    r"(\d[\d,]*)\s+(?:targeted\s+)?genes",
    r"xenium\s+prime\s+(\d)\s*k",
]


def infer_gene_count(text: str) -> Optional[int]:
    low = text.lower()
    for pat in _GENE_PATTERNS:
        m = re.search(pat, low)
        if m:
            raw = m.group(1).replace(",", "")
            try:
                n = int(raw)
            except ValueError:
                continue
            if "prime" in pat:
                n *= 1000
            if 10 <= n <= 60000:
                return n
    return None


def infer_cell_count(text: str) -> Optional[int]:
    m = re.search(r"(\d[\d,\.]*)\s*(million|k|thousand)?\s+cells", text.lower())
    if not m:
        return None
    try:
        value = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    mult = {"million": 1e6, "k": 1e3, "thousand": 1e3}.get(m.group(2) or "", 1)
    n = int(value * mult)
    return n if n >= 100 else None


def apply_text_inference(ds: Dataset, extra_text: str = "") -> None:
    title = ds.title or ""
    text = " ".join([title, ds.description or "", extra_text])
    note = "from title/description"

    platforms = vocab.find_platforms(text)
    if platforms:
        # Prefer platforms named in the title; they describe the record itself.
        title_platforms = vocab.find_platforms(title)
        ds.set("platform", title_platforms or platforms, INFERRED, note)
    mods = vocab.modalities(text)
    if mods:
        ds.set("modality", mods, INFERRED, note)
    species = vocab.find_all(text, vocab.SPECIES)
    if species:
        ds.set("species", species, INFERRED, note)
    tissues = vocab.find_all(text, vocab.TISSUES)
    if tissues:
        ds.set("tissue", tissues, INFERRED, note)
    diseases = vocab.find_all(text, vocab.DISEASES)
    if diseases:
        ds.set("disease", diseases, INFERRED, note)
    genes = infer_gene_count(text)
    if genes:
        ds.set("n_genes", genes, INFERRED, note)
    cells = infer_cell_count(text)
    if cells:
        ds.set("n_cells", cells, INFERRED, note)
    low = text.lower()
    if any(vocab.has_phrase(low, p) for p in ("cell type annotation", "cell-type annotation",
                                               "annotated cell types", "cell type labels",
                                               "cell-type labels", "annotated")):
        ds.set("annotations", True, INFERRED, note)
    if any(vocab.has_phrase(low, p) for p in vocab.REFERENCE_PHRASES):
        ds.set("scrna_reference", True, INFERRED, note)
    pres = vocab.find_first(low, vocab.PRESERVATION)
    if pres:
        ds.set("preservation", pres, INFERRED, note)


def infer_from_filenames(ds: Dataset) -> None:
    """Platform hints from file names, e.g. 'cell_feature_matrix.h5' implies Xenium."""
    names = " ".join([f.name.lower() for f in ds.files] + [n.lower() for n in ds.get("archive_contents", []) or []])
    if not names:
        return
    hints = []
    if "xenium" in names or "cell_feature_matrix" in names or "transcripts.parquet" in names:
        hints.append("Xenium")
    if "visiumhd" in names or "visium_hd" in names or "square_008um" in names or "square_002um" in names:
        hints.append("Visium HD")
    elif "visium" in names or "tissue_positions" in names:
        hints.append("Visium")
    if "cell_by_gene" in names or "merscope" in names or "detected_transcripts" in names:
        hints.append("MERSCOPE")
    if "exprmat" in names or "cosmx" in names or "fov_positions" in names:
        hints.append("CosMx")
    if ".dcc" in names or ".pkc" in names or "geomx" in names:
        hints.append("GeoMx")
    if hints:
        ds.set("platform_from_files", hints, INFERRED, "from file names")
        title_platforms = vocab.find_platforms(ds.title or "")
        if title_platforms and not set(title_platforms) & set(hints):
            ds.warnings.append(
                f"Title says {', '.join(title_platforms)} but file names look like {', '.join(hints)}."
            )
