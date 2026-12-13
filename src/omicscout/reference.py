"""Find single-cell references that match a spatial dataset, for cell-type annotation.

Works from a local folder (OmicScout reads the platform, species and tissue
from the files and the folder name) or from a dataset in the catalog, and
the user can fill in or correct species, tissue and disease.

Candidates come from CZ CELLxGENE Discover: every dataset there has curated
Cell Ontology labels, which is what an annotation reference needs. Each
candidate gets a score with the reasons behind it:

* same species (required) and same tissue (required when the tissue is known)
* same disease scores highest; healthy tissue of the same organ comes next
* more cells and more distinct cell types are better (finer labels to transfer)
* droplet or plate single-cell assays are preferred over nuclei-only data
* very large downloads are marked so nobody fetches 20 GB by accident
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import vocab
from .models import Dataset
from .sources import cellxgene as cx

GB = 1024 ** 3


def context_from_folder(folder: Path) -> Dict[str, Any]:
    """Species, tissue, disease and platform of a local dataset, with where each came from."""
    from .inspector import inspect_path
    from .query import parse_query
    rep = inspect_path(Path(folder))
    ctx: Dict[str, Any] = {"platform": None, "species": None, "tissue": None, "disease": None, "n_genes": None,
                           "sources": {}, "samples": len(rep["samples"])}
    for s in rep["samples"]:
        ctx["platform"] = ctx["platform"] or s.get("platform")
        ctx["n_genes"] = ctx["n_genes"] or s.get("n_genes")
        if s.get("species") and not ctx["species"]:
            ctx["species"] = vocab.find_first(str(s["species"]), vocab.SPECIES) or str(s["species"])
            ctx["sources"]["species"] = "instrument metadata"
        if s.get("tissue") and not ctx["tissue"]:
            t = vocab.find_first(str(s["tissue"]), vocab.TISSUES)
            if t:
                ctx["tissue"] = t
                ctx["sources"]["tissue"] = "instrument metadata"
    words = " ".join([Path(folder).name] + [str(s.get("platform_info", {}).get("panel_name", "")) for s in rep["samples"]])
    q = parse_query(words.replace("_", " ").replace("-", " "))
    if not ctx["tissue"] and q.tissues:
        ctx["tissue"] = q.tissues[0]
        ctx["sources"]["tissue"] = "folder or panel name"
    if not ctx["disease"] and q.diseases:
        ctx["disease"] = q.diseases[0]
        ctx["sources"]["disease"] = "folder or panel name"
    if not ctx["species"] and q.species:
        ctx["species"] = q.species
        ctx["sources"]["species"] = "folder or panel name"
    return ctx


def context_from_dataset(ds: Dataset) -> Dict[str, Any]:
    def first(name):
        v = ds.get(name)
        return (v or [None])[0] if isinstance(v, list) else v
    ctx = {"platform": first("platform"), "species": first("species"), "tissue": first("tissue"),
           "disease": first("disease"), "n_genes": ds.get("n_genes"), "sources": {}, "samples": None}
    for k in ("species", "tissue", "disease"):
        if ctx[k]:
            ctx["sources"][k] = f"{ds.source} record"
    return ctx


def _labels(rec, key):
    return [x.lower() for x in cx._labels(rec.get(key))]


def score(rec: Dict[str, Any], ctx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Score one CELLxGENE record as a reference; None if it doesn't qualify."""
    assays = " ".join(cx._labels(rec.get("assay")))
    if cx.SPATIAL_ASSAYS.search(assays):
        return None  # a reference should be dissociated single-cell data
    organisms = cx._labels(rec.get("organism"))
    if ctx.get("species") and organisms and ctx["species"] not in organisms:
        return None
    text = cx._text(rec)
    reasons: List[str] = []
    s = 0.0
    tissue = ctx.get("tissue")
    if tissue:
        if not any(vocab.has_phrase(text, p) for p in vocab.TISSUES.get(tissue, [tissue])):
            return None
        s += 3
        reasons.append(f"same tissue ({tissue})")
    diseases = _labels(rec, "disease")
    disease = ctx.get("disease")
    if disease and disease != "healthy":
        if any(vocab.has_phrase(text, p) for p in vocab.DISEASES.get(disease, [disease])):
            s += 3
            reasons.append(f"same disease ({disease})")
        elif "normal" in diseases:
            s += 1
            reasons.append("healthy tissue of the same organ")
        else:
            s -= 1
            reasons.append(f"different disease ({', '.join(diseases[:3])})")
    elif "normal" in diseases:
        s += 1.5
        reasons.append("healthy tissue")
    n = int(rec.get("cell_count") or 0)
    if n:
        s += min(math.log10(max(n, 1)) - 3, 3)  # 1k cells: 0, 1M cells: +3
        reasons.append(f"{n:,} cells")
    n_types = len(cx._labels(rec.get("cell_type")))
    if n_types:
        s += min(n_types / 25, 2)
        reasons.append(f"{n_types} annotated cell types")
    if "10x" in assays.lower() or "smart-seq" in assays.lower():
        s += 0.5
    suspension = " ".join(str(x) for x in (rec.get("suspension_type") or [])).lower()
    if "nucle" in suspension or "nuclei" in assays.lower() or "snrna" in assays.lower():
        if "cell" not in suspension:
            reasons.append("single-nucleus data (fewer cytoplasmic transcripts)")
            s -= 0.7
        else:
            reasons.append("mix of cells and nuclei")
            s -= 0.2
    if _fetal_only(cx._labels(rec.get("development_stage"))) and not ctx.get("fetal"):
        reasons.append("fetal or embryonic tissue only")
        s -= 2
    n_tissues = len(cx._labels(rec.get("tissue")))
    if tissue and n_tissues > 3:
        reasons.append(f"multi-tissue ({n_tissues} tissues; keep only {tissue} cells after download)")
        s -= 0.5
    size = sum(int(a.get("filesize") or 0) for a in rec.get("assets") or [] if str(a.get("filetype", "")).upper() == "H5AD")
    if size > 10 * GB:
        s -= 2.5
        reasons.append(f"large download ({size / GB:.0f} GB)")
    elif size > 3 * GB:
        s -= 0.5
    return {"score": round(s, 2), "reasons": reasons, "size": size, "n_cells": n, "n_cell_types": n_types,
            "cell_types": cx._labels(rec.get("cell_type"))[:60], "assays": cx._labels(rec.get("assay")),
            "diseases": cx._labels(rec.get("disease"))}


FETAL_WORDS = ("fetal", "embryonic", "carnegie", "post-fertilization", "gestational", "prenatal", "fetus")


def _fetal_only(stages: List[str]) -> bool:
    return bool(stages) and all(any(w in st.lower() for w in FETAL_WORDS) for st in stages)


def find(ctx: Dict[str, Any], limit: int = 10, log: Callable[[str], None] = lambda m: None) -> List[Dict[str, Any]]:
    if not ctx.get("species"):
        ctx["species"] = "Homo sapiens"
        ctx["sources"]["species"] = "assumed (not found in the data); change it if needed"
    log("Reading the CELLxGENE catalog (cached for a week)…")
    index = cx.load_index()
    out = []
    for rec in index:
        sc = score(rec, ctx)
        if sc:
            ds = cx.to_dataset(rec)
            out.append({**sc, "dataset": ds})
    out.sort(key=lambda r: -r["score"])
    log(f"{len(out)} matching references; showing the best {min(limit, len(out))}")
    return out[:limit]
