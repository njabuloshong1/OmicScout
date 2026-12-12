"""Where OmicScout saves things: datasets, papers and (for Ollama) AI models.

Chosen in the app (Settings → Where files are saved) and stored in
``<home>/settings.json`` under ``"storage"``. Environment variables
(``OMICSCOUT_DATA_DIR``, ``OMICSCOUT_PAPERS_DIR``) still take priority.

Ollama keeps its models wherever the ``OLLAMA_MODELS`` environment variable
points. On Windows OmicScout can set that variable for your account and
restart Ollama; elsewhere it shows how to do it.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional


def _file(home: Path) -> Path:
    return Path(home) / "settings.json"


def read_all(home: Path) -> Dict[str, Any]:
    try:
        return json.loads(_file(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_section(home: Path, section: str, value: Dict[str, Any]) -> None:
    """Replace one section of settings.json, keeping the others (such as the AI key)."""
    data = read_all(home)
    data[section] = value
    path = _file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def chosen(home: Path, name: str) -> Optional[str]:
    return (read_all(home).get("storage") or {}).get(name) or None


def free_gb(path: Path) -> Optional[float]:
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return round(shutil.disk_usage(p).free / 1e9, 1)
    except OSError:
        return None


def check_folder(path: str) -> Path:
    """Create the folder if needed and make sure OmicScout can write there."""
    p = Path(os.path.expanduser(path.strip().strip('"'))).resolve()
    if str(p) == "/":
        raise ValueError("Choose a folder, not the root of the system disk.")
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".omicscout-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise ValueError(f"OmicScout can't write to {p}: {exc.strerror or exc}") from exc
    return p


def save(home: Path, data_dir: str = "", papers_dir: str = "") -> Dict[str, str]:
    """Store the chosen folders; an empty value means 'use the default'."""
    out: Dict[str, str] = {}
    if data_dir.strip():
        out["data_dir"] = str(check_folder(data_dir))
    if papers_dir.strip():
        out["papers_dir"] = str(check_folder(papers_dir))
    write_section(home, "storage", out)
    return out


# ---------------------------------------------------------------- Ollama models folder

def ollama_default_models() -> str:
    return str(Path.home() / ".ollama" / "models")


def ollama_models_dir() -> Dict[str, Any]:
    """Where Ollama saves models (for the current account), and whether OmicScout can change it."""
    value = os.environ.get("OLLAMA_MODELS", "")
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value = winreg.QueryValueEx(key, "OLLAMA_MODELS")[0]
        except OSError:
            pass
    path = value or ollama_default_models()
    return {"path": path, "is_default": not value, "default": ollama_default_models(),
            "can_change": sys.platform == "win32", "free_gb": free_gb(Path(path))}


def set_ollama_models_dir(path: str) -> Dict[str, Any]:
    """Point Ollama at a new models folder (Windows: per-user environment variable). Needs an Ollama restart."""
    if sys.platform != "win32":
        raise RuntimeError("On macOS and Linux, set OLLAMA_MODELS yourself (see the Ollama documentation), "
                           "then restart Ollama.")
    folder = check_folder(path)
    import ctypes
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "OLLAMA_MODELS", 0, winreg.REG_EXPAND_SZ, str(folder))
    # tell running programs (Explorer, and Ollama when it next starts) that the environment changed
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
    os.environ["OLLAMA_MODELS"] = str(folder)
    return {**ollama_models_dir(), "needs_restart": True}


def restart_ollama() -> Dict[str, Any]:
    """Windows: stop Ollama and start it again so it picks up a new models folder."""
    if sys.platform != "win32":
        raise RuntimeError("Quit Ollama and open it again to apply the change.")
    for name in ("ollama app.exe", "ollama.exe"):
        subprocess.run(["taskkill", "/IM", name, "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    candidates = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe",
                  Path(os.environ.get("ProgramFiles", "")) / "Ollama" / "ollama app.exe"]
    for exe in candidates:
        if exe.is_file():
            env = dict(os.environ)
            env["OLLAMA_MODELS"] = ollama_models_dir()["path"]
            subprocess.Popen([str(exe)], env=env, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
            return {"restarted": True}
    return {"restarted": False, "message": "Ollama was stopped. Open it again from the Start menu."}
