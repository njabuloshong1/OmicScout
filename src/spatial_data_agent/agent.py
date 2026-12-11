"""The orchestrator: parse -> search every repository -> enrich -> rank -> catalog."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from . import llm
from .catalog import Catalog
from .infer import apply_text_inference, infer_from_filenames
from .models import Dataset
from .query import Query, parse_query
from .rank import rank
from .sources import get_sources

_GSE = re.compile(r"\bGSE\d{1,7}\b")


@dataclass
class SearchResult:
    query: Query
    datasets: List[Dataset]
    errors: Dict[str, str] = field(default_factory=dict)
    searched: List[str] = field(default_factory=list)
    hidden: int = 0  # weak matches left out (see Agent._relevant)

    def to_dict(self) -> dict:
        return {
            "query": self.query.to_dict(),
            "understood_as": self.query.describe(),
            "searched": self.searched,
            "errors": self.errors,
            "hidden": self.hidden,
            "datasets": [d.to_dict() for d in self.datasets],
        }


class Agent:
    def __init__(self, sources: Optional[List[str]] = None, catalog: Optional[Catalog] = None,
                 use_llm: bool = True, workers: int = 8):
        self.sources = get_sources(sources)
        self.catalog = catalog or Catalog()
        self.use_llm = use_llm
        self.workers = workers

    def parse(self, text: str, modality: Optional[str] = None) -> Query:
        return llm.refine(text, modality) if self.use_llm else parse_query(text, modality)

    def search(self, text: str, limit: int = 20, list_files: bool = True, top: int = 25,
               progress: Callable[[str], None] = lambda m: None, modality: Optional[str] = None,
               show_all: bool = False) -> SearchResult:
        q = self.parse(text, modality)
        result = SearchResult(query=q, datasets=[], searched=[s.name for s in self.sources])
        progress(f"Understood as: {q.describe()}")

        found: List[Dataset] = []
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = {pool.submit(src.search, q, limit): src for src in self.sources}
            for fut in as_completed(futures):
                src = futures[fut]
                try:
                    hits = fut.result()
                    progress(f"{src.name}: {len(hits)} record(s)")
                    found.extend(hits)
                except Exception as exc:  # one failing repository must not sink the search
                    result.errors[src.name] = str(exc)
                    progress(f"{src.name}: failed ({str(exc)[:120]})")

        found = self._dedupe(found)
        for ds in found:
            apply_text_inference(ds)
            self.catalog.merge_known(ds)  # reuse facts verified in earlier sessions
        found = self._merge_atlas(found)
        ranked = rank(found, q)

        if list_files:
            # File listings cost a request each, so only fetch them for the best candidates.
            by_name = {s.name: s for s in self.sources}
            todo = [d for d in ranked[:top] if not d.files_listed and d.source in by_name]
            if todo:
                progress(f"Listing files for {len(todo)} candidate(s)...")
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                list(pool.map(lambda d: self._safe_list(by_name[d.source], d), todo))
            for ds in ranked:
                infer_from_filenames(ds)
            ranked = rank(ranked, q)

        if not show_all:
            kept = [d for d in ranked if self._relevant(d, q)]
            result.hidden = len(ranked) - len(kept)
            ranked = kept
        self._cross_link(ranked)
        for ds in ranked:
            self.catalog.save(ds, query=text)
        result.datasets = ranked
        return result

    # Repositories whose search matches loose free text (any word anywhere), so they return noise.
    FREE_TEXT = {"BioStudies", "Zenodo", "Figshare", "Dryad"}

    @classmethod
    def _relevant(cls, ds: Dataset, q: Query) -> bool:
        """Hide weak matches from loose free-text repositories: they need a positive score and the
        requested platform or data type somewhere. GEO (whose query already requires the platform),
        curated catalogs and links are always kept."""
        if ds.download == "manual" or ds.source not in cls.FREE_TEXT:
            return True
        if ds.score <= 0:
            return False
        platforms = set(ds.get("platform") or []) | set(ds.get("platform_from_files") or [])
        if q.platforms:
            return bool(platforms & set(q.platforms)) or q.modality in (ds.get("modality") or [])
        return q.modality in (ds.get("modality") or []) or bool(platforms)

    def list_files(self, ds: Dataset) -> Dataset:
        try:
            src = get_sources([ds.source])[0]
        except ValueError:
            return ds
        if not ds.files_listed:
            self._safe_list(src, ds)
            infer_from_filenames(ds)
            self.catalog.save(ds)
        return ds

    def get_by_accession(self, kind: str, accession: str) -> Optional[Dataset]:
        """Fetch a dataset named in a paper (e.g. GEO GSE..., a Zenodo DOI) into the catalog."""
        name = {"GEO": "geo", "Zenodo": "zenodo"}.get(kind)
        if not name:
            return None
        src = get_sources([name])[0]
        try:
            ds = src.get(accession)
        except Exception:
            return None
        if ds:
            apply_text_inference(ds)
            self.catalog.merge_known(ds)
            self.catalog.save(ds, query=f"linked accession {accession}")
        return ds

    @staticmethod
    def _safe_list(src, ds: Dataset) -> None:
        try:
            src.list_files(ds)
        except Exception as exc:
            ds.files_listed = True
            ds.warnings.append(f"File listing failed: {exc}")

    @staticmethod
    def _dedupe(items: List[Dataset]) -> List[Dataset]:
        seen: Dict[str, Dataset] = {}
        out = []
        for ds in items:
            keys = [ds.uid] + ([f"doi:{ds.doi.lower()}"] if ds.doi else [])
            if any(k in seen for k in keys):
                continue
            for k in keys:
                seen[k] = ds
            out.append(ds)
        return out

    @staticmethod
    def _merge_atlas(items: List[Dataset]) -> List[Dataset]:
        """Fold ST Atlas curation into the GEO/Zenodo record it describes instead of listing it twice."""
        from .sources.statlas import linked_uids
        by_uid = {d.uid: d for d in items}
        out = []
        for ds in items:
            if ds.source != "ST Atlas":
                out.append(ds)
                continue
            targets = [by_uid[u] for u in linked_uids(ds) if u in by_uid]
            if not targets:
                out.append(ds)
                continue
            for t in targets:
                for key, ev in ds.metadata.items():
                    t.set(key, ev.value, ev.status, ev.note)
                t.extra["atlas_id"] = ds.accession
                t.publications += [p for p in ds.publications if p not in t.publications]
                t.warnings.append(f"Curated in the Spatial Transcriptomics Data Atlas as {ds.accession}.")
        return out

    @staticmethod
    def _cross_link(items: List[Dataset]) -> None:
        """Note when a Zenodo/Figshare record cites a GEO series that is also in the results."""
        geo = {d.accession: d for d in items if d.source == "GEO"}
        for ds in items:
            if ds.source == "GEO":
                continue
            for acc in set(_GSE.findall(f"{ds.title} {ds.description}")):
                if acc in geo:
                    ds.warnings.append(f"Mentions {acc}, also in these results: may be the same data.")
