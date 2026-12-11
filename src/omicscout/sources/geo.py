"""NCBI Gene Expression Omnibus (GEO) via the E-utilities API."""
from __future__ import annotations

from ..config import env
import os
import re
from typing import List, Optional

from .. import http
from ..models import REPORTED, Dataset, RemoteFile
from ..query import Query
from ..vocab import DISEASES, PLATFORM_SEARCH_TERMS
from .base import Source

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
_UNITS = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}


def build_term(q: Query) -> str:
    parts: List[str] = []
    if q.platforms:
        terms = [t for p in q.platforms for t in PLATFORM_SEARCH_TERMS.get(p, [p])]
        parts.append("(" + " OR ".join(f'"{t}"' for t in dict.fromkeys(terms)) + ")")
    elif q.modality == "cancer-genomics":
        terms = {"expression": '"RNA-seq" OR "expression profiling"', "mutation": '"whole exome" OR mutation',
                 "copy_number": '"copy number"', "methylation": "methylation", "clinical": "", "cell_line": '"cell line"'}
        ors = " OR ".join(t for t in (terms[d] for d in q.data_types) if t)
        parts.append(f"({ors})" if ors else '("RNA-seq")')
    elif q.modality == "single-cell":
        parts.append('("single cell" OR "single-cell" OR scRNA-seq OR snRNA-seq OR "single nucleus")')
    else:
        parts.append('("spatial transcriptomics" OR Xenium OR Visium OR MERSCOPE OR CosMx OR MERFISH)')
    for t in q.tissues:
        parts.append(f'"{t}"')
    for d in q.diseases:
        if d == "cancer":
            parts.append("(cancer OR tumor OR carcinoma OR tumour)")
        elif d != "healthy":
            parts.append("(" + " OR ".join(f'"{p}"' for p in DISEASES[d][:3]) + ")")
    for k in q.keywords:
        parts.append(f'"{k}"')
    if q.species:
        parts.append(f'"{q.species}"[Organism]')
    parts.append("gse[ETYP]")
    return " AND ".join(parts)


def _common_params() -> dict:
    return {
        "tool": "omicscout",
        "email": env("EMAIL") or os.environ.get("NCBI_EMAIL"),
        "api_key": os.environ.get("NCBI_API_KEY"),
    }


def suppl_url(ftplink: str, accession: str) -> str:
    if ftplink:
        url = ftplink.replace("ftp://", "https://").rstrip("/")
        return url + "/suppl/"
    stub = re.sub(r"\d{1,3}$", "nnn", accession)
    return f"https://ftp.ncbi.nlm.nih.gov/geo/series/{stub}/{accession}/suppl/"


def parse_listing(html: str, base: str) -> List[RemoteFile]:
    """Parse an NCBI FTP-over-HTTPS directory listing."""
    files = []
    for m in re.finditer(
        r'<a href="([^"?/][^"]*)">[^<]*</a>\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\s+([\d\.]+)([KMGT]?)',
        html,
    ):
        name, num, unit = m.group(1), m.group(3), m.group(4)
        size: Optional[int] = int(float(num) * _UNITS[unit])
        files.append(RemoteFile(name=name, url=base + name, size=size))
    if not files:  # fall back to bare links when sizes are missing
        for m in re.finditer(r'<a href="([^"?/][^"]*)">', html):
            name = m.group(1)
            if name.startswith("http") or name.startswith(".."):
                continue
            files.append(RemoteFile(name=name, url=base + name))
    return files


def parse_filelist(text: str) -> List[str]:
    """Names of the files packed inside GEO RAW tar archives (filelist.txt)."""
    names = []
    for line in text.splitlines():
        cols = line.split("\t")
        if len(cols) >= 2 and cols[0].strip().lower() == "file":
            names.append(cols[1].strip())
    return names


class GEO(Source):
    name = "GEO"
    homepage = "https://www.ncbi.nlm.nih.gov/geo/"

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        params = dict(_common_params(), db="gds", term=build_term(query), retmax=limit, retmode="json")
        found = http.get_json(f"{EUTILS}/esearch.fcgi", params=params)
        ids = found.get("esearchresult", {}).get("idlist", [])
        if not ids:
            return []
        summ = http.get_json(
            f"{EUTILS}/esummary.fcgi",
            params=dict(_common_params(), db="gds", id=",".join(ids), retmode="json"),
        )
        result = summ.get("result", {})
        out = []
        for uid in result.get("uids", ids):
            rec = result.get(uid)
            if not rec:
                continue
            out.append(self._to_dataset(rec))
        return out

    def get(self, accession: str) -> Optional[Dataset]:
        params = dict(_common_params(), db="gds", term=f"{accession}[ACCN] AND gse[ETYP]", retmode="json")
        ids = http.get_json(f"{EUTILS}/esearch.fcgi", params=params).get("esearchresult", {}).get("idlist", [])
        if not ids:
            return None
        res = http.get_json(f"{EUTILS}/esummary.fcgi", params=dict(_common_params(), db="gds", id=ids[0],
                                                                     retmode="json")).get("result", {})
        rec = res.get(ids[0])
        return self._to_dataset(rec) if rec else None

    def _to_dataset(self, rec: dict) -> Dataset:
        acc = rec.get("accession", "")
        ds = Dataset(
            source=self.name,
            accession=acc,
            title=rec.get("title", ""),
            url=f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={acc}",
            description=rec.get("summary", ""),
            published=rec.get("pdat"),
        )
        taxon = rec.get("taxon", "")
        if taxon:
            ds.set("species", [t.strip() for t in taxon.split(";") if t.strip()], REPORTED, "GEO organism field")
        n_samples = rec.get("n_samples")
        if n_samples:
            ds.set("n_samples", int(n_samples), REPORTED, "GEO sample count")
        ds.publications = [f"PMID:{p}" for p in rec.get("pubmedids", []) if p]
        ds.extra["ftplink"] = rec.get("ftplink", "")
        if rec.get("gdstype"):
            ds.set("experiment_type", rec["gdstype"], REPORTED, "GEO series type")
        return ds

    def list_files(self, ds: Dataset) -> None:
        base = suppl_url(ds.extra.get("ftplink", ""), ds.accession)
        try:
            html = http.get_text(base)
        except http.HttpError as exc:
            ds.warnings.append(f"Could not list GEO supplementary files: {exc}")
            ds.files_listed = True
            return
        ds.files = parse_listing(html, base)
        ds.files_listed = True
        if any(f.name == "filelist.txt" for f in ds.files):
            try:
                inner = parse_filelist(http.get_text(base + "filelist.txt"))
                if inner:
                    ds.set("archive_contents", inner[:500], REPORTED, "GEO filelist.txt")
            except http.HttpError:
                pass
