"""CZ CELLxGENE Discover: curated single-cell datasets with standardized cell-type labels.

The public Curation API returns the metadata of every public dataset in one
response. The agent caches that list for a week (it is large) and filters it
locally, so repeated searches are instant. Every CELLxGENE dataset has
curated cell-type annotations (Cell Ontology terms), which makes it the best
first stop for annotation references.
"""
from __future__ import annotations

from ..config import env
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import http, vocab
from ..models import REPORTED, Dataset, RemoteFile
from ..query import Query
from .base import Source

API = "https://api.cellxgene.cziscience.com/curation/v1/datasets"
CACHE_DAYS = 7
SPATIAL_ASSAYS = re.compile(r"visium|slide-seq|merfish|xenium|cosmx|stereo|spatial", re.IGNORECASE)


def _labels(items: Any) -> List[str]:
    out = []
    for it in items or []:
        if isinstance(it, dict) and it.get("label"):
            out.append(str(it["label"]))
        elif isinstance(it, str):
            out.append(it)
    return out


def cache_path() -> Path:
    from ..catalog import default_home
    d = default_home() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d / "cellxgene_datasets.json"


def load_index(refresh: bool = False) -> List[Dict[str, Any]]:
    path = cache_path()
    if not refresh and path.exists() and time.time() - path.stat().st_mtime < CACHE_DAYS * 86400:
        return json.loads(path.read_text(encoding="utf-8"))
    data = http.get_json(API, timeout=180)
    if isinstance(data, dict):  # tolerate a wrapped response
        data = data.get("datasets") or data.get("data") or []
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


def _doi(citation: str) -> Optional[str]:
    m = re.search(r"doi\.org/(10\.\S+?)[;\s]", (citation or "") + " ")
    return m.group(1) if m else None


def to_dataset(rec: Dict[str, Any]) -> Dataset:
    did = rec.get("dataset_id") or rec.get("id") or ""
    title = rec.get("title") or rec.get("name") or did
    tissues, diseases = _labels(rec.get("tissue")), _labels(rec.get("disease"))
    organisms, assays = _labels(rec.get("organism")), _labels(rec.get("assay"))
    cell_types = _labels(rec.get("cell_type"))
    ds = Dataset(
        source="CELLxGENE",
        accession=did,
        title=title,
        url=rec.get("explorer_url") or f"https://cellxgene.cziscience.com/e/{did}.cxg/",
        description=f"Assay: {', '.join(assays)}. Tissue: {', '.join(tissues)}. Disease: {', '.join(diseases)}. "
                    f"{len(cell_types)} annotated cell types. {rec.get('citation') or ''}".strip(),
        published=(rec.get("published_at") or rec.get("revised_at") or "")[:10] or None,
    )
    pub = _doi(rec.get("citation", ""))
    if pub:
        ds.publications.append(pub)
    note = "CELLxGENE curated metadata"
    ds.set("modality", ["spatial"] if any(SPATIAL_ASSAYS.search(a) for a in assays) else ["single-cell"], REPORTED, note)
    ds.set("species", [vocab.find_first(o, vocab.SPECIES) or o for o in organisms], REPORTED, note)
    mapped_t = vocab.find_all(" ".join(tissues), vocab.TISSUES)
    ds.set("tissue", mapped_t or tissues, REPORTED, note)
    mapped_d = vocab.find_all(" ".join(diseases), vocab.DISEASES)
    if any(d.lower() == "normal" for d in diseases):
        mapped_d.append("healthy")
    ds.set("disease", sorted(set(mapped_d)) or diseases, REPORTED, note)
    ds.set("assay", assays, REPORTED, note)
    ds.set("platform", vocab.find_platforms(" ".join(assays)) or assays, REPORTED, note)
    if rec.get("cell_count"):
        ds.set("n_cells", int(rec["cell_count"]), REPORTED, note)
    if cell_types:
        ds.set("annotations", True, REPORTED, "curated Cell Ontology labels")
        ds.set("n_cell_types", len(cell_types), REPORTED, note)
        ds.set("cell_types", cell_types[:300], REPORTED, note)
    if rec.get("mean_genes_per_cell"):
        ds.set("mean_genes_per_cell", round(float(rec["mean_genes_per_cell"]), 1), REPORTED, note)
    for a in rec.get("assets") or []:
        if str(a.get("filetype", "")).upper() == "H5AD" and a.get("url"):
            ds.files.append(RemoteFile(name=f"{did}.h5ad", url=a["url"], size=a.get("filesize")))
    ds.files_listed = True
    return ds


def _text(rec: Dict[str, Any]) -> str:
    return " ".join([str(rec.get("title", ""))] + _labels(rec.get("tissue")) + _labels(rec.get("disease"))
                    + _labels(rec.get("assay")) + _labels(rec.get("organism"))).lower()


def matches(rec: Dict[str, Any], q: Query) -> bool:
    text = _text(rec)
    organisms = _labels(rec.get("organism"))
    if q.species and organisms and q.species not in organisms:
        return False
    if q.tissues and not any(vocab.has_phrase(text, p) for t in q.tissues for p in vocab.TISSUES.get(t, [t])):
        return False
    for d in q.diseases:
        if d == "healthy":
            if not any(x.lower() == "normal" for x in _labels(rec.get("disease"))):
                return False
        elif not any(vocab.has_phrase(text, p) for p in vocab.DISEASES.get(d, [d])):
            return False
    assays = " ".join(_labels(rec.get("assay")))
    is_spatial = bool(SPATIAL_ASSAYS.search(assays))
    if q.modality == "spatial" and not is_spatial:
        return False
    if q.platforms and not set(vocab.find_platforms(assays)) & set(q.platforms):
        return False
    if q.min_cells and (rec.get("cell_count") or 0) < q.min_cells:
        return False
    for kw in q.keywords:
        if kw.lower() not in text:
            return False
    return True


class CELLxGENE(Source):
    name = "CELLxGENE"
    homepage = "https://cellxgene.cziscience.com/datasets"

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        if query.modality == "cancer-genomics":
            return []
        index = load_index(refresh=bool(env("REFRESH_CELLXGENE")))
        hits = [r for r in index if matches(r, query)]
        hits.sort(key=lambda r: r.get("cell_count") or 0, reverse=True)
        return [to_dataset(r) for r in hits[:limit]]
