"""Zenodo via its public REST API (no key needed for public records)."""
from __future__ import annotations

from typing import List

from .. import http
from ..models import REPORTED, Dataset, RemoteFile
from ..query import Query
from .base import Source, strip_html

API = "https://zenodo.org/api/records"


class Zenodo(Source):
    name = "Zenodo"
    homepage = "https://zenodo.org"

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        params = {"q": query.search_text(), "size": limit, "sort": "bestmatch", "type": "dataset"}
        data = http.get_json(API, params=params)
        return [self._to_dataset(h) for h in data.get("hits", {}).get("hits", [])]

    def get(self, accession: str):
        rid = accession.rsplit(".", 1)[-1] if "zenodo." in accession.lower() else accession
        try:
            return self._to_dataset(http.get_json(f"{API}/{rid}"))
        except http.HttpError:
            return None

    def _to_dataset(self, hit: dict) -> Dataset:
        md = hit.get("metadata", {})
        rid = str(hit.get("id"))
        links = hit.get("links", {})
        ds = Dataset(
            source=self.name,
            accession=rid,
            title=md.get("title") or hit.get("title", ""),
            url=links.get("self_html") or links.get("html") or f"https://zenodo.org/records/{rid}",
            description=strip_html(md.get("description", "")),
            doi=hit.get("doi") or md.get("doi"),
            published=md.get("publication_date"),
        )
        for f in hit.get("files", []) or []:
            flinks = f.get("links", {})
            url = flinks.get("content") or flinks.get("self") or flinks.get("download")
            if not url:
                continue
            ds.files.append(RemoteFile(name=f.get("key", ""), url=url, size=f.get("size"),
                                       checksum=f.get("checksum")))
        ds.files_listed = True
        access = md.get("access_right", "open")
        if access in ("restricted", "closed", "embargoed"):
            ds.download = "restricted"
            ds.warnings.append(f"Zenodo access is '{access}'; files may need approval.")
        if md.get("keywords"):
            ds.set("keywords", md["keywords"], REPORTED, "Zenodo keywords")
        for rel in md.get("related_identifiers", []) or []:
            ident = rel.get("identifier", "")
            if rel.get("relation") in ("isSupplementTo", "isDescribedBy", "isCitedBy") and ident:
                ds.publications.append(ident)
        return ds
