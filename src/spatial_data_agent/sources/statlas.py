"""Spatial Transcriptomics Data Atlas (spatial.kilianmaire.com).

A curated catalog of published spatial transcriptomics studies with platform,
tissue, species, condition, panel and links to the deposited data (GEO,
Zenodo, figshare...). Open read-only API, no key.

How the agent uses it:

* Curated fields are labeled ``reported`` (``inferred`` when the atlas marks an
  entry as low confidence, i.e. filled from the abstract only).
* When a study's data link points to a GEO or Zenodo record that is also in
  the results, the atlas metadata is merged into that record instead of being
  listed twice (see ``agent.Agent._merge_atlas``).
* Otherwise the study is listed on its own and its files are fetched from the
  linked GEO/Zenodo records, so it can be downloaded directly.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from .. import http, vocab
from ..infer import infer_gene_count
from ..models import INFERRED, REPORTED, Dataset
from ..query import Query
from .base import Source

API = "https://spatial.kilianmaire.com/api/studies"
HOME = "https://spatial.kilianmaire.com/"

SPECIES_TO_ATLAS = {"Homo sapiens": "human", "Mus musculus": "mouse", "Rattus norvegicus": "rat",
                    "Danio rerio": "zebrafish", "Macaca mulatta": "macaque"}
ATLAS_TO_SPECIES = {v: k for k, v in SPECIES_TO_ATLAS.items()}
PLATFORM_TO_ATLAS = {"MERSCOPE": "MERFISH", "CODEX/PhenoCycler": "CODEX"}
CONDITION_TO_ATLAS = {"cancer": "cancer", "healthy": "healthy", "fibrosis": "fibrotic",
                      "inflammation": "inflammatory", "neurodegeneration": "neurodegenerative",
                      "infection": "infection"}
ATLAS_TO_CONDITION = {v: k for k, v in CONDITION_TO_ATLAS.items()}
DOWNLOADABLE = "raw,processed"


def panel_size(panel: str) -> Optional[int]:
    """'Human Lung (289) + 50 custom' -> 339; '5K' -> 5000; otherwise the usual text rules."""
    if not panel:
        return None
    low = panel.lower()
    nums = [int(n) for n in re.findall(r"\((\d{2,5})\)", low)] + \
           [int(n) for n in re.findall(r"(\d{1,5})\s*(?:\+\s*)?custom", low)]
    if nums:
        return sum(nums)
    m = re.search(r"\b(\d{1,2})\s*k\b", low)
    if m:
        return int(m.group(1)) * 1000
    return infer_gene_count(panel)


def zenodo_id(accession: str, url: str = "") -> Optional[str]:
    for text in (accession or "", url or ""):
        m = re.search(r"zenodo\.(\d+)", text) or re.search(r"/records?/(\d+)", text)
        if m:
            return m.group(1)
    return accession if (accession or "").isdigit() else None


def linked_uids(ds: Dataset) -> List[str]:
    """Catalog ids (e.g. 'GEO:GSE123', 'Zenodo:456') of the records a study's data links point to."""
    out = []
    for link in ds.extra.get("data_links", []):
        repo = (link.get("repo") or "").lower()
        acc = (link.get("accession") or "").strip()
        if repo == "geo" and re.fullmatch(r"GSE\d+", acc):
            out.append(f"GEO:{acc}")
        elif repo == "zenodo":
            zid = zenodo_id(acc, link.get("url", ""))
            if zid:
                out.append(f"Zenodo:{zid}")
    return out


def to_dataset(s: Dict) -> Dataset:
    links = s.get("data_links") or []
    doi = s.get("doi")
    url = (f"https://doi.org/{doi}" if doi else
           next((l.get("url") for l in links if l.get("url")), HOME))
    data_txt = "; ".join(f"{l.get('repo', '')} {l.get('accession', '')} ({l.get('content', '')})" for l in links)
    desc = " ".join(x for x in (
        s.get("tissue_detail") or "",
        f"Panel: {s['panel']}." if s.get("panel") else "",
        f"Also: {s['other_platforms']}." if s.get("other_platforms") else "",
        f"Data: {data_txt}." if data_txt else "",
        s.get("notes") or "") if x)
    ds = Dataset(source="ST Atlas", accession=s.get("atlas_id") or str(s.get("id")), title=s.get("title") or "",
                 url=url, description=desc, doi=doi,
                 published=str(s["year"]) if s.get("year") else None)
    if s.get("pmid"):
        ds.publications.append(f"PMID:{s['pmid']}")
    elif doi:
        ds.publications.append(doi)
    ds.extra["data_links"] = links
    ds.extra["atlas_id"] = ds.accession
    ds.extra["data_status"] = s.get("data_status")

    status = REPORTED if (s.get("confidence") or "").lower() == "high" else INFERRED
    note = "ST Atlas curation" + ("" if status == REPORTED else f" ({s.get('confidence') or 'unrated'} confidence)")
    ds.set("modality", ["spatial"], status, note)
    platforms = s.get("platforms") or ([s["main_platform"]] if s.get("main_platform") else [])
    mapped = vocab.find_platforms(" ".join(platforms))
    ds.set("platform", mapped or platforms, status, note)
    species = [ATLAS_TO_SPECIES.get(x, x) for x in s.get("species") or []]
    ds.set("species", species, status, note)
    tissues = s.get("tissues_all") or ([s["tissue"]] if s.get("tissue") else [])
    t_mapped = vocab.find_all(" ".join(t.replace("_", " ") for t in tissues), vocab.TISSUES)
    ds.set("tissue", t_mapped or tissues, status, note)
    if s.get("condition") in ATLAS_TO_CONDITION:
        ds.set("disease", [ATLAS_TO_CONDITION[s["condition"]]], status, note)
    if s.get("n_sections"):
        ds.set("n_samples", int(s["n_sections"]), status, note)
    if s.get("panel"):
        ds.set("panel", s["panel"], status, note)
        n = panel_size(s["panel"])
        if n:
            ds.set("n_genes", n, INFERRED, "from the atlas panel description")
    prep = vocab.find_first(s.get("sample_prep") or "", vocab.PRESERVATION)
    if prep:
        ds.set("preservation", prep, status, note)
    if any("scrna" in (l.get("content") or "").lower() for l in links) or \
            re.search(r"sc(?:rna|-rna)|snrna|single[- ]cell", s.get("other_platforms") or "", re.I):
        ds.set("scrna_reference", True, status, note)
    if s.get("resolution"):
        ds.set("resolution", s["resolution"], status, note)
    if s.get("data_status") not in ("raw", "processed"):
        ds.download = "restricted" if s.get("data_status") in ("controlled", "on_request") else ds.download
    return ds


class STAtlas(Source):
    name = "ST Atlas"
    homepage = HOME

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        if query.modality == "single-cell":
            return []  # the atlas only covers spatial studies
        params = {"status": DOWNLOADABLE, "limit": 100 if (query.keywords or len(query.tissues) > 1) else limit}
        if query.tissues:
            params["tissue"] = query.tissues[0].replace(" ", "_")
        if query.species in SPECIES_TO_ATLAS:
            params["species"] = SPECIES_TO_ATLAS[query.species]
        known = [p for p in query.platforms if p in vocab.SPATIAL_PLATFORMS]
        if known:
            params["platform"] = ",".join(PLATFORM_TO_ATLAS.get(p, p) for p in known)
        conds = [CONDITION_TO_ATLAS[d] for d in query.diseases if d in CONDITION_TO_ATLAS]
        if conds:
            params["condition"] = ",".join(conds)
        data = http.get_json(API, params=params)
        studies = data.get("results", []) if isinstance(data, dict) else data
        out = []
        for s in studies:
            text = " ".join(str(s.get(k) or "") for k in ("title", "tissue_detail", "panel", "notes",
                                                         "other_platforms", "disease_detail")).lower()
            text += " " + " ".join(s.get("tissues_all") or [])
            if any(not vocab.has_phrase(text, t) and not any(vocab.has_phrase(text, p) for p in vocab.TISSUES.get(t, []))
                   for t in query.tissues[1:]):
                continue
            if any(k.lower() not in text for k in query.keywords):
                continue
            out.append(to_dataset(s))
        return out[:limit]

    def list_files(self, ds: Dataset) -> None:
        """Fetch files from the GEO/Zenodo records the study links to."""
        from . import get_sources
        ds.files_listed = True
        for uid in linked_uids(ds):
            repo, acc = uid.split(":", 1)
            try:
                src = get_sources([repo])[0]
                rec = src.get(acc)
                if rec is None:
                    continue
                if not rec.files_listed:
                    src.list_files(rec)
            except Exception as exc:
                ds.warnings.append(f"Could not list files of {uid}: {str(exc)[:100]}")
                continue
            for f in rec.files:
                f.name = f"{acc}/{f.name}" if len(linked_uids(ds)) > 1 else f.name
                ds.files.append(f)
            ds.extra.setdefault("files_from", []).append(uid)
        if not ds.files and ds.extra.get("data_links"):
            others = [l.get("url") for l in ds.extra["data_links"] if l.get("url")]
            if others:
                ds.warnings.append("Data is hosted outside GEO/Zenodo; open the data link(s) to download: "
                                   + ", ".join(others[:3]))
