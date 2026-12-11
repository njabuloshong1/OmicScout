"""NCI Genomic Data Commons (TCGA, CPTAC, TARGET, CGCI and more) via its public API.

Each result is one project x data type, e.g. "TCGA-LUAD: gene expression".
Only open-access files are listed (raw reads and germline data are
controlled access and need dbGaP approval, so they are out of scope).

Data types fetched:

* expression   - Gene Expression Quantification, STAR - Counts (one TSV per sample)
* mutation     - Masked Somatic Mutation (MAF, one per tumor/normal pair)
* copy_number  - Gene Level Copy Number (one TSV per sample)
* clinical     - Clinical Supplement (per-patient clinical records)
* methylation  - Methylation Beta Value
"""
from __future__ import annotations

import json
from typing import Dict, List

from .. import http, vocab
from ..models import REPORTED, Dataset, RemoteFile
from ..query import Query
from .base import Source

API = "https://api.gdc.cancer.gov"
PORTAL = "https://portal.gdc.cancer.gov/projects/"

DATA_TYPES: Dict[str, Dict] = {
    "expression": {"label": "gene expression (STAR counts)", "category": "Transcriptome Profiling",
                   "filters": {"data_type": ["Gene Expression Quantification"],
                               "analysis.workflow_type": ["STAR - Counts"]}},
    "mutation": {"label": "somatic mutations (MAF)", "category": "Simple Nucleotide Variation",
                 "filters": {"data_type": ["Masked Somatic Mutation"]}},
    "copy_number": {"label": "gene-level copy number", "category": "Copy Number Variation",
                    "filters": {"data_type": ["Gene Level Copy Number"]}},
    "clinical": {"label": "clinical data", "category": "Clinical",
                 "filters": {"data_type": ["Clinical Supplement"]}},
    "methylation": {"label": "DNA methylation (beta values)", "category": "DNA Methylation",
                    "filters": {"data_type": ["Methylation Beta Value"]}},
}


def project_text(p: dict) -> str:
    return " ".join([p.get("project_id", ""), p.get("name", ""), " ".join(p.get("primary_site") or []),
                     " ".join(p.get("disease_type") or []), (p.get("program") or {}).get("name", "")]).lower()


def file_filters(project_id: str, dtype: str) -> dict:
    content = [{"op": "in", "content": {"field": "cases.project.project_id", "value": [project_id]}},
               {"op": "in", "content": {"field": "access", "value": ["open"]}}]
    for field, values in DATA_TYPES[dtype]["filters"].items():
        content.append({"op": "in", "content": {"field": field, "value": values}})
    return {"op": "and", "content": content}


class GDC(Source):
    name = "GDC"
    homepage = "https://portal.gdc.cancer.gov/"

    def _projects(self) -> List[dict]:
        fields = ("project_id,name,primary_site,disease_type,program.name,summary.case_count,"
                  "summary.data_categories.data_category,summary.data_categories.file_count")
        data = http.get_json(f"{API}/projects", params={"size": 500, "fields": fields, "format": "json"})
        return (data.get("data") or {}).get("hits", [])

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        if query.modality != "cancer-genomics":
            return []
        wanted = [d for d in query.data_types if d in DATA_TYPES] or ["expression", "mutation", "copy_number", "clinical"]
        out = []
        for p in self._projects():
            text = project_text(p)
            if query.tissues and not any(vocab.has_phrase(text, ph) for t in query.tissues
                                         for ph in vocab.TISSUES.get(t, [t])):
                continue
            if any(k.lower() not in text for k in query.keywords):
                continue
            programs = [prog for prog in ("tcga", "cptac", "target", "cgci", "hcmi", "mmrf", "cmi")
                        if vocab.has_phrase(query.text.lower(), prog)]
            if programs and not any(p.get("project_id", "").lower().startswith(prog) for prog in programs):
                continue  # "TCGA lung ..." means TCGA projects only
            cats = {c.get("data_category"): c.get("file_count", 0)
                    for c in ((p.get("summary") or {}).get("data_categories") or [])}
            for dtype in wanted:
                if not cats.get(DATA_TYPES[dtype]["category"]):
                    continue
                out.append(self._to_dataset(p, dtype))
        out.sort(key=lambda d: d.get("n_cases") or 0, reverse=True)
        return out[:limit]

    def _to_dataset(self, p: dict, dtype: str) -> Dataset:
        pid = p.get("project_id", "")
        cases = (p.get("summary") or {}).get("case_count")
        ds = Dataset(source=self.name, accession=f"{pid}/{dtype}",
                     title=f"{pid}: {p.get('name', '')}, {DATA_TYPES[dtype]['label']}",
                     url=PORTAL + pid,
                     description=f"{(p.get('program') or {}).get('name', '')} project {pid} ({p.get('name', '')}). "
                                 f"Primary site: {', '.join(p.get('primary_site') or [])}. "
                                 f"Open-access {DATA_TYPES[dtype]['label']} files from the NCI Genomic Data Commons.")
        note = "GDC project metadata"
        ds.set("modality", ["cancer-genomics"], REPORTED, note)
        ds.set("species", ["Homo sapiens"], REPORTED, note)
        site = " ".join(p.get("primary_site") or []) + " " + p.get("name", "")
        ds.set("tissue", vocab.find_all(site, vocab.TISSUES) or [s.lower() for s in p.get("primary_site") or []],
               REPORTED, note)
        ds.set("disease", ["cancer"], REPORTED, note)
        if cases:
            ds.set("n_cases", int(cases), REPORTED, note)
        ds.set("data_types", [dtype], REPORTED, note)
        ds.extra.update(project_id=pid, dtype=dtype)
        return ds

    def list_files(self, ds: Dataset) -> None:
        ds.files_listed = True
        pid, dtype = ds.extra.get("project_id"), ds.extra.get("dtype")
        if not pid or dtype not in DATA_TYPES:
            pid, _, dtype = ds.accession.partition("/")
        params = {"filters": json.dumps(file_filters(pid, dtype)), "size": 10000, "format": "json",
                  "fields": "file_id,file_name,file_size,md5sum"}
        data = http.get_json(f"{API}/files", params=params, timeout=120)
        hits = (data.get("data") or {}).get("hits", [])
        ds.files = [RemoteFile(name=h.get("file_name") or h["file_id"], url=f"{API}/data/{h['file_id']}",
                               size=h.get("file_size"), checksum=f"md5:{h['md5sum']}" if h.get("md5sum") else None)
                    for h in hits if h.get("file_id")]
        ds.set("n_files", len(ds.files), REPORTED, "GDC open-access files")
        if not ds.files:
            ds.warnings.append("No open-access files of this type (the data may be controlled access).")
