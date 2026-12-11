"""10x Genomics public datasets (www.10xgenomics.com/datasets).

Covers Xenium, Visium, Visium HD and Chromium (single-cell) example datasets
with curated metadata. Files are served directly from cf.10xgenomics.com.

Note: this uses the JSON search endpoint that the 10x website itself calls. It
is not a documented public API. 10x may refuse automated requests to it (HTTP
429/403); the agent respects that and does not pretend to be a browser. It then
lists a link to the matching 10x search page instead, and files you download
there by hand can be checked with ``omicscout inspect``. Check 10x's terms of use
before redistributing data.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
import urllib.parse
from typing import List

from .. import http, vocab
from ..models import REPORTED, Dataset, RemoteFile
from ..query import Query
from .base import Source

SITE = "https://www.10xgenomics.com"
SEARCH = SITE + "/api/search"
FILE_URL = re.compile(r"https?://cf\.10xgenomics\.com/[^\s\"'<>\\)]+")
HEADERS = {"Accept": "application/json, text/html;q=0.9", "Accept-Language": "en"}


def _list(v) -> List[str]:
    if v is None:
        return []
    return [str(x) for x in v] if isinstance(v, list) else [str(v)]


def _plain(markdown: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", markdown or "")
    text = re.sub(r"[*_`#>]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def to_dataset(r: dict) -> Dataset:
    slug = r.get("slug") or ""
    path = r.get("path") or f"/datasets/{slug}"
    ds = Dataset(source="10x Genomics", accession=slug, title=r.get("title") or slug,
                 url=SITE + path, description=_plain(r.get("body", ""))[:4000])
    try:
        ds.published = datetime.fromtimestamp(int(r["publishedAt"]), tz=timezone.utc).strftime("%Y-%m-%d")
    except (KeyError, ValueError, TypeError):
        pass
    note = "10x Genomics dataset metadata"
    platform_text = " ".join(_list(r.get("platformName")) + [r.get("productName") or ""] + _list(r.get("chemistries")))
    platforms = vocab.find_platforms(platform_text + " " + ds.title)
    if not platforms and re.search(r"single cell|chromium|gem-x|flex", platform_text, re.I):
        platforms = ["10x Chromium"]
    if platforms:
        ds.set("platform", platforms, REPORTED, note)
    spatial = any(p in vocab.SPATIAL_PLATFORMS for p in platforms)
    ds.set("modality", ["spatial"] if spatial else ["single-cell"], REPORTED, note)
    species = [vocab.find_first(s, vocab.SPECIES) or s for s in _list(r.get("speciesName"))]
    ds.set("species", species, REPORTED, note)
    anat = _list(r.get("anatomicalEntities")) or _list(r.get("anatomicalEntitiesNames"))
    ds.set("tissue", vocab.find_all(" ".join(anat), vocab.TISSUES) or [a.lower() for a in anat], REPORTED, note)
    disease = " ".join(_list(r.get("diseaseStateNames")))
    mapped = vocab.find_all(disease, vocab.DISEASES)
    if re.search(r"healthy|normal", disease, re.I):
        mapped.append("healthy")
    ds.set("disease", sorted(set(mapped)) or _list(r.get("diseaseStateNames")), REPORTED, note)
    prep = vocab.find_first(" ".join(_list(r.get("preservationMethods"))), vocab.PRESERVATION)
    if prep:
        ds.set("preservation", prep, REPORTED, note)
    if r.get("pipeline") or r.get("softwareName"):
        ds.set("software", f"{r.get('softwareName') or ''} {r.get('pipeline') or ''}".strip(), REPORTED, note)
    return ds


def parse_file_links(html: str) -> List[RemoteFile]:
    seen, files = set(), []
    for url in FILE_URL.findall(html or ""):
        url = url.rstrip(".,;")
        if url in seen or url.endswith("/"):
            continue
        seen.add(url)
        files.append(RemoteFile(name=url.rsplit("/", 1)[-1], url=url))
    return files


REFUSED = (403, 429)


def portal_link(terms: List[str], reason: str) -> Dataset:
    """Fallback when 10x refuses automated search: point to the same search on their site."""
    text = " ".join(terms)
    url = SITE + "/datasets" + (f"?search={urllib.parse.quote_plus(text)}" if text else "")
    ds = Dataset(source="10x Genomics", accession="portal-search" + (f"-{text.replace(' ', '-').lower()}" if text else ""),
                 title=f"10x Genomics datasets matching \"{text}\" (open in your browser)" if text
                 else "10x Genomics public datasets (open in your browser)",
                 url=url, download="manual",
                 description="10x Genomics did not allow an automated search just now. Open the link to browse "
                             "and download; then run `omicscout inspect` (or Inspect a local folder) on the files.")
    ds.files_listed = True
    ds.warnings.append(reason)
    return ds


class TenX(Source):
    name = "10x Genomics"
    homepage = SITE + "/datasets"

    def _query(self, text: str) -> List[dict]:
        data = http.get_json(SEARCH, params={"document": "dataset", "search": text,
                                             "sort": "publishedAt DESC", "offset": 0},
                             headers=dict(HEADERS), retries=1)  # a refusal is a policy, not a hiccup
        return ((data or {}).get("data") or {}).get("results") or []

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        if query.modality == "cancer-genomics":
            return []
        terms = [vocab.PLATFORM_SEARCH_TERMS.get(p, [p])[0] for p in query.platforms] + query.tissues + query.keywords
        if query.modality == "single-cell" and not query.platforms:
            terms.insert(0, "single cell")
        try:
            results = self._query(" ".join(terms)) if terms else self._query("")
            if not results and len(terms) > 1:
                results = self._query(terms[0])  # 10x full-text search is strict; widen, then filter below
        except http.HttpError as exc:
            if exc.status in REFUSED:
                return [portal_link(terms, f"10x Genomics refused the automated search (HTTP {exc.status}); "
                                           "showing a link to the same search on their website.")]
            raise
        out = []
        for r in results:
            ds = to_dataset(r)
            if query.species and ds.get("species") and query.species not in ds.get("species"):
                continue
            if query.tissues and ds.get("tissue") and not set(query.tissues) & set(ds.get("tissue")):
                continue
            if query.modality == "single-cell" and "spatial" in (ds.get("modality") or []):
                continue
            out.append(ds)
        return out[:limit]

    def list_files(self, ds: Dataset) -> None:
        ds.files_listed = True
        if ds.download == "manual":
            return
        try:
            html = http.get_text(ds.url, headers={"Accept": "text/html", "Accept-Language": "en"}, retries=1)
        except http.HttpError as exc:
            ds.download = "manual"
            ds.warnings.append(f"10x did not allow reading the dataset page automatically (HTTP {exc.status}). "
                               "Open the page to download the files, then inspect them locally.")
            return
        ds.files = parse_file_links(html)
        if not ds.files:
            ds.warnings.append("No download links found on the 10x page; open it to download by hand.")
        elif any(f.name.endswith(("_outs.zip", "_xe_outs.zip")) for f in ds.files):
            ds.warnings.append('Xenium output bundles hold transcripts and images and can be many GB; the '
                               '"xe_outs" file is a smaller Xenium Explorer subset of the same run. To skip images and '
                               'the duplicate bundle, use --exclude "*xe_outs.zip" "*.ome.tif".')
