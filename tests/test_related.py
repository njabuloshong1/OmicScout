"""Related-papers graph, key points and AI settings, all offline."""
import json

import pytest

from omicscout import http, keypoints, llm, related
from omicscout.papers import Paper

BASE = "https://openalex.org/"


def _w(i, refs, year=2020, cites=10, title=None, abstract=None):
    d = {"id": BASE + i, "doi": f"https://doi.org/10.1/{i.lower()}", "title": title or f"Paper {i}",
         "publication_year": year, "cited_by_count": cites, "referenced_works": [BASE + r for r in refs],
         "authorships": [{"author": {"display_name": f"Author {i}"}}], "primary_location": {"source": {"display_name": "J"}}}
    if abstract:
        d["abstract_inverted_index"] = {w: [k] for k, w in enumerate(abstract.split())}
    return d


# Seed S cites R1-R4. Papers C1-C4 cite S, and three of them also cite X (strong co-citation).
# K1/K2 cite most of S's references (strong coupling). Y is cited by every graph paper (prior work).
WORKS = {w["id"].rsplit("/", 1)[1]: w for w in [
    _w("S", ["R1", "R2", "R3", "R4", "Y"], cites=4, title="Spatial atlas of lung cancer"),
    _w("R1", ["Y"]), _w("R2", ["Y"]), _w("R3", []), _w("R4", []),
    _w("Y", [], year=2010, cites=900, title="Classic method"),
    _w("X", ["R1", "Y"], cites=5, title="Co-cited partner"),
    _w("C1", ["S", "X", "Y"], year=2023), _w("C2", ["S", "X", "Y"], year=2024), _w("C3", ["S", "X"], year=2024),
    _w("C4", ["S", "Z"], year=2025),
    _w("Z", ["Y"], cites=3000, title="Very popular unrelated"),
    _w("K1", ["R1", "R2", "R3", "Y"], year=2022, title="Coupled one"),
    _w("K2", ["R1", "R2", "R4", "Y"], year=2021, title="Coupled two"),
    _w("D1", ["X", "K1", "K2", "S"], year=2026, title="Newer review"),
]}


def fake_get_json(url, params=None, **kw):
    params = params or {}
    tail = url.rsplit("/works", 1)[1]
    if tail.startswith("/doi:"):
        return WORKS["S"]
    if tail.startswith("/W") or (tail.startswith("/") and tail[1:] in WORKS):
        return WORKS[tail[1:]]
    f = params.get("filter", "")
    if f.startswith("cites:"):
        targets = set(f[6:].split("|"))
        hits = [w for w in WORKS.values() if targets & {r.rsplit("/", 1)[1] for r in w["referenced_works"]}]
        return {"results": sorted(hits, key=lambda w: -w["cited_by_count"])}
    if f.startswith("openalex_id:"):
        return {"results": [WORKS[i] for i in f[12:].split("|") if i in WORKS]}
    if params.get("search"):
        return {"results": [WORKS["S"]]}
    raise AssertionError(url)


@pytest.fixture
def fake_openalex(monkeypatch):
    monkeypatch.setattr(http, "get_json", fake_get_json)


def test_graph_ranks_cocited_and_coupled_papers(fake_openalex):
    g = related.build("10.1/s", n=6)
    ids = [n["openalex_id"] for n in g["nodes"]]
    assert ids[0] == "S" and g["nodes"][0]["seed"]
    top = ids[1:4]
    assert "X" in top and ("K1" in top or "K2" in top)
    # a hugely cited paper co-cited only once is not ranked above the real partner
    assert ids.index("X") < (ids.index("Z") if "Z" in ids else 99)
    assert all(e["w"] > 0 for e in g["edges"]) and g["edges"]
    assert any(p["openalex_id"] == "Y" for p in g["prior"])
    assert any(p["openalex_id"] == "D1" for p in g["derivative"])
    assert related.papers_of(g)[0].title == "Spatial atlas of lung cancer"


def test_resolve_accepts_ids_and_titles(fake_openalex):
    assert related.resolve("https://doi.org/10.1/s")["title"].startswith("Spatial")
    assert related.resolve("lung cancer atlas")["title"].startswith("Spatial")


STRUCTURED = ("Background: Tumors are complex. Methods: We profiled 12 samples with Xenium. "
              "Results: We identified 9 cell types and a fibroblast niche linked to survival. "
              "Conclusions: Spatial context predicts outcome.")
PLAIN = ("Lung cancer is a leading cause of death. Spatial methods are new. "
         "Here we present an atlas of 1.2 million cells from 40 patients profiled with Xenium. "
         "We found that CAF niches correlate with immune exclusion. "
         "Together, our results show that spatial context predicts response to therapy.")


def test_keypoints_structured_and_extractive():
    k = keypoints.key_points(Paper(title="An atlas", abstract=STRUCTURED))
    assert k["method"] == "structured" and set(k["sections"]) == {"Background", "Methods", "Results", "Conclusions"}
    assert k["points"][0].startswith("Results:")
    k = keypoints.key_points(Paper(title="A spatial atlas of lung cancer", abstract=PLAIN))
    assert k["method"] == "extractive" and len(k["points"]) == 3
    assert "Lung cancer is a leading cause of death." not in k["points"]
    assert any("Xenium" == t for t in k["tags"])
    assert keypoints.key_points(Paper(title="x"))["method"] == "none"


def test_llm_settings_free_and_paid(tmp_path, monkeypatch):
    for v in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OMICSCOUT_LLM_PROVIDER", "OMICSCOUT_LLM_BASE_URL",
              "OMICSCOUT_LLM_API_KEY", "OMICSCOUT_LLM_MODEL"):
        monkeypatch.delenv(v, raising=False)
    llm.set_home(tmp_path)
    assert not llm.enabled()
    llm.save_settings("ollama")
    assert llm.enabled() and llm.settings()["base_url"] == "http://localhost:11434/v1"
    llm.save_settings("openai")
    assert not llm.enabled()  # paid needs a key
    pub = llm.save_settings("openai", api_key="sk-test-123456789")
    assert llm.enabled() and pub["settings"]["key_hint"] == "…6789" and "api_key" not in pub["settings"]
    llm.save_settings("openai", model="gpt-x")  # key kept when not re-entered
    assert llm.settings()["api_key"] == "sk-test-123456789"
    llm.save_settings("groq")  # switching provider drops the other provider's key
    assert llm.settings()["api_key"] == "" and not llm.enabled()
    with pytest.raises(ValueError):
        llm.save_settings("nope")

    sent = {}

    def fake_post(url, payload, headers=None, **kw):
        sent.update(url=url, payload=payload, headers=headers)
        if "anthropic" in url:
            return {"content": [{"text": json.dumps({"one_sentence": "Found X.", "key_points": ["a", "b"]})}]}
        return {"choices": [{"message": {"content": '{"one_sentence": "Found X.", "key_points": ["a"]}'}}]}

    monkeypatch.setattr(http, "post_json", fake_post)
    llm.save_settings("groq", api_key="gsk_abcdefghij")
    s = llm.summarize(Paper(title="T", abstract="Abstract text."), use_fulltext=False)
    assert sent["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer gsk_abcdefghij"
    assert s["one_sentence"] == "Found X." and s["provider"] == "groq"
    llm.save_settings("anthropic", api_key="sk-ant-0123456789")
    s = llm.summarize(Paper(title="T", abstract="Abstract text."), use_fulltext=False)
    assert sent["url"].endswith("/v1/messages") and sent["headers"]["x-api-key"] == "sk-ant-0123456789"
    assert s["key_points"] == ["a", "b"]


def test_settings_api_and_cross_site_block(tmp_path, monkeypatch):
    import threading
    import urllib.request
    from omicscout.web.server import make_server
    monkeypatch.delenv("OMICSCOUT_LLM_PROVIDER", raising=False)
    httpd, app = make_server(port=0, home=tmp_path)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        body = json.dumps({"provider": "ollama"}).encode()
        r = urllib.request.urlopen(urllib.request.Request(base + "/api/llm/settings", data=body, method="POST"))
        assert json.loads(r.read())["settings"]["provider"] == "ollama"
        bad = urllib.request.Request(base + "/api/llm/settings", data=body, method="POST",
                                     headers={"Origin": "https://evil.example"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(bad)
        assert e.value.code == 403
        app.catalog.save_paper(Paper(title="A spatial atlas of lung cancer", doi="10.1/x", abstract=PLAIN))
        kp = json.loads(urllib.request.urlopen(base + "/api/keypoints?key=doi:10.1/x").read())
        assert kp["method"] == "extractive"
    finally:
        httpd.shutdown()


def test_llm_errors_say_what_to_do(tmp_path, monkeypatch):
    monkeypatch.delenv("OMICSCOUT_LLM_PROVIDER", raising=False)
    llm.set_home(tmp_path)

    def refused(url, **kw):
        raise http.HttpError(url, None, "Network error: connection refused")

    monkeypatch.setattr(http, "get_json", refused)
    monkeypatch.setattr(http, "post_json", lambda url, payload, **kw: refused(url))
    llm.save_settings("ollama")
    with pytest.raises(RuntimeError, match="Ollama isn't running"):
        llm.list_models()
    with pytest.raises(RuntimeError, match="Ollama isn't running"):
        llm.test()

    def unauthorized(url, payload=None, **kw):
        raise http.HttpError(url, 401, "HTTP error")

    monkeypatch.setattr(http, "post_json", unauthorized)
    llm.save_settings("groq", api_key="gsk_wrong_key_123")
    with pytest.raises(RuntimeError, match="rejected the API key"):
        llm.test()


def test_storage_folders(tmp_path, monkeypatch):
    from omicscout import storage
    from omicscout.catalog import Catalog
    monkeypatch.delenv("OMICSCOUT_DATA_DIR", raising=False)
    monkeypatch.delenv("OMICSCOUT_PAPERS_DIR", raising=False)
    home = tmp_path / "home"
    cat = Catalog(home)
    assert cat.data_dir == home / "data"
    llm.set_home(home)
    llm.save_settings("groq", api_key="gsk_keepme_12345")
    storage.save(home, str(tmp_path / "E" / "omics data"), "")
    assert cat.data_dir == (tmp_path / "E" / "omics data").resolve() and cat.papers_dir == home / "papers"
    assert llm.settings()["api_key"] == "gsk_keepme_12345"  # other settings survive
    llm.save_settings("groq", model="other")
    assert cat.data_dir == (tmp_path / "E" / "omics data").resolve()  # and the folders survive AI changes
    storage.save(home)
    assert cat.data_dir == home / "data"
    blocker = tmp_path / "file.txt"
    blocker.write_text("x")
    with pytest.raises(ValueError):
        storage.save(home, str(blocker / "sub"))


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows registry")
def test_ollama_models_dir_reads_windows_setting():
    from omicscout import storage
    o = storage.ollama_models_dir()
    assert o["can_change"] and o["path"]
