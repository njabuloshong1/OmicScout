"""Vendor data portals without a searchable API (Vizgen, Bruker/NanoString).

10x Genomics is searched directly instead (see ``tenx.py``).

These portals have no public search API and put downloads behind sign-up
forms or license pages, so the agent does not scrape them. Instead it points
the user to the right portal when they ask for that platform. Files you
download from a portal by hand can still be inspected and cataloged with
``omicscout inspect``.
"""
from __future__ import annotations

from typing import List

from ..models import REPORTED, Dataset
from ..query import Query
from .base import Source

PORTALS = [
    {
        "platforms": {"GeoMx"},
        "accession": "bruker-geomx-spatial-organ-atlas",
        "title": "Bruker GeoMx Spatial Organ Atlas (human and mouse Whole Transcriptome Atlas data)",
        "url": "https://brukerspatialbiology.com/products/geomx-digital-spatial-profiler/spatial-organ-atlas/",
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
        if query.modality == "cancer-genomics" and "cell_line" in query.data_types:
            ds = Dataset(source=self.name, accession="depmap-portal",
                         title="DepMap data portal (CCLE cancer cell lines: expression, mutations, dependencies)",
                         url="https://depmap.org/portal/data_page/", download="manual",
                         description="DepMap asks every visitor to pass a browser check, so it is not searched "
                                     "automatically. Download releases there; CCLE studies are also on cBioPortal.")
            ds.files_listed = True
            out.append(ds)
        for portal in PORTALS:
            if not set(query.platforms) & portal["platforms"]:
                continue
            ds = Dataset(
                source=self.name,
                accession=portal["accession"],
                title=portal["title"],
                url=portal["url"],
                description="Vendor-hosted example datasets. Browse and download by hand "
                            "(sign-up form or license page); then run `omicscout inspect` on the folder.",
                download="manual",
            )
            ds.set("platform", sorted(portal["platforms"]), REPORTED, "vendor portal")
            ds.files_listed = True
            out.append(ds)
        return out
