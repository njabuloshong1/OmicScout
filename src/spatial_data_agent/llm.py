"""Optional LLM query refinement. The agent works fully without it.

Set one of these to enable it:

* ``ANTHROPIC_API_KEY`` - uses Anthropic's Messages API (model: ``SDA_LLM_MODEL``,
  default ``claude-haiku-4-5``).
* ``OPENAI_API_KEY`` or ``SDA_LLM_BASE_URL`` - any OpenAI-compatible chat API,
  including a local Ollama server (``SDA_LLM_BASE_URL=http://localhost:11434/v1``).

The LLM only *interprets the request*. Its output is validated against the
controlled vocabularies, and searching, downloading and analysis stay
deterministic, so results are reproducible.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Optional

from . import http, vocab
from .query import Query, parse_query

PROMPT = """You convert requests for public spatial transcriptomics datasets into JSON.
Return only a JSON object with these keys:
platforms (list, from: {platforms}), species (one of: {species}, or null),
tissues (list, from: {tissues}), diseases (list, from: {diseases}),
min_genes (int or null), min_cells (int or null), require_annotations (bool),
require_reference (bool), preservation ("FFPE", "fresh frozen" or null),
keywords (list of other important search words, at most 4).
Request: {text}"""


def enabled() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENAI_API_KEY")
                or os.environ.get("SDA_LLM_BASE_URL"))


def _call(prompt: str) -> str:
    model = os.environ.get("SDA_LLM_MODEL")
    if os.environ.get("ANTHROPIC_API_KEY"):
        data = http.post_json(
            "https://api.anthropic.com/v1/messages",
            {"model": model or "claude-haiku-4-5", "max_tokens": 600,
             "messages": [{"role": "user", "content": prompt}]},
            headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
            timeout=60,
        )
        return "".join(b.get("text", "") for b in data.get("content", []))
    base = (os.environ.get("SDA_LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    headers = {}
    if os.environ.get("OPENAI_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["OPENAI_API_KEY"]
    data = http.post_json(
        f"{base}/chat/completions",
        {"model": model or "gpt-4o-mini", "messages": [{"role": "user", "content": prompt}], "temperature": 0},
        headers=headers, timeout=60,
    )
    return data["choices"][0]["message"]["content"]


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def refine(text: str, modality: Optional[str] = None) -> Query:
    """Rule-based parse, then let an LLM fill gaps. Falls back silently."""
    q = parse_query(text, modality)
    if not enabled():
        return q
    prompt = PROMPT.format(
        platforms=", ".join(vocab.PLATFORMS), species=", ".join(vocab.SPECIES),
        tissues=", ".join(vocab.TISSUES), diseases=", ".join(vocab.DISEASES), text=text,
    )
    try:
        data = _extract_json(_call(prompt))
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
