"""Size-checked, resumable, checksum-verified downloads with safe extraction."""
from __future__ import annotations

import fnmatch
import hashlib
import re
import shutil
import tarfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from . import http
from .catalog import Catalog
from .models import Dataset, RemoteFile, human_size

ProgressFn = Callable[[str, int, Optional[int]], None]


def _noop(name: str, done: int, total: Optional[int]) -> None:
    pass


@dataclass
class Plan:
    dataset: Dataset
    folder: Path
    files: List[RemoteFile] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)  # already on disk
    total_bytes: int = 0
    unknown_sizes: int = 0
    free_bytes: int = 0
    problems: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def summary(self) -> str:
        lines = [f"{len(self.files)} file(s), {human_size(self.total_bytes)}"
                 + (f" + {self.unknown_sizes} of unknown size" if self.unknown_sizes else "")
                 + f" -> {self.folder}  (free: {human_size(self.free_bytes)})"]
        if self.skipped:
            lines.append(f"already downloaded: {len(self.skipped)} file(s)")
        lines += [f"PROBLEM: {p}" for p in self.problems]
        return "\n".join(lines)


def safe_name(name: str) -> str:
    """Keep subfolders but drop anything that could escape the dataset folder."""
    parts = [p for p in re.split(r"[\\/]+", name) if p not in ("", ".", "..")]
    clean = [re.sub(r'[<>:"|?*\x00-\x1f]', "_", p) for p in parts]
    return "/".join(clean) or "file"


def dataset_folder(root: Path, ds: Dataset) -> Path:
    return Path(root) / safe_name(f"{ds.source}_{ds.accession}".replace(" ", "_").replace("/", "_"))


def make_plan(ds: Dataset, root: Path, include: Optional[List[str]] = None,
              exclude: Optional[List[str]] = None, max_bytes: Optional[int] = None,
              catalog: Optional[Catalog] = None) -> Plan:
    folder = dataset_folder(root, ds)
    folder.mkdir(parents=True, exist_ok=True)
    plan = Plan(dataset=ds, folder=folder, free_bytes=shutil.disk_usage(folder).free)
    if ds.download == "manual":
        plan.problems.append(f"Files must be downloaded by hand from {ds.url}")
        return plan
    if ds.download == "restricted":
        plan.problems.append("Access is restricted; request access on the repository page first.")
        return plan
    if not ds.files:
        plan.problems.append("No downloadable files were listed for this record.")
        return plan
    done = catalog.downloaded(ds.uid) if catalog else {}
    for f in ds.files:
        name = f.name.lower()
        if include and not any(fnmatch.fnmatch(name, p.lower()) for p in include):
            continue
        if exclude and any(fnmatch.fnmatch(name, p.lower()) for p in exclude):
            continue
        target = folder / safe_name(f.name)
        if f.name in done or (target.exists() and f.size is not None and target.stat().st_size == f.size):
            plan.skipped.append(f.name)
            continue
        if f.size is None:
            f.size = http.head_size(f.url)
        if f.size is None:
            plan.unknown_sizes += 1
        else:
            plan.total_bytes += f.size
        plan.files.append(f)
    if not plan.files and not plan.skipped:
        plan.problems.append("No files matched the include/exclude filters.")
    if max_bytes is not None and plan.total_bytes > max_bytes:
        plan.problems.append(f"Total {human_size(plan.total_bytes)} exceeds the limit of {human_size(max_bytes)}. "
                             "Raise --max-gb or narrow with --include/--exclude.")
    if plan.total_bytes > plan.free_bytes * 0.95:
        plan.problems.append(f"Not enough disk space: need {human_size(plan.total_bytes)}, "
                             f"free {human_size(plan.free_bytes)}.")
    return plan


def _md5_ok(path: Path, checksum: Optional[str]) -> Optional[bool]:
    if not checksum or ":" not in checksum:
        return None
    algo, expected = checksum.split(":", 1)
    try:
        h = hashlib.new(algo.lower())
    except ValueError:
        return None
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().lower() == expected.lower()


def fetch(f: RemoteFile, dest: Path, progress: ProgressFn = _noop, timeout: float = 60) -> Optional[bool]:
    """Download one file to dest, resuming a previous .part file. Returns checksum result."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    offset = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": http.USER_AGENT}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    req = urllib.request.Request(f.url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and f.size and offset == f.size:  # already complete
            part.replace(dest)
            return _md5_ok(dest, f.checksum)
        raise http.HttpError(f.url, exc.code, "Download failed") from exc
    with resp:
        if offset and resp.status != 206:
            offset = 0  # server ignored Range; start over
        length = resp.headers.get("Content-Length")
        total = (int(length) + offset) if length else f.size
        done = offset
        with part.open("ab" if offset else "wb") as out:
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                progress(f.name, done, total)
    if total is not None and done != total:
        raise IOError(f"Incomplete download of {f.name}: {done} of {total} bytes. Run again to resume.")
    ok = _md5_ok(part, f.checksum)
    if ok is False:
        bad = part.with_name(part.name + ".bad")
        part.replace(bad)
        raise IOError(f"Checksum mismatch for {f.name}; kept as {bad.name}. Run again to re-download.")
    part.replace(dest)
    return ok


def execute(plan: Plan, catalog: Optional[Catalog] = None, extract: bool = False,
            progress: ProgressFn = _noop, log: Callable[[str], None] = print) -> List[Path]:
    paths = []
    for f in plan.files:
        dest = plan.folder / safe_name(f.name)
        try:
            ok = fetch(f, dest, progress)
        except Exception as exc:
            log(f"  failed: {f.name}: {exc}")
            continue
        status = {True: "checksum OK", False: "checksum FAILED", None: "no checksum published"}[ok]
        log(f"  saved {dest.name} ({human_size(dest.stat().st_size)}, {status})")
        if catalog:
            catalog.record_download(plan.dataset.uid, f.name, dest, dest.stat().st_size, ok)
        paths.append(dest)
        if extract and is_archive(dest):
            try:
                out = extract_archive(dest, max_bytes=plan.free_bytes)
                log(f"  extracted to {out}")
            except Exception as exc:
                log(f"  could not extract {dest.name}: {exc}")
    return paths


def is_archive(path: Path) -> bool:
    n = path.name.lower()
    return n.endswith((".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz"))


def extract_archive(path: Path, max_bytes: Optional[int] = None) -> Path:
    """Extract zip/tar safely (no path traversal, no links, size-capped)."""
    name = path.name
    for suffix in (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".zip", ".tar"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
            break
    dest = path.parent / name
    dest.mkdir(exist_ok=True)
    root = dest.resolve()

    def target(member: str) -> Path:
        p = (dest / member).resolve()
        if p != root and root not in p.parents:
            raise ValueError(f"Unsafe path in archive: {member}")
        return p

    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            total = sum(i.file_size for i in z.infolist())
            if max_bytes and total > max_bytes:
                raise ValueError(f"Archive expands to {human_size(total)}, more than {human_size(max_bytes)}")
            for info in z.infolist():
                p = target(info.filename)
                if info.is_dir():
                    p.mkdir(parents=True, exist_ok=True)
                    continue
                p.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, p.open("wb") as out:
                    shutil.copyfileobj(src, out)
    elif tarfile.is_tarfile(path):
        with tarfile.open(path) as t:
            members = t.getmembers()
            total = sum(m.size for m in members if m.isfile())
            if max_bytes and total > max_bytes:
                raise ValueError(f"Archive expands to {human_size(total)}, more than {human_size(max_bytes)}")
            for m in members:
                p = target(m.name)
                if m.isdir():
                    p.mkdir(parents=True, exist_ok=True)
                elif m.isfile():
                    p.parent.mkdir(parents=True, exist_ok=True)
                    src = t.extractfile(m)
                    if src is None:
                        continue
                    with src, p.open("wb") as out:
                        shutil.copyfileobj(src, out)
                # links and devices are skipped on purpose
    else:
        raise ValueError("Not a zip or tar archive")
    return dest
