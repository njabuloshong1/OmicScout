"""Browser interface served by the standard library (``sda serve``).

Binds to 127.0.0.1 by default so only your own computer can reach it.
"""
from __future__ import annotations

import json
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


def _job(fn, *args, **kwargs) -> str:
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "status": "running", "log": [], "progress": None, "result": None}
    JOBS[jid] = job

    def log(msg: str) -> None:
        job["log"].append(str(msg))

    def progress(name: str, done: int, total: Optional[int]) -> None:
        job["progress"] = {"file": name, "done": done, "total": total,
                           "text": f"{name}: {human_size(done)}" + (f" of {human_size(total)}" if total else "")}

    def run():
        try:
            job["result"] = fn(*args, log=log, progress=progress, **kwargs)
            for f in (job["result"] or {}).get("figures", []):
                ALLOWED_FILES.add(str(Path(f).resolve()))
            job["status"] = "done"
        except Exception as exc:
            job["status"] = "failed"
            log(f"Error: {exc}")
            log(traceback.format_exc(limit=3))

    threading.Thread(target=run, daemon=True).start()
    return jid


class App:
    def __init__(self, home: Optional[Path] = None):
        self.catalog = Catalog(home)
        self.lock = threading.Lock()

    def search(self, params: Dict[str, str]) -> Dict[str, Any]:
        sources = [s for s in params.get("sources", "").split(",") if s] or None
        agent = Agent(sources=sources, catalog=self.catalog, use_llm=params.get("llm", "1") == "1")
        res = agent.search(params.get("q", ""), limit=int(params.get("limit", 20)))
        return res.to_dict()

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
                                 figures=bool(body.get("figures", True)), log=log)
            return {"report": str(res["report_md"]), "figures": [str(p) for p in res["figures"]],
                    "inspection": res["inspection"]}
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
            self._send(code, json.dumps(data, default=str).encode("utf-8"))

        def _body(self) -> Dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            q = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
            try:
                if url.path == "/":
                    return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
                if url.path == "/api/search":
                    return self._json(app.search(q))
                if url.path == "/api/dataset":
                    return self._json(app.dataset(q["id"]))
                if url.path == "/api/catalog":
                    return self._json(app.catalog.list(q.get("q", "")))
                if url.path.startswith("/api/jobs/"):
                    job = JOBS.get(url.path.rsplit("/", 1)[-1])
                    return self._json(job or {"status": "unknown"}, 200 if job else 404)
                if url.path == "/file":
                    # Only files inside the agent's home or data folder may be served.
                    p = Path(q.get("path", "")).resolve()
                    allowed = [app.catalog.home.resolve(), app.catalog.data_dir.resolve()]
                    if not p.is_file() or not (str(p) in ALLOWED_FILES or any(a in p.parents for a in allowed)):
                        return self._json({"error": "not allowed"}, 403)
                    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                    return self._send(200, p.read_bytes(), ctype)
                self._json({"error": "not found"}, 404)
            except KeyError as exc:
                self._json({"error": f"unknown id {exc}"}, 404)
            except Exception as exc:
                self._json({"error": str(exc)}, 500)

        def do_POST(self):
            url = urllib.parse.urlparse(self.path)
            try:
                body = self._body()
                if url.path == "/api/plan":
                    return self._json(app.plan(body))
                if url.path == "/api/download":
                    return self._json({"job": app.start_download(body)})
                if url.path == "/api/inspect":
                    return self._json({"job": app.start_inspect(body)})
                self._json({"error": "not found"}, 404)
            except Exception as exc:
                self._json({"error": str(exc)}, 500)

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8765, home: Optional[Path] = None, open_browser: bool = True) -> None:
    app = App(home)
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    url = f"http://{host}:{port}/"
    print(f"Spatial Data Agent is running at {url}  (Ctrl+C to stop)")
    print(f"Catalog: {app.catalog.path}   Downloads: {app.catalog.data_dir}")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
