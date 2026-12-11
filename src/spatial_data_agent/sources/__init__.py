"""Repository connectors. Add a new one by subclassing ``Source`` and listing it here."""
from .base import Source
from .biostudies import BioStudies
from .cbioportal import CBioPortal
from .cellxgene import CELLxGENE
from .dryad import Dryad
from .figshare import Figshare
from .gdc import GDC
from .geo import GEO
from .statlas import STAtlas
from .tenx import TenX
from .vendors import VendorPortals
from .zenodo import Zenodo

ALL_SOURCES = {cls.name.lower(): cls for cls in (GEO, Zenodo, Figshare, BioStudies, Dryad, CELLxGENE, STAtlas, TenX, GDC, CBioPortal, VendorPortals)}
DEFAULT_SOURCES = ["geo", "zenodo", "figshare", "biostudies", "dryad", "cellxgene", "st atlas", "10x genomics", "gdc", "cbioportal", "vendor portal"]


def get_sources(names=None):
    names = names or DEFAULT_SOURCES
    out = []
    for n in names:
        key = n.lower().strip()
        if key in ("vendor", "vendors"):
            key = "vendor portal"
        if key in ("tcga", "gdc-tcga"):
            key = "gdc"
        if key in ("10x", "tenx", "10xgenomics", "10x-genomics"):
            key = "10x genomics"
        if key in ("atlas", "statlas", "st-atlas", "kilianmaire"):
            key = "st atlas"
        if key not in ALL_SOURCES:
            raise ValueError(f"Unknown source '{n}'. Choose from: {', '.join(ALL_SOURCES)}")
        out.append(ALL_SOURCES[key]())
    return out


__all__ = ["Source", "ALL_SOURCES", "DEFAULT_SOURCES", "get_sources"]
