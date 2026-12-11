"""cBioPortal for Cancer Genomics (www.cbioportal.org) via its public API.

Each public study (TCGA PanCancer Atlas, MSK-IMPACT, CPTAC, CCLE cell lines and
hundreds of published cohorts) is one result. A study's data types come from
its molecular profiles; clinical data is part of every study. The download is
the study's complete DataHub archive (mutations, copy number, expression where
available, clinical tables), served from cBioPortal's public DataHub bucket.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from .. import http, vocab
from ..models import REPORTED, Dataset, RemoteFile
from ..query import Query
from .base import Source, strip_html

API = "https://www.cbioportal.org/api"
STUDY_URL = "https://www.cbioportal.org/study/summary?id="
DATAHUB = "https://cbioportal-datahub.s3.amazonaws.com/{}.tar.gz"
PROFILE_TYPES = {"MRNA_EXPRESSION": "expression", "MUTATION_EXTENDED": "mutation",
                 "COPY_NUMBER_ALTERATION": "copy_number", "METHYLATION": "methylation",
                 "STRUCTURAL_VARIANT": "mutation"}
CELL_LINE = re.compile(r"ccle|cell[ _-]?line|depmap|nci-?60|gdsc", re.IGNORECASE)


def study_text(s: dict) -> str:
    return " ".join([s.get("studyId", ""), s.get("name", ""), strip_html(s.get("description", "")),
                     s.get("cancerTypeId", "")]).lower()


def data_types(profiles: List[dict], study: dict) -> List[str]:
    found = {PROFILE_TYPES[p.get("molecularAlterationType")] for p in profiles
             if p.get("molecularAlterationType") in PROFILE_TYPES}
    if any("methylation" in (p.get("name") or "").lower() for p in profiles):
        found.add("methylation")
    found.add("clinical")
    if CELL_LINE.search(study.get("studyId", "") + " " + study.get("name", "")):
        found.add("cell_line")
    return sorted(found)


class CBioPortal(Source):
    name = "cBioPortal"
    homepage = "https://www.cbioportal.org/"
    _cache: Optional[List[dict]] = None

    def _studies(self) -> List[dict]:
        if CBioPortal._cache is None:
            CBioPortal._cache = http.get_json(f"{API}/studies", params={"projection": "SUMMARY", "pageSize": 100000},
                                              timeout=90)
        return CBioPortal._cache

    def _profiles(self, study_id: str) -> List[dict]:
        try:
            return http.get_json(f"{API}/studies/{study_id}/molecular-profiles")
        except http.HttpError:
            return []

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        if query.modality != "cancer-genomics":
            return []
        want_lines = "cell_line" in query.data_types
        hits = []
        for s in self._studies():
            if s.get("publicStudy") is False:
                continue
            text = study_text(s)
            is_line = bool(CELL_LINE.search(s.get("studyId", "") + " " + s.get("name", "")))
            if want_lines != is_line:
                continue  # cell line studies only when cell lines were asked for, and only then
            if query.tissues and not any(vocab.has_phrase(text, ph) for t in query.tissues
                                         for ph in vocab.TISSUES.get(t, [t])):
                continue
            if any(k.lower() not in text for k in query.keywords):
                continue
            if "tcga" in query.text.lower() and "tcga" not in text:
                continue
            hits.append(s)
        hits.sort(key=lambda s: s.get("allSampleCount") or 0, reverse=True)
        hits = hits[: limit * 2]
        with ThreadPoolExecutor(max_workers=8) as pool:
            profiles = list(pool.map(lambda s: self._profiles(s["studyId"]), hits))
        out = []
        for s, prof in zip(hits, profiles):
            types = data_types(prof, s)
            needed = [d for d in query.data_types if d not in ("cell_line", "clinical")]
            if needed and not set(needed) & set(types):
                continue
            out.append(self._to_dataset(s, types))
        return out[:limit]

    def _to_dataset(self, s: dict, types: List[str]) -> Dataset:
        sid = s["studyId"]
        ds = Dataset(source=self.name, accession=sid, title=s.get("name", sid), url=STUDY_URL + sid,
                     description=strip_html(s.get("description", ""))[:3000],
                     published=(s.get("importDate") or "")[:10] or None)
        ds.publications = [f"PMID:{p.strip()}" for p in (s.get("pmid") or "").split(",") if p.strip()][:5]
        note = "cBioPortal study metadata"
        ds.set("modality", ["cancer-genomics"], REPORTED, note)
        ds.set("data_types", types, REPORTED, "cBioPortal molecular profiles")
        text = study_text(s)
        tissues = vocab.find_all(text, vocab.TISSUES)
        if tissues:
            ds.set("tissue", tissues, REPORTED, note)
        ds.set("disease", ["cancer"], REPORTED, note)
        if s.get("allSampleCount"):
            ds.set("n_samples", int(s["allSampleCount"]), REPORTED, note)
        ds.set("species", ["Mus musculus"] if re.search(r"mouse|murine|mm10|mus musculus", text) else ["Homo sapiens"],
               REPORTED, note)
        ds.files = [RemoteFile(name=f"{sid}.tar.gz", url=DATAHUB.format(sid))]
        ds.files_listed = True
        return ds
