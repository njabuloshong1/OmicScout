"""Vendor data portals (10x Genomics, Vizgen, Bruker/NanoString).

These portals have no public search API and put downloads behind sign-up
forms or license pages, so the agent does not scrape them. Instead it points
the user to the right portal when they ask for that platform. Files you
download from a portal by hand can still be inspected and cataloged with
``sda inspect``.
"""
from __future__ import annotations

from typing import List

from ..models import REPORTED, Dataset
from ..query import Query
from .base import Source

PORTALS = [
    {
        "platforms": {"Xenium", "Visium", "Visium HD"},
        "accession": "10x-datasets",
        "title": "10x Genomics public datasets portal (Xenium, Visium, Visium HD)",
        "url": "https://www.10xgenomics.com/datasets",
    },
    {
        "platforms": {"MERSCOPE"},
        "accession": "vizgen-data-release",
        "title": "Vizgen Data Release Program (MERSCOPE / MERFISH)",
        "url": "https://vizgen.com/data-release-program/",
    },
    {
        "platforms": {"CosMx"},
        "accession": "bruker-cosmx-datasets",
        "title": "Bruker Spatial Biology CosMx SMI datasets",
        "url": "https://brukerspatialbiology.com/products/cosmx-spatial-molecular-imager/ffpe-dataset/",
    },
]


class VendorPortals(Source):
    name = "Vendor portal"

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        out = []
        for portal in PORTALS:
            if not set(query.platforms) & portal["platforms"]:
                continue
            ds = Dataset(
                source=self.name,
                accession=portal["accession"],
                title=portal["title"],
                url=portal["url"],
                description="Vendor-hosted example datasets. Browse and download by hand "
                            "(sign-up form or license page); then run `sda inspect` on the folder.",
                download="manual",
            )
            ds.set("platform", sorted(portal["platforms"]), REPORTED, "vendor portal")
            ds.files_listed = True
            out.append(ds)
        return out
