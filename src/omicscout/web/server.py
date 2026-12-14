"""Browser interface served by the standard library (``omicscout serve``).

Binds to 127.0.0.1 by default so only your own computer can reach it.
"""
from __future__ import annotations

import json
import re
import mimetypes
import threading
import traceback
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

from ..agent import Agent
from ..catalog import Catalog
from ..models import human_size

HERE = Path(__file__).parent
JOBS: Dict[str, Dict[str, Any]] = {}
ALLOWED_FILES: set = set()  # figures produced by jobs, servable even outside the data folder


class Cancelled(Exception):
    pass


def _clean(o: Any) -> Any:
    """JSON can't carry NaN or infinity: send them as null."""
    if isinstance(o, float) and (o != o or o in (float("inf"), float("-inf"))):
        return None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


def _job(fn, *args, **kwargs) -> str:
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "status": "running", "log": [], "progress": None, "result": None, "cancel": False}
    JOBS[jid] = job

    def check() -> None:
        if job["cancel"]:
            raise Cancelled()

    def log(msg: str) -> None:
        job["log"].append(str(msg))
        check()

    def progress(name: str, done: int, total: Optional[int], unit: str = "bytes") -> None:
        if unit == "step":
            job["progress"] = {"file": name, "done": done, "total": total, "text": name, "unit": "step"}
        else:
            job["progress"] = {"file": name, "done": done, "total": total,
                               "text": f"{name}: {human_size(done)}" + (f" of {human_size(total)}" if total else "")}
        check()

    def run():
        try:
            job["result"] = fn(*args, log=log, progress=progress, **kwargs)
            for f in (job["result"] or {}).get("figures", []) + (job["result"] or {}).get("files", []):
                ALLOWED_FILES.add(str(Path(f).resolve()))
            job["status"] = "done"
        except Cancelled:
            job["status"] = "cancelled"
            job["log"].append("Stopped. Files written so far were kept.")
        except Exception as exc:
            job["status"] = "failed"
            log(f"Error: {exc}")
            log(traceback.format_exc(limit=3))

    threading.Thread(target=run, daemon=True).start()
    return jid


class App:
    def __init__(self, home: Optional[Path] = None):
        from ..viewer import ViewCache
        from .. import llm
        self.catalog = Catalog(home)
        self.views = ViewCache()
        llm.set_home(self.catalog.home)

    def search(self, params: Dict[str, str]) -> Dict[str, Any]:
        sources = [s for s in params.get("sources", "").split(",") if s] or None
        agent = Agent(sources=sources, catalog=self.catalog, use_llm=params.get("llm", "1") == "1")
        mode = params.get("mode") if params.get("mode") in ("spatial", "single-cell", "cancer-genomics") else None
        res = agent.search(params.get("q", ""), limit=int(params.get("limit", 20)), modality=mode,
                           show_all=params.get("all") == "1")
        return res.to_dict()

    # ---- papers
    def papers(self, params: Dict[str, str]) -> Dict[str, Any]:
        from .. import papers as P
        res = P.search(params.get("q", ""), limit=int(params.get("limit", 20)), oa_only=params.get("oa") == "1",
                       sort=params.get("sort", "relevance"), author=params.get("author") or None)
        for p in res.papers:
            self.catalog.save_paper(p)
        state = self.catalog.library_state([p.key for p in res.papers])
        return {"query": res.query, "errors": res.errors,
                "papers": [{**p.to_dict(), "lib": state.get(p.key)} for p in res.papers]}

    def paper_datasets(self, key: str) -> Dict[str, Any]:
        from .. import papers as P
        p = self.catalog.get_paper(key) or P.lookup_any(key)
        if not p:
            raise KeyError(key)
        acc = P.datasets_for_paper(p)
        self.catalog.save_paper(p)
        agent = Agent(catalog=self.catalog, use_llm=False)
        out = []
        for kind, ids in acc.items():
            for a in ids:
                ds = agent.get_by_accession(kind, a)
                out.append({"kind": kind, "accession": a, "uid": ds.uid if ds else None,
                            "title": ds.title if ds else None})
        return {"key": p.key, "datasets": out}

    def paper_download(self, body: Dict[str, Any]) -> Dict[str, Any]:
        from .. import papers as P
        p = self.catalog.get_paper(body["key"]) or P.lookup_any(body["key"])
        if not p:
            raise KeyError(body["key"])
        log: list = []
        path = P.download_pdf(p, self.catalog.papers_dir, log=log.append)
        self.catalog.save_paper(p)
        return {"pdf": str(path) if path else None, "log": log}

    def _lib_papers(self, params: Dict[str, str]):
        """Papers chosen by explicit keys, or by reading-list filters (default: everything marked to cite)."""
        from ..papers import Paper
        keys = [k for k in params.get("keys", "").split("|") if k]
        if keys:
            papers = [self._paper(k) for k in keys]
        else:
            cite = {"1": True, "0": False}.get(params.get("cite", "1"))
            rows = self.catalog.library(status=params.get("status", ""), cite=cite, project=params.get("project", ""))
            papers = [Paper.from_dict(r) for r in reversed(rows)]  # oldest first = order you marked them
        return papers

    def citations(self, params: Dict[str, str]) -> Dict[str, Any]:
        from .. import cite
        style = params.get("style", "apa")
        papers = self._lib_papers(params)
        for p in papers:
            if not p.enriched:
                cite.enrich(p)
                self.catalog.save_paper(p)
        refs = cite.reference_list(papers, style)
        order = {r["key"]: i for i, r in enumerate(refs, 1)}
        for r, p in zip(refs, sorted(papers, key=lambda p: order[p.key])):
            r["in_text"] = cite.in_text(p, style, order[p.key])
        return {"style": style, "style_name": cite.STYLES[style], "references": refs}

    def export_refs(self, params: Dict[str, str]):
        from .. import cite
        papers = self._lib_papers(params)
        for p in papers:
            if not p.enriched:
                cite.enrich(p)
                self.catalog.save_paper(p)
        fmt = params.get("format", "bib")
        if fmt == "bib":
            return cite.bibtex(papers), "references.bib", "application/x-bibtex"
        if fmt == "ris":
            return cite.ris(papers), "references.ris", "application/x-research-info-systems"
        refs = cite.reference_list(papers, params.get("style", "apa"))
        return "\n\n".join(r["text"] for r in refs) + "\n", "references.txt", "text/plain"

    def add_to_library(self, body: Dict[str, Any]) -> Dict[str, Any]:
        from .. import papers as P
        ident = (body.get("key") or "").strip()
        p = self.catalog.get_paper(ident) or P.lookup_any(ident)
        if not p:
            raise KeyError(f"No paper found for '{ident}'. Try its DOI or PMID.")
        self.catalog.save_paper(p)
        state = self.catalog.mark(p.key, status=body.get("status"), cite=body.get("cite"),
                                  project=body.get("project"), note=body.get("note"))
        return {**state, "paper": p.to_dict()}

    def start_reference(self, body: Dict[str, Any]) -> str:
        from .. import reference as R
        cat = self.catalog

        def task(log, progress):
            if body.get("uid"):
                ds = cat.get(body["uid"])
                if not ds:
                    raise KeyError(body["uid"])
                ctx = R.context_from_dataset(ds)
            elif body.get("path"):
                log(f"Reading {body['path']} …")
                ctx = R.context_from_folder(Path(body["path"]))
            else:
                ctx = {"platform": None, "species": None, "tissue": None, "disease": None, "n_genes": None,
                       "sources": {}, "samples": None}
            for k in ("species", "tissue", "disease"):
                if body.get(k):
                    ctx[k] = body[k]
                    ctx["sources"][k] = "you"
            hits = R.find(ctx, limit=int(body.get("limit", 10)), log=log)
            for h in hits:
                cat.save(h["dataset"])
            return {"context": ctx, "candidates": [{**{k: v for k, v in h.items() if k != "dataset"},
                                                    "dataset": h["dataset"].to_dict()} for h in hits]}
        return _job(task)

    def reader_doc(self, params: Dict[str, str]) -> Dict[str, Any]:
        """The readable document for a paper key/DOI, or for a PDF path; with the paper and its marks."""
        from .. import papers as P
        from .. import reader as R
        if params.get("path"):
            path = Path(params["path"].strip().strip('"'))
            if not path.is_file() or path.suffix.lower() != ".pdf":
                raise KeyError(f"Not a PDF file: {path}")
            ck = "doc:" + R.pdf_key(path) + f":{int(path.stat().st_mtime)}"
            doc = None if params.get("refresh") == "1" else self.catalog.cache_get(ck)
            if doc is None:
                doc = R.from_pdf(path)
                self.catalog.cache_put(ck, doc)
            paper = None
            if doc.get("doi_guess"):
                try:
                    paper = P.lookup_any(doc["doi_guess"])
                except Exception:
                    paper = None
            if paper is None:
                paper = P.Paper(title=doc["title"] or path.stem)
            existing = self.catalog.get_paper(paper.key)
            if existing:
                paper = existing
            paper.pdf_path = str(path)
            self.catalog.save_paper(paper)
        else:
            paper = self._paper(params.get("key", ""))
            ck = "doc:" + paper.key
            doc = None if params.get("refresh") == "1" else self.catalog.cache_get(ck)
            if doc is None:
                doc = R.document(paper)
                if not doc.get("abstract_only"):
                    self.catalog.cache_put(ck, doc)
            self.catalog.save_paper(paper)
        lib = self.catalog.library_state([paper.key]).get(paper.key)
        return {"key": paper.key, "paper": paper.to_dict(), "doc": doc, "marks": self.catalog.marks(paper.key),
                "lib": lib}

    def export_notes(self, params: Dict[str, str]):
        from .. import cite, notes
        p = self._paper(params["key"])
        if not p.enriched and p.doi:
            cite.enrich(p)
            self.catalog.save_paper(p)
        style = params.get("style", "apa")
        ref = cite.reference_list([p], style)[0]
        text_cite = re.sub(r"^(\[1\] |1\. )", "", ref["text"])
        html_cite = re.sub(r"^(\[1\] |1\. )", "", ref["html"])
        doc = self.catalog.cache_get("doc:" + p.key)
        marks = self.catalog.marks(p.key)
        safe = re.sub(r"[^\w\- ]+", "", p.title)[:60].strip() or "paper"
        if params.get("format") == "docx":
            return notes.docx_bytes(p.title, html_cite, marks, doc), f"Notes - {safe}.docx", \
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return notes.markdown(p.title, text_cite, marks, doc).encode("utf-8"), f"Notes - {safe}.md", "text/markdown"

    def storage_info(self) -> Dict[str, Any]:
        from .. import storage
        from ..config import env
        c = self.catalog
        return {
            "data_dir": str(c.data_dir), "papers_dir": str(c.papers_dir),
            "data_default": str(c.home / "data"), "papers_default": str(c.home / "papers"),
            "data_locked": bool(env("DATA_DIR")), "papers_locked": bool(env("PAPERS_DIR")),
            "data_free_gb": storage.free_gb(c.data_dir), "papers_free_gb": storage.free_gb(c.papers_dir),
            "home": str(c.home), "ollama": storage.ollama_models_dir(),
        }

    def _paper(self, key: str):
        from .. import papers as P
        p = self.catalog.get_paper(key) or P.lookup_any(key)
        if not p:
            raise KeyError(key)
        return p

    def related(self, params: Dict[str, str]) -> Dict[str, Any]:
        from .. import related as R
        ident = params.get("key") or params.get("q") or ""
        if not ident.strip():
            raise KeyError("give a paper (DOI, PMID, title words or OpenAlex id)")
        ck = "related:" + ident.strip().lower() + ":" + params.get("n", "30")
        graph = None if params.get("refresh") == "1" else self.catalog.cache_get(ck, max_days=30)
        if graph is None:
            graph = R.build(ident, n=int(params.get("n", 30)))
            self.catalog.cache_put(ck, graph)
        for p in R.papers_of(graph):
            self.catalog.save_paper(p)
        return graph

    def key_points(self, key: str) -> Dict[str, Any]:
        from ..keypoints import key_points
        return key_points(self._paper(key))

    def summarize(self, body: Dict[str, Any]) -> Dict[str, Any]:
        from .. import llm
        p = self._paper(body["key"])
        s = llm.settings()
        ck = f"summary:{p.key}:{s['provider']}:{s['model']}:{int(bool(body.get('fulltext', True)))}"
        cached = None if body.get("refresh") else self.catalog.cache_get(ck)
        if cached:
            return cached
        out = llm.summarize(p, use_fulltext=bool(body.get("fulltext", True)))
        self.catalog.cache_put(ck, out)
        return out

    def links(self, uid: str) -> Dict[str, Any]:
        from .. import papers as P
        ds = self.catalog.get(uid)
        if not ds:
            raise KeyError(uid)
        found = P.papers_for_dataset(ds)
        for p in found:
            self.catalog.save_paper(p)
        return {"papers": [p.to_dict() for p in found]}

    def dataset(self, uid: str) -> Dict[str, Any]:
        ds = self.catalog.get(uid)
        if not ds:
            raise KeyError(uid)
        if ds.source != "Vendor portal":
            Agent(sources=[ds.source], catalog=self.catalog, use_llm=False).list_files(ds)
        d = ds.to_dict()
        d["downloaded"] = self.catalog.downloaded(ds.uid)
        d["inspections"] = self.catalog.inspections(ds.uid)
        return d

    def plan(self, body: Dict[str, Any]) -> Dict[str, Any]:
        from ..download import make_plan
        ds = self.catalog.get(body["id"])
        max_gb = float(body.get("max_gb") or 50)
        plan = make_plan(ds, self.catalog.data_dir, include=body.get("include") or None,
                         exclude=body.get("exclude") or None, max_bytes=int(max_gb * 1024 ** 3), catalog=self.catalog)
        return {"ok": plan.ok, "summary": plan.summary(), "folder": str(plan.folder),
                "files": [f.name for f in plan.files], "total": human_size(plan.total_bytes)}

    def start_download(self, body: Dict[str, Any]) -> str:
        from ..workflow import analyze_folder, fetch_dataset
        ds = self.catalog.get(body["id"])
        cat = self.catalog

        def task(log, progress):
            folder = fetch_dataset(ds, cat, include=body.get("include") or None, exclude=body.get("exclude") or None,
                                   max_gb=float(body.get("max_gb") or 50), yes=True, log=log, progress=progress)
            if folder and body.get("analyze", True):
                res = analyze_folder(folder, catalog=cat, ds=ds, convert=True, figures=True, log=log)
                return {"folder": str(folder), "report": str(res["report_md"]),
                        "figures": [str(p) for p in res["figures"]]}
            return {"folder": str(folder) if folder else None}
        return _job(task)

    def start_inspect(self, body: Dict[str, Any]) -> str:
        from ..workflow import analyze_folder
        ds = self.catalog.get(body["id"]) if body.get("id") else None
        cat = self.catalog

        def task(log, progress):
            res = analyze_folder(Path(body["path"]), catalog=cat, ds=ds, convert=bool(body.get("convert")),
                                 figures=bool(body.get("figures", True)) and not body.get("qc"),
                                 qc=bool(body.get("qc")), qc_thresholds=body.get("thresholds") or None,
                                 qc_keep_all=bool(body.get("keep_all")), log=log,
                                 step=lambda text, i, n: progress(text, i, n, "step"))
            return {"report": str(res["report_md"]), "figures": [str(p) for p in res["figures"]],
                    "inspection": res["inspection"], "qc": res["qc"],
                    "qc_report": str(res["qc_report"]) if res["qc_report"] else None,
                    "files": [str(res["qc_report"])] if res["qc_report"] else []}
        return _job(task)


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # quiet console
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: Any, code: int = 200) -> None:
            try:
                body = json.dumps(data, default=str, allow_nan=False)
            except ValueError:
                body = json.dumps(_clean(data), default=str)
            self._send(code, body.encode("utf-8"))

        def _body(self) -> Dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            q = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
            try:
                if url.path == "/":
                    return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
                if url.path in ("/icon.png", "/favicon.ico"):
                    return self._send(200, (HERE / "icon.png").read_bytes(), "image/png")
                if url.path == "/api/search":
                    return self._json(app.search(q))
                if url.path == "/api/dataset":
                    return self._json(app.dataset(q["id"]))
                if url.path == "/api/view/samples":
                    samples = app.views.samples(q["path"])
                    return self._json([{"index": i, "label": x.label, "platform": x.platform}
                                       for i, x in enumerate(samples)])
                if url.path == "/api/view/summary":
                    return self._json(app.views.get(q["path"], int(q.get("i", 0))).summary())
                if url.path == "/api/view/data":
                    view = app.views.get(q["path"], int(q.get("i", 0)))
                    return self._json(view.payload(q.get("color", "counts")))
                if url.path == "/api/papers":
                    return self._json(app.papers(q))
                if url.path == "/api/paper/datasets":
                    return self._json(app.paper_datasets(q["key"]))
                if url.path == "/api/related":
                    return self._json(app.related(q))
                if url.path == "/api/keypoints":
                    return self._json(app.key_points(q["key"]))
                if url.path == "/api/llm/settings":
                    from .. import llm
                    return self._json(llm.public_settings())
                if url.path == "/api/storage":
                    return self._json(app.storage_info())
                if url.path == "/api/llm/ollama":
                    from .. import llm
                    return self._json(llm.ollama_status())
                if url.path == "/api/llm/models":
                    from .. import llm
                    return self._json({"models": llm.list_models()})
                if url.path == "/api/links":
                    return self._json(app.links(q["id"]))
                if url.path == "/api/library":
                    cite = {"1": True, "0": False}.get(q.get("cite", ""))
                    return self._json({"papers": app.catalog.library(q.get("status", ""), cite, q.get("project", ""),
                                                                      q.get("q", "")),
                                       "projects": app.catalog.projects()})
                if url.path == "/api/reader/doc":
                    return self._json(app.reader_doc(q))
                if url.path == "/api/notes/export":
                    data, name, ctype = app.export_notes(q)
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                    self.send_header("X-Filename", urllib.parse.quote(name))
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    return self.wfile.write(data)
                if url.path == "/api/marks/papers":
                    out = {}
                    for k, n in app.catalog.papers_with_marks().items():
                        pp = app.catalog.get_paper(k)
                        out[k] = {"count": n, "title": pp.title if pp else k, "pdf_path": pp.pdf_path if pp else ""}
                    return self._json(out)
                if url.path == "/api/vocab":
                    from .. import vocab
                    return self._json({"species": list(vocab.SPECIES), "tissues": list(vocab.TISSUES),
                                       "diseases": list(vocab.DISEASES)})
                if url.path == "/api/library/state":
                    return self._json(app.catalog.library_state([k for k in q.get("keys", "").split("|") if k]))
                if url.path == "/api/cite":
                    return self._json(app.citations(q))
                if url.path == "/api/library/export":
                    text, name, ctype = app.export_refs(q)
                    self.send_response(200)
                    self.send_header("Content-Type", ctype + "; charset=utf-8")
                    self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                    body = text.encode("utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    return self.wfile.write(body)
                if url.path == "/api/bibtex":
                    from .. import papers as P
                    keys = [k for k in q.get("keys", "").split("|") if k]
                    entries = [P.bibtex(p) for p in (app.catalog.get_paper(k) for k in keys) if p]
                    return self._send(200, "\n".join(entries).encode("utf-8"), "text/plain; charset=utf-8")
                if url.path == "/api/catalog/papers":
                    return self._json(app.catalog.list_papers(q.get("q", "")))
                if url.path == "/api/catalog":
                    return self._json(app.catalog.list(q.get("q", "")))
                if url.path.startswith("/api/jobs/"):
                    job = JOBS.get(url.path.rsplit("/", 1)[-1])
                    return self._json(job or {"status": "unknown"}, 200 if job else 404)
                if url.path == "/file":
                    # Only files inside the agent's home or data folder may be served.
                    p = Path(q.get("path", "")).resolve()
                    allowed = [app.catalog.home.resolve(), app.catalog.data_dir.resolve(),
                               app.catalog.papers_dir.resolve()]
                    if not p.is_file() or not (str(p) in ALLOWED_FILES or any(a in p.parents for a in allowed)):
                        return self._json({"error": "not allowed"}, 403)
                    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                    return self._send(200, p.read_bytes(), ctype)
                self._json({"error": "not found"}, 404)
            except (KeyError, LookupError) as exc:
                self._json({"error": str(exc.args[0]) if exc.args else "not found"}, 404)
            except Exception as exc:
                self._json({"error": str(exc)}, 500)

        def do_POST(self):
            url = urllib.parse.urlparse(self.path)
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
                return self._json({"error": "requests from other websites are not allowed"}, 403)
            try:
                body = self._body()
                if url.path == "/api/plan":
                    return self._json(app.plan(body))
                if url.path == "/api/download":
                    return self._json({"job": app.start_download(body)})
                if url.path.startswith("/api/jobs/") and url.path.endswith("/cancel"):
                    job = JOBS.get(url.path.split("/")[3])
                    if not job:
                        return self._json({"error": "unknown job"}, 404)
                    job["cancel"] = True
                    return self._json({"ok": True})
                if url.path == "/api/reference":
                    return self._json({"job": app.start_reference(body)})
                if url.path == "/api/inspect":
                    return self._json({"job": app.start_inspect(body)})
                if url.path == "/api/paper/download":
                    return self._json(app.paper_download(body))
                if url.path == "/api/summarize":
                    return self._json(app.summarize(body))
                if url.path == "/api/llm/settings":
                    from .. import llm
                    return self._json(llm.save_settings(body.get("provider", "none"), body.get("model", ""),
                                                        body.get("api_key"), body.get("base_url", "")))
                if url.path == "/api/library":
                    return self._json(app.add_to_library(body))
                if url.path == "/api/marks":
                    return self._json(app.catalog.add_mark(body["paper"], body["label"], body.get("sentences", []),
                                                           body.get("section", ""), body.get("quote", ""),
                                                           body.get("comment", "")))
                if url.path == "/api/marks/update":
                    app.catalog.update_mark(body["id"], body.get("label"), body.get("comment"))
                    return self._json({"ok": True})
                if url.path == "/api/marks/delete":
                    app.catalog.delete_mark(body["id"])
                    return self._json({"ok": True})
                if url.path == "/api/storage":
                    from .. import storage
                    storage.save(app.catalog.home, body.get("data_dir", ""), body.get("papers_dir", ""))
                    return self._json(app.storage_info())
                if url.path == "/api/storage/ollama":
                    from .. import storage
                    return self._json(storage.set_ollama_models_dir(body.get("path", "")))
                if url.path == "/api/llm/ollama/restart":
                    from .. import storage
                    return self._json(storage.restart_ollama())
                if url.path == "/api/llm/ollama/pull":
                    from .. import llm
                    return self._json(llm.ollama_pull(body.get("model", "")))
                if url.path == "/api/llm/test":
                    from .. import llm
                    return self._json(llm.test())
                self._json({"error": "not found"}, 404)
            except Exception as exc:
                self._json({"error": str(exc)}, 500)

    return Handler


def make_server(host: str = "127.0.0.1", port: int = 8765, home: Optional[Path] = None):
    """Build the HTTP server without starting it (port 0 picks a free port)."""
    app = App(home)
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    return httpd, app


def serve(host: str = "127.0.0.1", port: int = 8765, home: Optional[Path] = None, open_browser: bool = True) -> None:
    httpd, app = make_server(host, port, home)
    url = f"http://{host}:{port}/"
    print(f"OmicScout is running at {url}  (Ctrl+C to stop)")
    print(f"Catalog: {app.catalog.path}   Downloads: {app.catalog.data_dir}")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
