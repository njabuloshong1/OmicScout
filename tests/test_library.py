"""Reading list and citations, offline."""
import json
import threading
import urllib.request

import pytest

from omicscout import cite, http
from omicscout.catalog import Catalog
from omicscout.papers import Paper

CROSSREF = {"message": {"volume": "14", "issue": "1", "article-number": "8353", "container-title": ["Nature Communications"],
                        "author": [{"family": "Janesick", "given": "Amanda"}, {"family": "Shelansky", "given": "Robert"},
                                   {"family": "Gottscho", "given": "Andrew D."}],
                        "published": {"date-parts": [[2023, 12, 19]]}, "type": "journal-article"}}


def paper(**kw):
    d = dict(title="High resolution mapping of the tumor microenvironment.", year=2023,
             authors=["Amanda Janesick", "Robert Shelansky", "Andrew D. Gottscho"], journal="Nature Communications",
             doi="10.1038/s41467-023-43458-x")
    d.update(kw)
    return Paper(**d)


@pytest.fixture
def fake_crossref(monkeypatch):
    calls = []

    def get_json(url, **kw):
        calls.append(url)
        return CROSSREF

    monkeypatch.setattr(http, "get_json", get_json)
    return calls


def test_styles(fake_crossref):
    p = cite.enrich(paper())
    assert p.volume == "14" and p.pages == "8353" and p.enriched
    cite.enrich(p)
    assert len(fake_crossref) == 1  # details fetched once
    apa = cite.reference_list([p], "apa")[0]
    assert apa["text"].startswith("Janesick, A., Shelansky, R., & Gottscho, A. D. (2023). High resolution mapping")
    assert "<i>Nature Communications</i>, <i>14</i>(1), 8353." in apa["html"]
    assert apa["text"].endswith("https://doi.org/10.1038/s41467-023-43458-x")
    assert cite.reference_list([p], "vancouver")[0]["text"].startswith("1. Janesick A, Shelansky R, Gottscho AD. High")
    assert "2023;14(1):8353. doi:10.1038" in cite.reference_list([p], "vancouver")[0]["text"]
    ieee = cite.reference_list([p], "ieee")[0]["text"]
    assert ieee.startswith('[1] A. Janesick, R. Shelansky, and A. D. Gottscho, "High resolution')
    assert "vol. 14, no. 1, Art. no. 8353, 2023" in ieee
    assert "<b>14</b>, 8353 (2023)." in cite.reference_list([p], "nature")[0]["html"]
    assert cite.in_text(p, "apa") == "(Janesick et al., 2023)"
    many = paper(authors=[f"Person{i} A" for i in range(8)], author_parts=[], enriched=True)
    assert "et al." in cite.reference_list([many], "vancouver")[0]["text"]


def test_apa_sorted_numbered_in_order(fake_crossref):
    a = paper(title="Zebra study", author_parts=[["Zulu", "Z"]], enriched=True, doi="10.1/z")
    b = paper(title="Alpha study", author_parts=[["Adams", "A"]], enriched=True, doi="10.1/a")
    assert [r["key"] for r in cite.reference_list([a, b], "apa")] == [b.key, a.key]
    assert [r["key"] for r in cite.reference_list([a, b], "ieee")] == [a.key, b.key]


def test_bibtex_and_ris(fake_crossref):
    p = cite.enrich(paper())
    q = paper(doi="10.1/other", title="Another mapping study", author_parts=[["Janesick", "Amanda"]], enriched=True)
    bib = cite.bibtex([p, q])
    assert "@article{janesick2023high," in bib and "@article{janesick2023another," in bib
    assert "author = {Janesick, Amanda and Shelansky, Robert and Gottscho, Andrew D.}" in bib
    assert "volume = {14}" in bib
    twin = cite.bibtex([p, paper(doi="10.1/twin", author_parts=p.author_parts, enriched=True)])
    assert "janesick2023higha" in twin  # duplicate keys made unique
    ris = cite.ris([p])
    assert "AU  - Janesick, Amanda" in ris and "VL  - 14" in ris and "DO  - 10.1038/s41467-023-43458-x" in ris


def test_reading_list(tmp_path):
    cat = Catalog(tmp_path)
    p = paper()
    cat.save_paper(p)
    st = cat.mark(p.key, status="to_read")
    assert st["status"] == "to_read" and st["in_library"]
    cat.mark(p.key, cite=True, project="Thesis", note="Use in chapter 2")
    cat.mark(p.key, status="read")
    rows = cat.library()
    assert len(rows) == 1 and rows[0]["lib"] == {**rows[0]["lib"], "status": "read", "cite": True, "project": "Thesis"}
    assert cat.library(status="to_read") == [] and len(cat.library(cite=True, project="Thesis")) == 1
    assert len(cat.library(text="chapter 2")) == 1 and cat.projects() == ["Thesis"]
    assert cat.library_state([p.key, "doi:none"])[p.key]["cite"] is True
    cat.mark(p.key, status="", cite=False, note="")
    assert cat.library() == []
    with pytest.raises(ValueError):
        cat.mark(p.key, status="maybe")


def test_library_api(tmp_path, fake_crossref):
    from omicscout.web.server import make_server
    httpd, app = make_server(port=0, home=tmp_path)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST")
        return json.loads(urllib.request.urlopen(req).read())

    try:
        p = paper()
        app.catalog.save_paper(p)
        assert post("/api/library", {"key": p.key, "cite": True, "project": "Thesis"})["cite"] is True
        lib = json.loads(urllib.request.urlopen(base + "/api/library?cite=1").read())
        assert lib["papers"][0]["title"].startswith("High") and lib["projects"] == ["Thesis"]
        refs = json.loads(urllib.request.urlopen(base + "/api/cite?style=apa").read())["references"]
        assert refs[0]["text"].startswith("Janesick, A.") and refs[0]["in_text"] == "(Janesick et al., 2023)"
        r = urllib.request.urlopen(base + "/api/library/export?format=bib&cite=1&project=Thesis")
        assert "attachment" in r.headers["Content-Disposition"] and b"@article{janesick2023high" in r.read()
        txt = urllib.request.urlopen(base + "/api/library/export?format=txt&style=vancouver").read().decode()
        assert txt.startswith("1. Janesick A")
    finally:
        httpd.shutdown()
