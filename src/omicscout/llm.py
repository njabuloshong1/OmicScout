"""Optional AI model, used for paper summaries and for reading free-form search requests.

OmicScout works fully without it. Pick a provider in the app (Settings) or with
``omicscout llm``:

Free
  * ``ollama``     - runs on your own computer, no key, no limits (install Ollama first)
  * ``groq``       - free key from console.groq.com
  * ``gemini``     - free key from aistudio.google.com
  * ``openrouter`` - free key from openrouter.ai; models ending in ``:free`` cost nothing
Paid (your own API key, billed by the provider)
  * ``openai``, ``anthropic``
Other
  * ``custom``     - any OpenAI-compatible server (base URL + optional key)

Settings live in ``<home>/settings.json`` (readable only by you where the system
allows). Environment variables still work and take priority:
``OMICSCOUT_LLM_PROVIDER``, ``OMICSCOUT_LLM_MODEL``, ``OMICSCOUT_LLM_API_KEY``,
``OMICSCOUT_LLM_BASE_URL``, or the providers' own ``ANTHROPIC_API_KEY`` /
``OPENAI_API_KEY``.

For searches the model only *interprets the request*; its answer is checked
against the controlled vocabularies, and searching, downloading and analysis stay
deterministic.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import http, vocab
from .config import env
from .query import Query, parse_query

PROVIDERS: Dict[str, Dict[str, Any]] = {
    "none": {"label": "Off", "tier": "", "needs_key": False, "base_url": "", "model": "",
             "help": "No AI. Key points still work (they use the authors' own sentences)."},
    "groq": {"label": "Groq (easiest: free key, nothing to install)", "tier": "free", "needs_key": True,
             "base_url": "https://api.groq.com/openai/v1", "model": "llama-3.3-70b-versatile",
             "key_url": "https://console.groq.com/keys",
             "help": "Recommended to start. Sign in, create a free key (no credit card), paste it here. Daily request limits apply."},
    "gemini": {"label": "Google Gemini", "tier": "free", "needs_key": True,
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.5-flash",
               "key_url": "https://aistudio.google.com/apikey",
               "help": "Free key from Google AI Studio. Free-tier limits are shown there."},
    "openrouter": {"label": "OpenRouter", "tier": "free", "needs_key": True,
                   "base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-oss-20b:free",
                   "key_url": "https://openrouter.ai/keys",
                   "help": "Free key. Models whose name ends in ':free' cost nothing; others are paid."},
    "ollama": {"label": "Ollama (runs on this computer)", "tier": "free", "needs_key": False,
               "base_url": "http://localhost:11434/v1", "model": "llama3.1:8b",
               "key_url": "https://ollama.com/download",
               "help": "Free, private and unlimited, but needs the free Ollama program installed and a model "
                       "downloaded (2 to 5 GB). OmicScout checks for it and can download the model for you. "
                       "Works best with an NVIDIA GPU."},
    "openai": {"label": "OpenAI", "tier": "paid", "needs_key": True,
               "base_url": "https://api.openai.com/v1", "model": "gpt-5-mini",
               "key_url": "https://platform.openai.com/api-keys",
               "help": "Paid: needs your own API key; usage is billed to your OpenAI account."},
    "anthropic": {"label": "Anthropic (Claude)", "tier": "paid", "needs_key": True,
                  "base_url": "https://api.anthropic.com/v1", "model": "claude-haiku-4-5",
                  "key_url": "https://console.anthropic.com/settings/keys",
                  "help": "Paid: needs your own API key; usage is billed to your Anthropic account."},
    "custom": {"label": "Other (OpenAI-compatible)", "tier": "other", "needs_key": False,
               "base_url": "", "model": "",
               "help": "Any server that speaks the OpenAI chat API: enter its base URL, model and key if it needs one."},
}

_home: Optional[Path] = None


def set_home(home: Path) -> None:
    global _home
    _home = Path(home)


def settings_path() -> Path:
    from .catalog import default_home
    return (_home or default_home()) / "settings.json"


def _read_file() -> Dict[str, Any]:
    try:
        return json.loads(settings_path().read_text(encoding="utf-8")).get("llm", {})
    except (OSError, ValueError):
        return {}


def settings() -> Dict[str, Any]:
    """The active configuration: environment variables first, then the settings file."""
    s = {"provider": "none", "model": "", "api_key": "", "base_url": ""}
    s.update({k: v for k, v in _read_file().items() if k in s and v is not None})
    if env("LLM_PROVIDER"):
        s["provider"] = env("LLM_PROVIDER")
    elif os.environ.get("ANTHROPIC_API_KEY") and s["provider"] == "none":
        s.update(provider="anthropic", api_key=os.environ["ANTHROPIC_API_KEY"])
    elif os.environ.get("OPENAI_API_KEY") and s["provider"] == "none":
        s.update(provider="custom" if env("LLM_BASE_URL") else "openai", api_key=os.environ["OPENAI_API_KEY"])
    elif env("LLM_BASE_URL") and s["provider"] == "none":
        s["provider"] = "custom"
    for name in ("model", "api_key", "base_url"):
        if env("LLM_" + name.upper()):
            s[name] = env("LLM_" + name.upper())
    if s["provider"] not in PROVIDERS:
        s["provider"] = "custom"
    p = PROVIDERS[s["provider"]]
    s["model"] = s["model"] or p["model"]
    s["base_url"] = (s["base_url"] or p["base_url"]).rstrip("/")
    if not s["api_key"] and s["provider"] == "openai":
        s["api_key"] = os.environ.get("OPENAI_API_KEY", "")
    if not s["api_key"] and s["provider"] == "anthropic":
        s["api_key"] = os.environ.get("ANTHROPIC_API_KEY", "")
    return s


def save_settings(provider: str, model: str = "", api_key: Optional[str] = None, base_url: str = "") -> Dict[str, Any]:
    """Store the choice. ``api_key=None`` keeps the saved key; ``""`` removes it."""
    if provider not in PROVIDERS:
        raise ValueError(f"Unknown provider {provider!r}. Choose from: {', '.join(PROVIDERS)}")
    old = _read_file()
    new = {"provider": provider, "model": model.strip(), "base_url": base_url.strip(),
           "api_key": old.get("api_key", "") if api_key is None else api_key.strip()}
    if provider != old.get("provider") and api_key is None:
        new["api_key"] = ""  # never send one provider's key to another
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        everything = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        everything = {}
    everything["llm"] = new
    path.write_text(json.dumps(everything, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return public_settings()


def public_settings() -> Dict[str, Any]:
    """Settings safe to show in the app: the key is masked."""
    s = settings()
    key = s.pop("api_key")
    s["has_key"] = bool(key)
    s["key_hint"] = ("…" + key[-4:]) if len(key) > 8 else ("set" if key else "")
    s["enabled"] = enabled()
    s["file"] = str(settings_path())
    return {"settings": s, "providers": PROVIDERS}


def enabled() -> bool:
    s = settings()
    if s["provider"] == "none" or not s["base_url"] or not s["model"]:
        return False
    return bool(s["api_key"]) or not PROVIDERS[s["provider"]]["needs_key"]


def _friendly(exc: Exception, s: Dict[str, Any]) -> RuntimeError:
    """Turn network and HTTP failures into a message that says what to do."""
    status = getattr(exc, "status", None)
    label = PROVIDERS.get(s["provider"], {}).get("label", s["provider"])
    if status is None:
        if s["provider"] == "ollama":
            return RuntimeError("Ollama isn't running on this computer. Install it from ollama.com (or start it if it is "
                                f"installed), then run 'ollama pull {s['model'] or 'llama3.1:8b'}' once in a terminal.")
        return RuntimeError(f"Could not reach {label} at {s['base_url']}. Check your internet connection and the address.")
    if status in (401, 403):
        return RuntimeError(f"{label} rejected the API key. Check that it was copied completely, or create a new one.")
    if status == 404:
        return RuntimeError(f"{label} doesn't know the model '{s['model']}'. Click 'List available models' and pick one.")
    if status == 429:
        return RuntimeError(f"{label} says you've hit its rate or free-tier limit. Wait a little, or try another provider.")
    return RuntimeError(f"{label} returned an error ({status}): {exc}")


def call(prompt: str, max_tokens: int = 900, timeout: float = 120) -> str:
    try:
        return _call(prompt, max_tokens, timeout)
    except http.HttpError as exc:
        raise _friendly(exc, settings()) from exc


def _call(prompt: str, max_tokens: int, timeout: float) -> str:
    s = settings()
    if not enabled():
        raise RuntimeError("No AI model is set up. Choose one in Settings (free options are available).")
    if s["provider"] == "anthropic":
        data = http.post_json(
            f"{s['base_url']}/messages",
            {"model": s["model"], "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]},
            headers={"x-api-key": s["api_key"], "anthropic-version": "2023-06-01"}, timeout=timeout, retries=2)
        return "".join(b.get("text", "") for b in data.get("content", []))
    headers = {"Authorization": "Bearer " + s["api_key"]} if s["api_key"] else {}
    if s["provider"] == "openrouter":
        headers.update({"HTTP-Referer": "https://github.com/njabuloshong1/OmicScout", "X-Title": "OmicScout"})
    data = http.post_json(
        f"{s['base_url']}/chat/completions",
        {"model": s["model"], "messages": [{"role": "user", "content": prompt}], "temperature": 0},
        headers=headers, timeout=timeout, retries=2)
    return data["choices"][0]["message"]["content"]


def list_models() -> List[str]:
    """Model names the chosen provider offers (to pick from in Settings)."""
    s = settings()
    headers: Dict[str, str] = {}
    if s["provider"] == "anthropic":
        headers = {"x-api-key": s["api_key"], "anthropic-version": "2023-06-01"}
    elif s["api_key"]:
        headers = {"Authorization": "Bearer " + s["api_key"]}
    try:
        data = http.get_json(f"{s['base_url']}/models", headers=headers, timeout=30, retries=1)
    except http.HttpError as exc:
        raise _friendly(exc, s) from exc
    names = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
    if s["provider"] == "openrouter":
        names.sort(key=lambda n: (not n.endswith(":free"), n))
    elif s["provider"] == "gemini":
        names = [n.replace("models/", "") for n in names]
    return names


# ---------------------------------------------------------------- Ollama helpers

OLLAMA_MODELS = [
    {"name": "llama3.2:3b", "size": "about 2 GB", "note": "fast, works on most computers"},
    {"name": "llama3.1:8b", "size": "about 5 GB", "note": "better summaries; best with an 8 GB GPU"},
    {"name": "qwen2.5:7b", "size": "about 5 GB", "note": "good with scientific text; best with an 8 GB GPU"},
]
_pull: Dict[str, Any] = {}


def _ollama_root() -> str:
    base = settings()["base_url"] if settings()["provider"] == "ollama" else PROVIDERS["ollama"]["base_url"]
    return re.sub(r"/v1/?$", "", base.rstrip("/"))


def ollama_status() -> Dict[str, Any]:
    """Is Ollama running here, and which models does it already have?"""
    try:
        data = http.get_json(f"{_ollama_root()}/api/tags", timeout=4, retries=1)
        models = [m.get("name", "") for m in data.get("models", [])]
        running = True
    except http.HttpError:
        models, running = [], False
    s = settings()
    wanted = s["model"] if s["provider"] == "ollama" else PROVIDERS["ollama"]["model"]
    have = wanted in models or any(m.split(":")[0] == wanted and m.endswith(":latest") for m in models)
    return {"running": running, "models": models, "model": wanted, "has_model": have,
            "suggested": OLLAMA_MODELS, "pull": dict(_pull), "download_url": "https://ollama.com/download"}


def ollama_pull(model: str) -> Dict[str, Any]:
    """Start downloading a model into Ollama in the background; poll ollama_status() for progress."""
    import threading
    import urllib.request
    if _pull.get("active"):
        return dict(_pull)
    model = model.strip()
    if not re.fullmatch(r"[A-Za-z0-9._/\-]+(:[A-Za-z0-9._\-]+)?", model):
        raise ValueError(f"Not a valid model name: {model!r}")
    _pull.clear()
    _pull.update(active=True, model=model, status="starting", completed=0, total=0, error="", done=False)

    def run():
        try:
            req = urllib.request.Request(f"{_ollama_root()}/api/pull", data=json.dumps({"model": model}).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                for line in resp:
                    if not line.strip():
                        continue
                    msg = json.loads(line)
                    if msg.get("error"):
                        raise RuntimeError(msg["error"])
                    _pull["status"] = msg.get("status", _pull["status"])
                    if msg.get("total"):
                        _pull["total"], _pull["completed"] = msg["total"], msg.get("completed", 0)
            _pull.update(done=True, status="success")
        except Exception as exc:  # shown in the app
            _pull["error"] = str(exc) or exc.__class__.__name__
        finally:
            _pull["active"] = False

    threading.Thread(target=run, daemon=True).start()
    return dict(_pull)


def test() -> Dict[str, Any]:
    reply = call("Reply with the single word: ready", max_tokens=20, timeout=60)
    return {"ok": bool(reply.strip()), "reply": reply.strip()[:200], "provider": settings()["provider"],
            "model": settings()["model"]}


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------------- paper summaries

SUMMARY_PROMPT = """Summarize this research paper for a scientist deciding whether to read it.
Use only the text below; if something is not stated, write "not stated". Use American English.
Return only a JSON object with these keys:
"one_sentence": the main finding in one sentence,
"key_points": a list of 3 to 5 short key points,
"methods": the main methods, technologies or platforms, one sentence,
"data": datasets, samples or accessions used, one sentence,
"limitations": limitations the authors mention, one sentence.

Title: {title}
{source_label}:
{text}"""


def fulltext(p) -> str:
    """Open-access full text from Europe PMC, as plain text (empty if unavailable)."""
    if not p.pmcid:
        return ""
    try:
        xml = http.get_text(f"https://www.ebi.ac.uk/europepmc/webservices/rest/{p.pmcid}/fullTextXML", timeout=60)
    except Exception:
        return ""
    xml = re.sub(r"<(ref-list|table-wrap|fig)\b.*?</\1>", " ", xml, flags=re.DOTALL)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", xml)).strip()


def summarize(p, use_fulltext: bool = True, max_chars: int = 24000) -> Dict[str, Any]:
    text, label = "", "Abstract"
    if use_fulltext:
        text = fulltext(p)
        if text:
            label = "Full text (open access, may be shortened)"
    if not text:
        text = p.abstract
    if not text:
        raise ValueError("This paper has no abstract or open-access text to summarize.")
    reply = call(SUMMARY_PROMPT.format(title=p.title, source_label=label, text=text[:max_chars]), max_tokens=900)
    data = _extract_json(reply) or {"one_sentence": reply.strip()[:600], "key_points": []}
    if not isinstance(data.get("key_points"), list):
        data["key_points"] = [str(data.get("key_points"))] if data.get("key_points") else []
    s = settings()
    data.update(source=label, provider=s["provider"], model=s["model"])
    return data


# ---------------------------------------------------------------- search requests

PROMPT = """You convert requests for public {what} datasets into JSON.
Return only a JSON object with these keys:
platforms (list, from: {platforms}), species (one of: {species}, or null),
tissues (list, from: {tissues}), diseases (list, from: {diseases}),
min_genes (int or null), min_cells (int or null), require_annotations (bool),
require_reference (bool), preservation ("FFPE", "fresh frozen" or null),
keywords (list of other important search words, at most 4).
Request: {text}"""
WHAT = {"spatial": "spatial transcriptomics", "single-cell": "single-cell RNA-seq",
        "cancer-genomics": "cancer genomics (RNA, DNA, clinical)"}


def refine(text: str, modality: Optional[str] = None) -> Query:
    """Rule-based parse, then let the AI model fill gaps. Falls back silently."""
    q = parse_query(text, modality)
    if not enabled():
        return q
    prompt = PROMPT.format(
        what=WHAT.get(q.modality or modality or "spatial", "omics"),
        platforms=", ".join(vocab.PLATFORMS), species=", ".join(vocab.SPECIES),
        tissues=", ".join(vocab.TISSUES), diseases=", ".join(vocab.DISEASES), text=text,
    )
    try:
        data = _extract_json(call(prompt, max_tokens=600, timeout=60))
    except Exception:
        return q
    if not data:
        return q
    pick = lambda vals, allowed: [v for v in (vals or []) if v in allowed]  # noqa: E731
    q.platforms = q.platforms or pick(data.get("platforms"), vocab.PLATFORMS)
    if not q.species and data.get("species") in vocab.SPECIES:
        q.species = data["species"]
    q.tissues = q.tissues or pick(data.get("tissues"), vocab.TISSUES)
    q.diseases = q.diseases or pick(data.get("diseases"), vocab.DISEASES)
    for key in ("min_genes", "min_cells"):
        if getattr(q, key) is None and isinstance(data.get(key), int) and data[key] > 0:
            setattr(q, key, data[key])
    q.require_annotations = q.require_annotations or bool(data.get("require_annotations"))
    q.require_reference = q.require_reference or bool(data.get("require_reference"))
    if not q.preservation and data.get("preservation") in vocab.PRESERVATION:
        q.preservation = data["preservation"]
    extra = [k for k in (data.get("keywords") or []) if isinstance(k, str) and len(k) < 40][:4]
    if extra and not q.keywords:
        q.keywords = extra
    q.parsed_by = "rules+llm"
    return q
