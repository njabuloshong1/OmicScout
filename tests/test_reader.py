"""Reader: structured text from Europe PMC XML and PDFs, marks and notes."""
import json
import threading
import urllib.request
from pathlib import Path

from omicscout import http, notes, reader
from omicscout.catalog import Catalog
from omicscout.papers import Paper

XML = (Path(__file__).parent / "data" / "jats_sample.xml").read_text(encoding="utf-8")


def test_jats():
    d = reader.parse_jats(XML, "PMC10730913")
    titles = [s["title"] for s in d["sections"]]
    assert titles[:2] == ["Abstract", "Introduction"]
    assert "Data availability" in titles and "Acknowledgements" in titles
    assert "Supplementary information" not in titles and "Peer review" not in titles
    intro = d["sections"][1]["paragraphs"][0]["sentences"]
    assert intro[0]["text"].endswith("many subtypes[1,2].") and intro[1]["text"].startswith("We used e.g.")
    assert "web summary" not in json.dumps(d).lower()
    assert d["figures"][0]["caption"].startswith("Experimental design. A single")
    ids = [s["id"] for sec in d["sections"] for p in sec["paragraphs"] for s in p["sentences"]]
    assert ids == [f"s{i}" for i in range(1, len(ids) + 1)]


def test_sentences():
    out = reader.split_sentences("Cells were counted (Fig. 2b, p < 0.05). Next, the median was 1.5 genes. "
                                 "Smith et al. showed this, i.e. it works.")
    assert out == ["Cells were counted (Fig. 2b, p < 0.05).", "Next, the median was 1.5 genes.",
                   "Smith et al. showed this, i.e. it works."]


def test_pdf_text_and_line_numbers():
    body = "\n".join(f"Manuscript line {k} keeps going with more words for the test{k * 5}" for k in range(1, 25))
    pages = [f"Journal of Tests | 2026\nA title for the test paper here\nAbstract\nWe study things.\n1. Introduction\n{body}\n1",
             "Journal of Tests | 2026\n3 RCAB\n1.85 M params\n2. Results\nIt works.\nReferences\n1. Someone 2020.\n2",
             "Journal of Tests | 2026\nMore refs\n3"]
    d = reader.parse_pdf_text(pages)
    titles = [s["title"] for s in d["sections"]]
    assert titles == ["Beginning", "Abstract", "1. Introduction", "2. Results"]
    text = " ".join(s["text"] for sec in d["sections"] for p in sec["paragraphs"] for s in p["sentences"])
    assert "test5" not in text and "test10" not in text and "for the test Manuscript" in text
    assert "Someone" not in text and "Journal of Tests" not in text and d["title"] == "A title for the test paper here"


def test_marks_and_notes(tmp_path):
    cat = Catalog(tmp_path)
    m1 = cat.add_mark("doi:10.1/x", "result", ["s9"], "sec3", "Later finding.")
    cat.add_mark("doi:10.1/x", "important", ["s2", "s3"], "sec1", "Early point.", "remember")
    cat.update_mark(m1["id"], comment="check figure 3")
    ms = cat.marks("doi:10.1/x")
    assert len(ms) == 2 and cat.papers_with_marks() == {"doi:10.1/x": 2}
    doc = {"sections": [{"id": "sec1", "title": "Introduction"}, {"id": "sec3", "title": "Results"}]}
    md = notes.markdown("A paper", "Citation.", ms, doc)
    assert md.index("## Important") < md.index("## Results") and "*(Introduction)*" in md and "  - check figure 3" in md
    assert notes.docx_bytes("A paper", "Cite <i>Journal</i>", ms, doc)[:2] == b"PK"
    cat.delete_mark(m1["id"])
    assert len(cat.marks("doi:10.1/x")) == 1


def test_reader_api(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, "find_pmcid", lambda p: "PMC10730913")
    monkeypatch.setattr(http, "get_text", lambda url, **kw: XML)
    from omicscout.web.server import make_server
    httpd, app = make_server(port=0, home=tmp_path)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        app.catalog.save_paper(Paper(title="High resolution mapping", doi="10.1038/x", year=2023, authors=["A Janesick"],
                                     journal="Nat Commun", enriched=True))
        r = json.loads(urllib.request.urlopen(base + "/api/reader/doc?key=10.1038/x").read())
        assert r["key"] == "doi:10.1038/x" and r["doc"]["sections"][0]["title"] == "Abstract" and r["marks"] == []
        req = urllib.request.Request(base + "/api/marks", method="POST", data=json.dumps(
            {"paper": r["key"], "label": "cite", "sentences": ["s3"], "section": "sec2", "quote": "Breast cancer."}).encode())
        assert json.loads(urllib.request.urlopen(req).read())["label"] == "cite"
        md = urllib.request.urlopen(base + "/api/notes/export?key=doi:10.1038/x&format=md").read().decode()
        assert md.startswith("# Notes: High resolution mapping") and "## To cite" in md and "Janesick" in md
    finally:
        httpd.shutdown()
