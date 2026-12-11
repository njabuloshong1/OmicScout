"""Figshare via its public v2 API."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import List

from .. import http
from ..models import REPORTED, Dataset, RemoteFile
from ..query import Query
from .base import Source, strip_html

API = "https://api.figshare.com/v2"


class Figshare(Source):
    name = "Figshare"
    homepage = "https://figshare.com"

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        payload = {"search_for": query.search_text(), "item_type": 3, "page_size": limit}
        hits = http.post_json(f"{API}/articles/search", payload)
        datasets = [self._from_hit(h) for h in hits]
        # One detail call per hit gives the description, tags and file list.
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(self._fill_details, datasets))
        return datasets

    def _from_hit(self, h: dict) -> Dataset:
        return Dataset(
            source=self.name,
            accession=str(h.get("id")),
            title=h.get("title", ""),
            url=h.get("url_public_html") or f"https://figshare.com/articles/dataset/{h.get('id')}",
            doi=h.get("doi") or None,
            published=(h.get("published_date") or "")[:10] or None,
        )

    def _fill_details(self, ds: Dataset) -> None:
        try:
            d = http.get_json(f"{API}/articles/{ds.accession}")
        except http.HttpError as exc:
            ds.warnings.append(f"Figshare details unavailable: {exc}")
            return
        ds.description = strip_html(d.get("description", ""))
        if d.get("tags"):
            ds.set("keywords", d["tags"], REPORTED, "Figshare tags")
        ds.files = [
            RemoteFile(name=f.get("name", ""), url=f.get("download_url", ""), size=f.get("size"),
                       checksum=("md5:" + f["computed_md5"]) if f.get("computed_md5") else None)
            for f in d.get("files", []) if f.get("download_url")
        ]
        ds.files_listed = True
        if d.get("is_embargoed"):
            ds.download = "restricted"
            ds.warnings.append("Figshare record is embargoed.")
