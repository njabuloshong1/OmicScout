"""Local SQLite catalog: every dataset seen, downloaded and inspected.

It lets the agent skip files already on disk and lets users browse what they
have collected. Default location: ``~/.omicscout/catalog.db``
(override with ``OMICSCOUT_HOME`` or ``--home``).
"""
from __future__ import annotations

from .config import env
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import Dataset

SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (
    uid TEXT PRIMARY KEY,
    source TEXT, accession TEXT, title TEXT, doi TEXT,
    data TEXT NOT NULL,
    first_seen TEXT, last_seen TEXT, last_query TEXT
);
CREATE TABLE IF NOT EXISTS downloads (
    uid TEXT, file TEXT, path TEXT, size INTEGER, checksum_ok INTEGER, at TEXT,
    PRIMARY KEY (uid, file)
);
CREATE TABLE IF NOT EXISTS papers (
    key TEXT PRIMARY KEY, title TEXT, year INTEGER, data TEXT NOT NULL, pdf_path TEXT, last_seen TEXT
);
CREATE TABLE IF NOT EXISTS library (
    key TEXT PRIMARY KEY, status TEXT, cite INTEGER DEFAULT 0, project TEXT, note TEXT, added TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS marks (
    id TEXT PRIMARY KEY, paper TEXT NOT NULL, label TEXT, sentences TEXT, section TEXT, quote TEXT,
    comment TEXT, created TEXT
);
CREATE INDEX IF NOT EXISTS marks_paper ON marks(paper);
CREATE TABLE IF NOT EXISTS cache (
    k TEXT PRIMARY KEY, v TEXT NOT NULL, at TEXT
);
CREATE TABLE IF NOT EXISTS inspections (
    uid TEXT, path TEXT, report TEXT, at TEXT,
    PRIMARY KEY (uid, path)
);
"""


def default_home() -> Path:
    configured = env("HOME")
    if configured:
        return Path(configured)
    home = Path.home() / ".omicscout"
    old = Path.home() / ".spatial-data-agent"  # the folder used before the rename
    if not home.exists() and old.is_dir():
        try:
            old.rename(home)  # keep the existing catalog, downloads and papers
        except OSError:
            return old
    return home


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Catalog:
    def __init__(self, home: Optional[Path] = None):
        self.home = Path(home) if home else default_home()
        self.home.mkdir(parents=True, exist_ok=True)
        self.path = self.home / "catalog.db"
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    @property
    def data_dir(self) -> Path:
        from .storage import chosen
        d = Path(env("DATA_DIR") or chosen(self.home, "data_dir") or self.home / "data")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save(self, ds: Dataset, query: str = "") -> None:
        now = _now()
        with self._lock:
            row = self._conn.execute("SELECT data FROM datasets WHERE uid=?", (ds.uid,)).fetchone()
            if row:
                # Keep verified facts from earlier inspections when a search re-finds the record.
                old = Dataset.from_dict(json.loads(row[0]))
                for key, ev in old.metadata.items():
                    ds.set(key, ev.value, ev.status, ev.note)
            self._conn.execute(
                """INSERT INTO datasets (uid, source, accession, title, doi, data, first_seen, last_seen, last_query)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(uid) DO UPDATE SET title=excluded.title, doi=excluded.doi, data=excluded.data,
                   last_seen=excluded.last_seen, last_query=excluded.last_query""",
                (ds.uid, ds.source, ds.accession, ds.title, ds.doi, json.dumps(ds.to_dict()), now, now, query),
            )
            self._conn.commit()

    def merge_known(self, ds: Dataset) -> None:
        """Bring in stronger metadata recorded earlier (e.g. verified by inspecting files)."""
        row = self._conn.execute("SELECT data FROM datasets WHERE uid=?", (ds.uid,)).fetchone()
        if row:
            old = Dataset.from_dict(json.loads(row[0]))
            for key, ev in old.metadata.items():
                ds.set(key, ev.value, ev.status, ev.note)

    def get(self, uid: str) -> Optional[Dataset]:
        row = self._conn.execute("SELECT data FROM datasets WHERE uid=?", (uid,)).fetchone()
        if row:
            return Dataset.from_dict(json.loads(row[0]))
        # Allow bare accessions such as "GSE250346".
        rows = self._conn.execute("SELECT data FROM datasets WHERE accession=?", (uid,)).fetchall()
        if len(rows) == 1:
            return Dataset.from_dict(json.loads(rows[0][0]))
        return None

    def list(self, text: str = "", limit: int = 200) -> List[Dict[str, Any]]:
        like = f"%{text}%"
        rows = self._conn.execute(
            """SELECT d.uid, d.source, d.title, d.last_seen,
                      (SELECT COUNT(*) FROM downloads w WHERE w.uid=d.uid),
                      (SELECT COUNT(*) FROM inspections i WHERE i.uid=d.uid)
               FROM datasets d WHERE d.title LIKE ? OR d.uid LIKE ?
               ORDER BY d.last_seen DESC LIMIT ?""",
            (like, like, limit),
        ).fetchall()
        return [dict(uid=r[0], source=r[1], title=r[2], last_seen=r[3], files_downloaded=r[4], inspected=bool(r[5]))
                for r in rows]

    def record_download(self, uid: str, file: str, path: Path, size: int, checksum_ok: Optional[bool]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO downloads VALUES (?,?,?,?,?,?)",
                (uid, file, str(path), size, None if checksum_ok is None else int(checksum_ok), _now()),
            )
            self._conn.commit()

    def downloaded(self, uid: str) -> Dict[str, str]:
        rows = self._conn.execute("SELECT file, path FROM downloads WHERE uid=?", (uid,)).fetchall()
        return {r[0]: r[1] for r in rows if Path(r[1]).exists()}

    def record_inspection(self, uid: str, path: Path, report: Dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO inspections VALUES (?,?,?,?)",
                (uid, str(path), json.dumps(report, default=str), _now()),
            )
            self._conn.commit()

    def inspections(self, uid: str) -> List[Dict[str, Any]]:
        rows = self._conn.execute("SELECT report FROM inspections WHERE uid=?", (uid,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    # ---- papers
    def cache_get(self, key: str, max_days: Optional[float] = None) -> Any:
        """A stored result (related-paper graphs, AI summaries), or None if missing or too old."""
        with self._lock:
            row = self._conn.execute("SELECT v, at FROM cache WHERE k=?", (key,)).fetchone()
        if not row:
            return None
        if max_days is not None:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(row[1])
            if age.total_seconds() > max_days * 86400:
                return None
        return json.loads(row[0])

    def cache_put(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO cache (k, v, at) VALUES (?, ?, ?)",
                               (key, json.dumps(value, default=str), _now()))
            self._conn.commit()

    def save_paper(self, paper) -> None:
        with self._lock:
            row = self._conn.execute("SELECT pdf_path FROM papers WHERE key=?", (paper.key,)).fetchone()
            if row and row[0] and not paper.pdf_path and Path(row[0]).exists():
                paper.pdf_path = row[0]
            self._conn.execute(
                "INSERT OR REPLACE INTO papers VALUES (?,?,?,?,?,?)",
                (paper.key, paper.title, paper.year, json.dumps(paper.to_dict()), paper.pdf_path, _now()),
            )
            self._conn.commit()

    def get_paper(self, key: str):
        from .papers import Paper
        k = key.strip()
        candidates = [k, k.lower(), f"doi:{k.lower()}", f"pmid:{k}"]
        for c in candidates:
            row = self._conn.execute("SELECT data FROM papers WHERE key=?", (c,)).fetchone()
            if row:
                return Paper.from_dict(json.loads(row[0]))
        return None

    def list_papers(self, text: str = "", limit: int = 200) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT key, title, year, pdf_path, last_seen FROM papers WHERE title LIKE ? OR key LIKE ? "
            "ORDER BY last_seen DESC LIMIT ?", (f"%{text}%", f"%{text}%", limit)).fetchall()
        return [dict(key=r[0], title=r[1], year=r[2], pdf=r[3] if r[3] and Path(r[3]).exists() else None,
                     last_seen=r[4]) for r in rows]

    # ------------------------------------------------------------ reading list

    LIB_STATUSES = ("", "to_read", "read")

    def mark(self, key: str, status: Optional[str] = None, cite: Optional[bool] = None,
             project: Optional[str] = None, note: Optional[str] = None) -> Dict[str, Any]:
        """Set a paper's reading status (to_read / read / ''), whether to cite it, its project and note.
        Only the arguments given change. A paper with nothing set leaves the list."""
        if status is not None and status not in self.LIB_STATUSES:
            raise ValueError("status must be one of: to_read, read (or empty)")
        with self._lock:
            row = self._conn.execute("SELECT status, cite, project, note, added FROM library WHERE key=?",
                                     (key,)).fetchone()
            cur = dict(zip(("status", "cite", "project", "note", "added"), row)) if row else \
                {"status": "", "cite": 0, "project": "", "note": "", "added": _now()}
            if status is not None:
                cur["status"] = status
            if cite is not None:
                cur["cite"] = int(bool(cite))
            if project is not None:
                cur["project"] = project.strip()
            if note is not None:
                cur["note"] = note
            if not cur["status"] and not cur["cite"] and not cur["note"]:
                self._conn.execute("DELETE FROM library WHERE key=?", (key,))
                self._conn.commit()
                return {"key": key, "status": "", "cite": False, "project": "", "note": "", "in_library": False}
            self._conn.execute("INSERT OR REPLACE INTO library VALUES (?,?,?,?,?,?,?)",
                               (key, cur["status"], cur["cite"], cur["project"], cur["note"], cur["added"], _now()))
            self._conn.commit()
        return {"key": key, "status": cur["status"], "cite": bool(cur["cite"]), "project": cur["project"],
                "note": cur["note"], "in_library": True}

    def library_state(self, keys: List[str]) -> Dict[str, Dict[str, Any]]:
        if not keys:
            return {}
        marks = ",".join("?" * len(keys))
        rows = self._conn.execute(f"SELECT key, status, cite, project, note FROM library WHERE key IN ({marks})",
                                  keys).fetchall()
        return {r[0]: {"status": r[1], "cite": bool(r[2]), "project": r[3] or "", "note": r[4] or ""} for r in rows}

    def library(self, status: str = "", cite: Optional[bool] = None, project: str = "",
                text: str = "") -> List[Dict[str, Any]]:
        """Papers in the reading list, newest first, with their paper details."""
        sql = ("SELECT l.key, l.status, l.cite, l.project, l.note, l.added, l.updated, p.data FROM library l "
               "LEFT JOIN papers p ON p.key = l.key WHERE 1=1")
        args: List[Any] = []
        if status:
            sql += " AND l.status=?"
            args.append(status)
        if cite is not None:
            sql += " AND l.cite=?"
            args.append(int(cite))
        if project:
            sql += " AND l.project=?"
            args.append(project)
        if text:
            sql += " AND (p.title LIKE ? OR l.note LIKE ? OR p.data LIKE ?)"
            args += [f"%{text}%"] * 3
        rows = self._conn.execute(sql + " ORDER BY l.added DESC", args).fetchall()
        out = []
        for r in rows:
            paper = json.loads(r[7]) if r[7] else {"key": r[0], "title": r[0], "authors": []}
            out.append({**paper, "lib": {"status": r[1], "cite": bool(r[2]), "project": r[3] or "", "note": r[4] or "",
                                         "added": r[5], "updated": r[6]}})
        return out

    # ------------------------------------------------------------ reader marks

    MARK_LABELS = ("important", "method", "result", "cite", "question")

    def add_mark(self, paper: str, label: str, sentences: List[str], section: str, quote: str,
                 comment: str = "") -> Dict[str, Any]:
        import uuid
        if label not in self.MARK_LABELS:
            raise ValueError(f"label must be one of: {', '.join(self.MARK_LABELS)}")
        mark = {"id": uuid.uuid4().hex[:12], "paper": paper, "label": label, "sentences": list(sentences),
                "section": section, "quote": quote.strip(), "comment": comment.strip(), "created": _now()}
        with self._lock:
            self._conn.execute("INSERT INTO marks VALUES (?,?,?,?,?,?,?,?)",
                               (mark["id"], paper, label, json.dumps(mark["sentences"]), section, mark["quote"],
                                mark["comment"], mark["created"]))
            self._conn.commit()
        return mark

    def update_mark(self, mid: str, label: Optional[str] = None, comment: Optional[str] = None) -> None:
        if label is not None and label not in self.MARK_LABELS:
            raise ValueError("unknown label")
        with self._lock:
            if label is not None:
                self._conn.execute("UPDATE marks SET label=? WHERE id=?", (label, mid))
            if comment is not None:
                self._conn.execute("UPDATE marks SET comment=? WHERE id=?", (comment.strip(), mid))
            self._conn.commit()

    def delete_mark(self, mid: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM marks WHERE id=?", (mid,))
            self._conn.commit()

    def marks(self, paper: str) -> List[Dict[str, Any]]:
        rows = self._conn.execute("SELECT id, paper, label, sentences, section, quote, comment, created FROM marks "
                                  "WHERE paper=? ORDER BY created", (paper,)).fetchall()
        return [{"id": r[0], "paper": r[1], "label": r[2], "sentences": json.loads(r[3] or "[]"), "section": r[4],
                 "quote": r[5], "comment": r[6] or "", "created": r[7]} for r in rows]

    def papers_with_marks(self) -> Dict[str, int]:
        return {r[0]: r[1] for r in self._conn.execute("SELECT paper, COUNT(*) FROM marks GROUP BY paper")}

    def projects(self) -> List[str]:
        return [r[0] for r in self._conn.execute(
            "SELECT DISTINCT project FROM library WHERE project != '' ORDER BY project").fetchall()]

    @property
    def papers_dir(self) -> Path:
        from .storage import chosen
        d = Path(env("PAPERS_DIR") or chosen(self.home, "papers_dir") or self.home / "papers")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def close(self) -> None:
        self._conn.close()
