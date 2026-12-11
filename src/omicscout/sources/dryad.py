"""Dryad via its public v2 API."""
from __future__ import annotations

import urllib.parse
from typing import List

from .. import http
from ..models import REPORTED, Dataset, RemoteFile
from ..query import Query
from .base import Source, strip_html

ROOT = "https://datadryad.org"


class Dryad(Source):
    name = "Dryad"
    homepage = ROOT

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        data = http.get_json(f"{ROOT}/api/v2/search", params={"q": query.search_text(), "per_page": limit})
        out = []
        for d in data.get("_embedded", {}).get("stash:datasets", []):
            doi = (d.get("identifier") or "").replace("doi:", "")
            ds = Dataset(
                source=self.name,
                accession=doi or str(d.get("id")),
                title=d.get("title", ""),
                url=d.get("sharingLink") or (f"https://doi.org/{doi}" if doi else ROOT),
                description=strip_html(d.get("abstract", "")),
                doi=doi or None,
                published=d.get("publicationDate"),
            )
            if d.get("keywords"):
                ds.set("keywords", d["keywords"], REPORTED, "Dryad keywords")
            version = d.get("_links", {}).get("stash:version", {}).get("href")
            ds.extra["version"] = version
            out.append(ds)
        return out

    def list_files(self, ds: Dataset) -> None:
        ds.files_listed = True
        version = ds.extra.get("version")
        if not version:
            return
        try:
            data = http.get_json(urllib.parse.urljoin(ROOT, version.rstrip("/") + "/files"))
        except http.HttpError as exc:
            ds.warnings.append(f"Could not list Dryad files: {exc}")
            return
        for f in data.get("_embedded", {}).get("stash:files", []):
            href = f.get("_links", {}).get("stash:download", {}).get("href")
            if href:
                ds.files.append(RemoteFile(name=f.get("path", ""), url=urllib.parse.urljoin(ROOT, href),
                                           size=f.get("size")))
