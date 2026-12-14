"""OmicScout as a desktop app: the browser interface in its own window.

Starts the local server on a free port (only reachable from this computer)
and opens it in a native window through pywebview (Edge WebView2 on Windows,
WebKit on macOS). Without pywebview it falls back to the default browser.
Closing the window stops OmicScout.
"""
from __future__ import annotations

import sys
import threading
import webbrowser
from pathlib import Path
from typing import Optional

from . import __version__


def main(argv: Optional[list] = None) -> int:
    from .web.server import make_server
    home = None
    args = list(sys.argv[1:] if argv is None else argv)
    if "--home" in args:
        home = Path(args[args.index("--home") + 1])
    httpd, app = make_server("127.0.0.1", 0, home)
    port = httpd.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    if "--smoke-test" in args:  # used by the build pipeline: does the packaged app start and serve its page?
        import urllib.request
        body = urllib.request.urlopen(url, timeout=20).read().decode("utf-8", "replace")
        ok = "OmicScout" in body
        import importlib
        import importlib.util
        missing = []
        for mod in ("numpy", "pandas", "scipy.sparse", "h5py", "anndata", "pyarrow", "openpyxl", "matplotlib", "pypdf", "docx"):
            try:
                importlib.import_module(mod)
            except Exception as exc:  # report every analysis dependency the bundle lacks
                missing.append(f"{mod} ({exc.__class__.__name__})")
        if missing:
            ok = False
            print("missing analysis libraries: " + ", ".join(missing))
        target = args[args.index("--smoke-test") + 1] if len(args) > args.index("--smoke-test") + 1 else None
        if target and ok:  # optionally inspect a real folder with the bundled libraries
            from .inspector import inspect_path
            rep = inspect_path(Path(target))
            for s in rep["samples"]:
                print(f"inspected {s['sample']}: {s['platform']}, {s['n_cells']:,} {s.get('unit', 'cells')}, "
                      f"{s['n_genes']:,} genes")
            ok = bool(rep["samples"])
        print(f"smoke test {'passed' if ok else 'FAILED'}: {url}; "
              f"window support: {'yes' if importlib.util.find_spec('webview') else 'no (browser fallback)'}")
        httpd.shutdown()
        return 0 if ok else 1
    try:
        import webview  # pywebview
    except ImportError:
        print(f"OmicScout {__version__} is running at {url} (install 'pywebview' for a separate window).")
        print("Close this window or press Ctrl+C to stop.")
        webbrowser.open(url)
        try:
            thread.join()
        except KeyboardInterrupt:
            pass
        return 0
    try:
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True  # record pages open in the normal browser
    except Exception:
        pass
    holder = {}

    class Api:
        """Called from the page: native dialogs that a browser page can't open."""

        def pick_folder(self, start: str = "") -> str:
            kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or getattr(webview, "FOLDER_DIALOG")
            result = holder["window"].create_file_dialog(kind, directory=start or "")
            return result[0] if result else ""

        def pick_pdf(self, start: str = "") -> str:
            kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or getattr(webview, "OPEN_DIALOG")
            result = holder["window"].create_file_dialog(kind, directory=start or "",
                                                         file_types=("PDF files (*.pdf)", "All files (*.*)"))
            return result[0] if result else ""

        def save_bytes(self, name: str, b64: str) -> str:
            import base64
            kind = getattr(getattr(webview, "FileDialog", None), "SAVE", None) or getattr(webview, "SAVE_DIALOG")
            result = holder["window"].create_file_dialog(kind, save_filename=name)
            path = result[0] if isinstance(result, (list, tuple)) else result
            if not path:
                return ""
            Path(path).write_bytes(base64.b64decode(b64))
            return str(path)

        def save_file(self, name: str, text: str) -> str:
            kind = getattr(getattr(webview, "FileDialog", None), "SAVE", None) or getattr(webview, "SAVE_DIALOG")
            result = holder["window"].create_file_dialog(kind, save_filename=name)
            path = result[0] if isinstance(result, (list, tuple)) else result
            if not path:
                return ""
            Path(path).write_text(text, encoding="utf-8")
            return str(path)

    holder["window"] = webview.create_window(f"OmicScout {__version__}", url, width=1440, height=920,
                                             min_size=(900, 600), js_api=Api(),
                                             text_select=True)  # pywebview blocks selecting text by default
    webview.start()
    httpd.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
