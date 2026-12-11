"""EMBL-EBI BioStudies (includes ArrayExpress) via its public API."""
from __future__ import annotations

import urllib.parse
from typing import Any, List

from .. import http
from ..models import Dataset, RemoteFile
from ..query import Query
from .base import Source, strip_html

API = "https://www.ebi.ac.uk/biostudies/api/v1"


def _walk_files(node: Any, out: list) -> None:
    if isinstance(node, dict):
        if "path" in node and ("size" in node or node.get("type") == "file"):
            out.append(node)
        for v in node.values():
            _walk_files(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk_files(v, out)


class BioStudies(Source):
    name = "BioStudies"
    homepage = "https://www.ebi.ac.uk/biostudies/"

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        data = http.get_json(f"{API}/search", params={"query": query.search_text(), "pageSize": limit})
        out = []
        for h in data.get("hits", []):
            acc = h.get("accession", "")
            if not acc or acc.startswith("S-EPMC"):
                continue  # S-EPMC records are journal-article supplements, not deposited datasets
            ds = Dataset(
                source=self.name,
                accession=acc,
                title=h.get("title", ""),
                url=f"https://www.ebi.ac.uk/biostudies/studies/{acc}",
                description=strip_html(h.get("content", "") or h.get("description", ""))[:4000],
                published=h.get("release_date"),
            )
            if h.get("isPublic") is False:
                ds.download = "restricted"
            out.append(ds)
        return out

    def get(self, accession: str):
        try:
            study = http.get_json(f"{API}/studies/{accession}")
        except http.HttpError:
            return None
        attrs = {}
        for node in (study, study.get("section") or {}):
            for a in node.get("attributes", []) or []:
                if a.get("name") and a.get("value") and a["name"] not in attrs:
                    attrs[a["name"]] = a["value"]
        return Dataset(source=self.name, accession=accession, title=attrs.get("Title", accession),
                       url=f"https://www.ebi.ac.uk/biostudies/studies/{accession}",
                       description=strip_html(attrs.get("Description", ""))[:4000],
                       published=attrs.get("ReleaseDate"))

    def list_files(self, ds: Dataset) -> None:
        ds.files_listed = True
        try:
            info = http.get_json(f"{API}/studies/{ds.accession}/info")
            study = http.get_json(f"{API}/studies/{ds.accession}")
        except http.HttpError as exc:
            ds.warnings.append(f"Could not list BioStudies files: {exc}")
            return
        base = (info.get("httpLink") or info.get("ftpHttpLink") or "").rstrip("/")
        if not base:
            ds.warnings.append("BioStudies did not return a download link.")
            return
        nodes: list = []
        _walk_files(study.get("section", study), nodes)
        seen = set()
        for n in nodes:
            path = n.get("path", "")
            if not path or path in seen:
                continue
            seen.add(path)
            url = f"{base}/Files/{urllib.parse.quote(path)}"
            size = n.get("size")
            ds.files.append(RemoteFile(name=path, url=url, size=int(size) if size is not None else None))
