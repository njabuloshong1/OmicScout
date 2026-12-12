"""Related-papers graph, in the spirit of Connected Papers. No AI involved.

Two papers are similar when other papers cite them together (co-citation) and
when they cite the same earlier work (bibliographic coupling). Both are
computed from OpenAlex citation data:

1. the starting paper and its reference list,
2. the most-cited papers that cite it (for co-citation),
3. papers that cite its references (for bibliographic coupling),
4. full details for the most similar candidates.

That is about five requests, so a graph takes seconds rather than minutes.
Also returned: *prior works* (older papers the graph keeps citing) and
*derivative works* (newer papers that cite much of the graph).
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Dict, List, Optional

from . import http
from .config import env
from .papers import OPENALEX, Paper, _openalex_paper

LITE = "id,doi,title,display_name,publication_year,cited_by_count,referenced_works,authorships,primary_location"
FULL = LITE + ",ids,open_access,best_oa_location,locations,abstract_inverted_index"
POOL_SIZE = 200
OR_LIMIT = 100  # OpenAlex accepts up to 100 values in one OR filter


def short_id(work_id: str) -> str:
    return (work_id or "").rstrip("/").rsplit("/", 1)[-1]


def _params(**kw) -> dict:
    p = {"mailto": env("EMAIL")}
    p.update(kw)
    return p


def resolve(identifier: str) -> Optional[dict]:
    """OpenAlex work for a DOI, PMID, OpenAlex id, OmicScout paper key or title words."""
    ident = identifier.strip()
    ident = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", ident, flags=re.IGNORECASE)
    if re.fullmatch(r"(https?://openalex\.org/)?W\d+", ident, flags=re.IGNORECASE):
        return http.get_json(f"{OPENALEX}/{short_id(ident).upper()}", params=_params(select=FULL))
    if re.match(r"10\.\d{4,9}/\S+", ident):
        return http.get_json(f"{OPENALEX}/doi:{ident}", params=_params(select=FULL))
    m = re.fullmatch(r"(?:pmid:)?(\d{5,9})", ident, flags=re.IGNORECASE)
    if m:
        return http.get_json(f"{OPENALEX}/pmid:{m.group(1)}", params=_params(select=FULL))
    if ident.lower().startswith("title:"):
        ident = ident[6:].replace("-", " ")
    data = http.get_json(OPENALEX, params=_params(search=ident, **{"per-page": 1}, select=FULL))
    results = data.get("results") or []
    return results[0] if results else None


def _list(filter_: str, per_page: int = POOL_SIZE, sort: Optional[str] = "cited_by_count:desc",
          select: str = LITE) -> List[dict]:
    kw = {"filter": filter_, "per-page": per_page, "select": select}
    if sort:
        kw["sort"] = sort
    return http.get_json(OPENALEX, params=_params(**kw)).get("results") or []


def _by_ids(ids: List[str], select: str = FULL) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for i in range(0, len(ids), OR_LIMIT):
        chunk = ids[i:i + OR_LIMIT]
        for w in _list("openalex_id:" + "|".join(chunk), per_page=len(chunk), sort=None, select=select):
            out[short_id(w["id"])] = w
    return out


def _refs(w: dict) -> set:
    return {short_id(r) for r in w.get("referenced_works") or []}


def _cosine(shared: float, a: float, b: float) -> float:
    return shared / math.sqrt(a * b) if a > 0 and b > 0 else 0.0


def _node(w: dict, **extra) -> dict:
    p = _openalex_paper(w)
    d = p.to_dict()
    d["openalex_id"] = short_id(w.get("id", ""))
    d.update(extra)
    return d


def build(identifier: str, n: int = 30, log=lambda m: None) -> dict:
    """Build the graph around one paper. Raises LookupError if it can't be found."""
    seed = resolve(identifier)
    if not seed:
        raise LookupError(f"No paper found for {identifier!r}")
    sid = short_id(seed["id"])
    seed_refs = _refs(seed)
    seed_cites = max(seed.get("cited_by_count") or 0, 1)
    log(f"Starting paper: {seed.get('title')} ({len(seed_refs)} references, cited {seed_cites}×)")

    citing = _list(f"cites:{sid}")
    log(f"Read {len(citing)} papers that cite it")
    coupling: List[dict] = []
    if seed_refs:
        coupling = _list("cites:" + "|".join(sorted(seed_refs)[:OR_LIMIT]))
        log(f"Read {len(coupling)} papers that cite its references")

    pool = {short_id(w["id"]): w for w in citing + coupling}
    pool.pop(sid, None)
    cocit = Counter(r for c in citing for r in _refs(c))
    cocit.pop(sid, None)

    def coupling_cos(refs: set) -> float:
        return _cosine(len(refs & seed_refs), len(seed_refs), len(refs))

    # First pass: cheap score from what is already known, to choose whose details to fetch.
    prelim: Dict[str, float] = {}
    for x in set(cocit) | set(pool):
        if x == sid:
            continue
        score = cocit[x] / max(len(citing), 1)
        if x in pool:
            score += coupling_cos(_refs(pool[x]))
        prelim[x] = score
    shortlist = [x for x, s in sorted(prelim.items(), key=lambda kv: -kv[1]) if s > 0][: max(n * 3, 60)]
    details = _by_ids(shortlist)
    log(f"Compared {len(prelim)} candidates; fetched details for {len(details)}")

    # Final similarity: co-citation cosine (scaled from the sample of citing papers) + coupling cosine.
    sims: Dict[str, Dict[str, float]] = {}
    for x, w in details.items():
        x_cites = max(w.get("cited_by_count") or 0, 1)
        co = min(1.0, cocit[x] / max(len(citing), 1) * math.sqrt(seed_cites / x_cites)) if citing else 0.0
        cp = coupling_cos(_refs(w))
        if co + cp > 0:
            sims[x] = {"cocitation": round(co, 4), "coupling": round(cp, 4), "similarity": round(co + cp, 4)}
    chosen = sorted(sims, key=lambda x: -sims[x]["similarity"])[:n]

    nodes = [_node(seed, seed=True, similarity=1.0)]
    nodes += [_node(details[x], seed=False, **sims[x]) for x in chosen]

    # Edges between every pair of graph papers, by the same two measures.
    ids = [sid] + chosen
    works = {sid: seed, **{x: details[x] for x in chosen}}
    refs = {x: _refs(works[x]) for x in ids}
    citers = {x: {p for p, w in pool.items() if x in _refs(w)} for x in ids}
    citers[sid] |= {short_id(c["id"]) for c in citing}
    edges = []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            cp = _cosine(len(refs[a] & refs[b]), len(refs[a]), len(refs[b]))
            co = _cosine(len(citers[a] & citers[b]), len(citers[a]), len(citers[b]))
            if a == sid:
                w_ = sims[b]["similarity"]
            elif b == sid:
                w_ = sims[a]["similarity"]
            else:
                w_ = cp + co
            if w_ > 0:
                edges.append({"a": a, "b": b, "w": round(w_, 4)})
    edges = _prune(edges, ids)

    # Prior works: what the graph papers keep citing. Derivative works: what keeps citing the graph.
    in_graph = set(ids)
    prior_counts = Counter(r for x in ids for r in refs[x] if r not in in_graph)
    prior_ids = [r for r, c in prior_counts.most_common(15) if c >= 2]
    prior_details = _by_ids(prior_ids, select=LITE) if prior_ids else {}
    prior = [_node(prior_details[r], graph_citations=prior_counts[r]) for r in prior_ids if r in prior_details]

    deriv_counts = {x: len(_refs(w) & in_graph) for x, w in pool.items() if x not in in_graph}
    deriv_ids = sorted((x for x, c in deriv_counts.items() if c >= 2),
                       key=lambda x: (-deriv_counts[x], -(pool[x].get("publication_year") or 0)))[:15]
    derivative = [_node(pool[x], graph_citations=deriv_counts[x]) for x in deriv_ids]

    return {"seed": sid, "nodes": nodes, "edges": edges, "prior": prior, "derivative": derivative,
            "stats": {"citing_sampled": len(citing), "citing_total": seed.get("cited_by_count") or 0,
                      "references": len(seed_refs), "candidates": len(prelim)}}


def _prune(edges: List[dict], ids: List[str], per_node: int = 5) -> List[dict]:
    """Keep each paper's strongest links so the picture stays readable."""
    keep = set()
    for x in ids:
        mine = sorted((e for e in edges if x in (e["a"], e["b"])), key=lambda e: -e["w"])[:per_node]
        keep.update((e["a"], e["b"]) for e in mine)
    return [e for e in edges if (e["a"], e["b"]) in keep]


def papers_of(graph: dict) -> List[Paper]:
    """All papers in a graph result, for saving to the catalog."""
    out = []
    for group in ("nodes", "prior", "derivative"):
        out += [Paper.from_dict(d) for d in graph.get(group, [])]
    return out
