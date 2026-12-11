"""Score datasets against a query and explain every point awarded or lost.

Weights reflect how much each criterion matters to a typical spatial
transcriptomics user; evidence strength scales them (a file-verified match
counts more than a guess from a title).
"""
from __future__ import annotations

from typing import Iterable, List, Optional, Set

from .models import INFERRED, REPORTED, VERIFIED, Dataset, human_size
from .query import Query

WEIGHTS = {"data_types": 3.0, "modality": 3.0, "platform": 4.0, "species": 2.0, "tissue": 2.0, "disease": 2.0, "genes": 3.0,
           "cells": 1.5, "annotations": 2.5, "reference": 1.5, "preservation": 1.0, "keyword": 1.0}
STRENGTH = {VERIFIED: 1.0, REPORTED: 0.9, INFERRED: 0.6}


def _as_set(value) -> Set[str]:
    if value is None:
        return set()
    if isinstance(value, (list, tuple, set)):
        return {str(v) for v in value}
    return {str(value)}


def _platforms(ds: Dataset) -> tuple:
    for key in ("platform",):
        if ds.status(key) == VERIFIED:
            return _as_set(ds.get(key)), VERIFIED
    from_files = _as_set(ds.get("platform_from_files"))
    text = _as_set(ds.get("platform"))
    if from_files:
        return from_files, INFERRED
    return text, ds.status("platform") or INFERRED


def score(ds: Dataset, q: Query) -> None:
    ds.score = 0.0
    ds.reasons = []
    notes: List[str] = []

    def award(kind: str, status: Optional[str], label: str, sign: float = 1.0) -> None:
        pts = WEIGHTS[kind] * STRENGTH.get(status or INFERRED, 0.6) * sign
        ds.score += pts
        tag = f" ({status})" if status else ""
        ds.reasons.append(f"{'+' if pts >= 0 else '-'} {label}{tag}")

    have_mod = _as_set(ds.get("modality"))
    if have_mod:
        st = ds.status("modality")
        if q.modality in have_mod:
            award("modality", st, f"{q.modality} data")
        else:
            award("modality", st, f"{'/'.join(sorted(have_mod))} data, not {q.modality}", -1)

    if q.modality == "cancer-genomics" and q.data_types:
        have_types = _as_set(ds.get("data_types"))
        wanted = set(q.data_types)
        if have_types & wanted:
            award("data_types", ds.status("data_types"), "has " + ", ".join(sorted(have_types & wanted)).replace("_", " "))
        elif have_types:
            notes.append("none of the requested data types")

    if q.platforms:
        have, st = _platforms(ds)
        if have & set(q.platforms):
            award("platform", st, "platform " + ", ".join(sorted(have & set(q.platforms))))
        elif have:
            award("platform", st, "platform is " + ", ".join(sorted(have)) + ", not requested", -1)
        else:
            notes.append("platform not stated")

    if q.species:
        have = _as_set(ds.get("species"))
        st = ds.status("species")
        if q.species in have:
            award("species", st, q.species)
        elif have:
            award("species", st, "species " + ", ".join(sorted(have)), -1.5)
        else:
            notes.append("species not stated")

    for kind, wanted, key in (("tissue", q.tissues, "tissue"), ("disease", q.diseases, "disease")):
        if not wanted:
            continue
        have = _as_set(ds.get(key))
        hit = have & set(wanted)
        if hit:
            award(kind, ds.status(key), f"{kind} {', '.join(sorted(hit))}")
        elif have and ds.status(key) in (VERIFIED, REPORTED):
            award(kind, ds.status(key), f"{kind} is {', '.join(sorted(have))}", -1)
        else:
            notes.append(f"{kind} not confirmed")

    if q.min_genes:
        n = ds.get("n_genes")
        st = ds.status("n_genes")
        if n is None:
            notes.append(f"gene count unknown (need ≥{q.min_genes:,})")
        elif n >= q.min_genes:
            award("genes", st, f"{n:,} genes ≥ {q.min_genes:,}")
        else:
            award("genes", st, f"only {n:,} genes < {q.min_genes:,}", -1.5)

    if q.min_cells:
        n = ds.get("n_cells")
        if n is not None:
            sign = 1 if n >= q.min_cells else -1
            award("cells", ds.status("n_cells"), f"{n:,} cells vs ≥{q.min_cells:,}", sign)

    if q.require_annotations:
        if ds.get("annotations"):
            award("annotations", ds.status("annotations"), "cell-type annotations")
        else:
            notes.append("annotations not confirmed")
    if q.require_reference:
        if ds.get("scrna_reference"):
            award("reference", ds.status("scrna_reference"), "scRNA-seq reference mentioned")
        else:
            notes.append("no scRNA-seq reference mentioned")
    if q.preservation and ds.get("preservation") == q.preservation:
        award("preservation", ds.status("preservation"), q.preservation)

    text = f"{ds.title} {ds.description}".lower()
    for kw in q.keywords:
        if kw.lower() in text:
            award("keyword", INFERRED, f"mentions '{kw}'")

    # Practical factors: can it be downloaded, and how big is it?
    if ds.download == "direct" and ds.files:
        ds.score += 0.5
        size = ds.total_size
        ds.reasons.append(f"+ {len(ds.files)} downloadable file(s), {human_size(size)}")
    elif ds.download == "manual":
        ds.score -= 2.0  # a portal is a pointer, not a dataset; keep it below real matches
        ds.reasons.append("· vendor portal: browse and download by hand")
    elif ds.download == "restricted":
        ds.score -= 1.0
        ds.reasons.append("- access restricted")
    if notes:
        ds.reasons.append("? " + "; ".join(notes))


def rank(datasets: Iterable[Dataset], q: Query) -> List[Dataset]:
    items = list(datasets)
    for ds in items:
        score(ds, q)
    return sorted(items, key=lambda d: d.score, reverse=True)
