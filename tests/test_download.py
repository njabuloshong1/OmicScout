"""Downloads against a local HTTP server: plan limits, resume, checksums, safe extraction."""
import hashlib
import io
import tarfile
import threading
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from spatial_data_agent import download as dl
from spatial_data_agent.catalog import Catalog
from spatial_data_agent.models import Dataset, RemoteFile


class RangeHandler(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.translate_path(self.path)
        data = open(path, "rb").read()
        rng = self.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            data = data[start:]
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "srv"
    root.mkdir()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(RangeHandler, directory=str(root)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_plan_resume_checksum_and_catalog(server, tmp_path):
    root, base = server
    payload = b"x" * 100000
    (root / "data.bin").write_bytes(payload)
    md5 = hashlib.md5(payload).hexdigest()
    ds = Dataset("Zenodo", "9", "t", "u", files=[
        RemoteFile("data.bin", f"{base}/data.bin", len(payload), f"md5:{md5}"),
        RemoteFile("big_transcripts.csv.gz", f"{base}/nope", 10 ** 12)])
    cat = Catalog(tmp_path / "home")
    plan = dl.make_plan(ds, tmp_path / "dl", exclude=["*transcripts*"], max_bytes=10 ** 6, catalog=cat)
    assert plan.ok and [f.name for f in plan.files] == ["data.bin"]
    # simulate an interrupted earlier attempt
    (plan.folder / "data.bin.part").write_bytes(payload[:40000])
    paths = dl.execute(plan, catalog=cat, log=lambda m: None)
    assert paths[0].read_bytes() == payload
    assert "data.bin" in cat.downloaded(ds.uid)
    again = dl.make_plan(ds, tmp_path / "dl", exclude=["*transcripts*"], catalog=cat)
    assert again.files == [] and again.skipped == ["data.bin"]


def test_size_limit_and_bad_checksum(server, tmp_path):
    root, base = server
    (root / "f.bin").write_bytes(b"abc")
    ds = Dataset("Zenodo", "1", "t", "u", files=[RemoteFile("f.bin", f"{base}/f.bin", 3, "md5:deadbeef")])
    assert not dl.make_plan(ds, tmp_path, max_bytes=1).ok
    plan = dl.make_plan(ds, tmp_path)
    logs = []
    assert dl.execute(plan, log=logs.append) == []
    assert any("Checksum mismatch" in m for m in logs)


def test_manual_and_restricted_refused(tmp_path):
    for mode in ("manual", "restricted"):
        ds = Dataset("X", mode, "t", "u", download=mode)
        assert not dl.make_plan(ds, tmp_path).ok


def test_safe_extraction(tmp_path):
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as z:
        z.writestr("outs/cells.csv", "a,b\n1,2\n")
    assert (dl.extract_archive(good) / "outs" / "cells.csv").exists()

    evil = tmp_path / "evil.tar.gz"
    with tarfile.open(evil, "w:gz") as t:
        info = tarfile.TarInfo("../../escape.txt")
        info.size = 3
        t.addfile(info, io.BytesIO(b"bad"))
    with pytest.raises(ValueError):
        dl.extract_archive(evil)
    assert not (tmp_path.parent / "escape.txt").exists()


def test_safe_name():
    assert dl.safe_name("../../etc/passwd") == "etc/passwd"
    assert dl.safe_name('a:b*?.h5') == "a_b__.h5"


def test_http_retries_busy_server(tmp_path):
    from http.server import BaseHTTPRequestHandler
    from spatial_data_agent import http as H
    calls = []

    class Busy(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            calls.append(1)
            if len(calls) < 2:
                self.send_response(503)
                self.send_header("Retry-After", "1")
                self.end_headers()
                return
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Busy)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    assert H.get_json(f"http://127.0.0.1:{httpd.server_address[1]}/") == {"ok": True}
    httpd.shutdown()
    assert len(calls) == 2
