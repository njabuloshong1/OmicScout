"""Data model shared by every part of the agent.

Every piece of dataset metadata carries an *evidence* label so users can tell
how much to trust it:

* ``reported``  - stated in the repository's structured metadata (e.g. GEO's
  organism field).
* ``inferred``  - guessed from free text such as a title or description.
* ``verified``  - measured from the downloaded files themselves.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

REPORTED = "reported"
INFERRED = "inferred"
VERIFIED = "verified"
_RANK = {INFERRED: 0, REPORTED: 1, VERIFIED: 2}


@dataclass
class Evidence:
    value: Any
    status: str = INFERRED
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"value": self.value, "status": self.status, "note": self.note}


@dataclass
class RemoteFile:
    name: str
    url: str
    size: Optional[int] = None  # bytes; None when the repository doesn't say
    checksum: Optional[str] = None  # "md5:..." when available

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Dataset:
    source: str  # repository name, e.g. "GEO"
    accession: str  # repository identifier, e.g. "GSE250346" or a Zenodo record id
    title: str
    url: str  # landing page a person can open
    description: str = ""
    doi: Optional[str] = None
    published: Optional[str] = None
    files: List[RemoteFile] = field(default_factory=list)
    files_listed: bool = False  # True once we asked the repository for the file list
    download: str = "direct"  # "direct", "manual" (license/login page) or "restricted"
    metadata: Dict[str, Evidence] = field(default_factory=dict)
    publications: List[str] = field(default_factory=list)  # PubMed ids / DOIs
    score: float = 0.0
    reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    extra: Dict[str, Any] = field(default_factory=dict)  # connector-specific details

    @property
    def uid(self) -> str:
        return f"{self.source}:{self.accession}"

    @property
    def total_size(self) -> Optional[int]:
        if not self.files or any(f.size is None for f in self.files):
            return None
        return sum(f.size for f in self.files)  # type: ignore[misc]

    def set(self, key: str, value: Any, status: str, note: str = "") -> None:
        """Store metadata, never letting weaker evidence overwrite stronger evidence."""
        if value in (None, "", []):
            return
        current = self.metadata.get(key)
        if current is not None and _RANK[current.status] > _RANK[status]:
            return
        self.metadata[key] = Evidence(value, status, note)

    def get(self, key: str, default: Any = None) -> Any:
        ev = self.metadata.get(key)
        return ev.value if ev else default

    def status(self, key: str) -> Optional[str]:
        ev = self.metadata.get(key)
        return ev.status if ev else None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "uid": self.uid,
            "source": self.source,
            "accession": self.accession,
            "title": self.title,
            "url": self.url,
            "description": self.description,
            "doi": self.doi,
            "published": self.published,
            "files": [f.to_dict() for f in self.files],
            "files_listed": self.files_listed,
            "total_size": self.total_size,
            "download": self.download,
            "metadata": {k: v.to_dict() for k, v in self.metadata.items()},
            "publications": self.publications,
            "score": round(self.score, 2),
            "reasons": self.reasons,
            "warnings": self.warnings,
            "extra": self.extra,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Dataset":
        ds = cls(
            source=d["source"],
            accession=d["accession"],
            title=d.get("title", ""),
            url=d.get("url", ""),
            description=d.get("description", ""),
            doi=d.get("doi"),
            published=d.get("published"),
            files=[RemoteFile(**f) for f in d.get("files", [])],
            files_listed=d.get("files_listed", False),
            download=d.get("download", "direct"),
            publications=d.get("publications", []),
            score=d.get("score", 0.0),
            reasons=d.get("reasons", []),
            warnings=d.get("warnings", []),
            extra=d.get("extra", {}),
        )
        for k, v in d.get("metadata", {}).items():
            ds.metadata[k] = Evidence(v.get("value"), v.get("status", INFERRED), v.get("note", ""))
        return ds


def human_size(n: Optional[int]) -> str:
    if n is None:
        return "unknown size"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"
