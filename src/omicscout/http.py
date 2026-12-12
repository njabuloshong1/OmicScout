"""Tiny HTTP layer built on the standard library (no required dependencies).

Adds a polite User-Agent, retries with backoff, and a per-host rate limit so
the agent stays within repository usage policies (NCBI asks for at most 3
requests per second without an API key).
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

from . import __version__

USER_AGENT = f"omicscout/{__version__} (+https://github.com/njabuloshong1/OmicScout)"
DEFAULT_TIMEOUT = 30
_MIN_INTERVAL = {"eutils.ncbi.nlm.nih.gov": 0.34, "ftp.ncbi.nlm.nih.gov": 0.2}
_last_call: Dict[str, float] = {}
_lock = threading.Lock()


class HttpError(RuntimeError):
    def __init__(self, url: str, status: Optional[int], message: str):
        super().__init__(f"{message} ({status}) for {url}" if status else f"{message} for {url}")
        self.url = url
        self.status = status


def _throttle(url: str) -> None:
    host = urllib.parse.urlparse(url).netloc
    interval = _MIN_INTERVAL.get(host)
    if os.environ.get("NCBI_API_KEY") and host == "eutils.ncbi.nlm.nih.gov":
        interval = 0.11
    if not interval:
        return
    with _lock:
        wait = _last_call.get(host, 0) + interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.monotonic()


def request(
    url: str,
    *,
    method: str = "GET",
    params: Optional[Dict[str, Any]] = None,
    data: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = 4,
) -> bytes:
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(clean, doseq=True)
    hdrs = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    hdrs.update(headers or {})
    last_exc: Optional[Exception] = None
    for attempt in range(retries):
        _throttle(url)
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                # Busy or briefly down: wait as the server asks, otherwise back off 2, 4, 8 s.
                wait = 2.0 ** (attempt + 1)
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                if retry_after and retry_after.strip().isdigit():
                    wait = min(float(retry_after), 30.0)
                time.sleep(wait)
                continue
            detail = ""
            try:
                detail = exc.read(400).decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            raise HttpError(url, exc.code, f"HTTP error{': ' + detail if detail else ''}") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
    raise HttpError(url, None, f"Network error: {last_exc}")


def get_json(url: str, **kw: Any) -> Any:
    kw.setdefault("headers", {})["Accept"] = "application/json"
    return json.loads(request(url, **kw).decode("utf-8"))


def post_json(url: str, payload: Dict[str, Any], **kw: Any) -> Any:
    headers = kw.pop("headers", {})
    headers.update({"Content-Type": "application/json", "Accept": "application/json"})
    body = json.dumps(payload).encode("utf-8")
    return json.loads(request(url, method="POST", data=body, headers=headers, **kw).decode("utf-8"))


def get_text(url: str, **kw: Any) -> str:
    return request(url, **kw).decode("utf-8", errors="replace")


def head_size(url: str, timeout: float = 20) -> Optional[int]:
    """Content-Length of a URL, or None if the server won't say."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        _throttle(url)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            length = resp.headers.get("Content-Length")
            return int(length) if length else None
    except Exception:
        return None
