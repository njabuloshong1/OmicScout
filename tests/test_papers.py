"""Paper search, merging, PDF download and dataset links (recorded responses + local server)."""
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from spatial_data_agent import http, papers as P
from spatial_data_agent.catalog import Catalog
from spatial_data_agent.cli import main
from spatial_data_agent.models import Dataset

EPMC = {"resultList": {"result": [
    {"id": "38000001", "source": "MED", "pmid": "38000001", "pmcid": "PMC1111111", "doi": "10.1038/S41467-024-0001",
     "title": "Benchmarking cell type annotation for Xenium.", "authorString": "Shongwe N, Huang RY.",
     "journalTitle": "Nat Commun", "pubYear": "2024", "isOpenAccess": "Y", "inPMC": "Y", "citedByCount": 12,
     "abstractText": "Data are available at GEO under <i>GSE250346</i> and Zenodo 10.5281/zenodo.13207308.",
     "fullTextUrlList": {"fullTextUrl": [{"availabilityCode": "OA", "documentStyle": "pdf", "url": "PDFURL"}]}},
    {"id": "37000002", "source": "MED", "pmid": "37000002", "doi": "10.1016/j.cell.2023.01.001",
     "title": "Paywalled paper", "authorString": "Doe J.", "journalTitle": "Cell", "pubYear": "2023",
     "isOpenAccess": "N", "citedByCount": 300}]}}
OPENALEX = {"results": [
    {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1038/s41467-024-0001", "title": "Benchmarking cell type annotation for Xenium",
     "publication_year": 2024, "cited_by_count": 15, "open_access": {"is_oa": True},
     "best_oa_location": {"pdf_url": "https://www.nature.com/articles/x.pdf"}, "authorships": [{"author": {"display_name": "N. Shongwe"}}],
     "primary_location": {"source": {"display_name": "Nature Communications"}, "landing_page_url": "https://nature.com/x"},
     "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/38000001"}},
    {"id": "https://openalex.org/W2", "doi": None, "title": "A preprint without DOI", "publication_year": 2025,
     "cited_by_count": 0, "open_access": {"is_oa": False}, "authorships": [],
     "abstract_inverted_index": {"spatial": [0], "atlas": [1]}}]}


@pytest.fixture
def fake_api(monkeypatch):
    def get_json(url, **kw):
        if "europepmc/webservices" in url:
            return EPMC
        if "openalex" in url:
            return OPENALEX
        if "annotations_api" in url:
            return [{"annotations": [{"exact": "E-MTAB-13530", "type": "Accession Numbers",
                                      "tags": [{"name": "E-MTAB-13530"}]}]}]
        raise AssertionError(url)
    monkeypatch.setattr(http, "get_json", get_json)


def test_search_merges_sources(fake_api):
    res = P.search("find papers about cell type annotation for Xenium", limit=10)
    assert res.query == "cell type annotation Xenium"
    titles = [p.title for p in res.papers]
    assert titles.count("Benchmarking cell type annotation for Xenium") == 1  # same DOI merged
    top = res.papers[0]
    assert top.doi == "10.1038/s41467-024-0001" and set(top.found_in) == {"Europe PMC", "OpenAlex"}
    assert top.accessions == {"GEO": ["GSE250346"], "Zenodo": ["10.5281/zenodo.13207308"]}
    assert "PDFURL" in top.pdf_urls and any("ptpmcrender" in u for u in top.pdf_urls)
    assert "A preprint without DOI" in titles
    assert P.search("x", sort="cited").papers[0].title == "Paywalled paper"
    assert all(p.open_access or p.pdf_urls for p in P.search("x", oa_only=True).papers)


def test_bibtex_ris_and_filename(fake_api):
    p = P.search("x").papers[0]
    bib = P.bibtex(p)
    assert bib.startswith("@article{shongwe2024benchmarking") and "doi = {10.1038/s41467-024-0001}" in bib
    assert "TI  - Benchmarking" in P.ris(p)
    assert P.pdf_filename(p) == "2024_Shongwe_Benchmarking_cell_type_annotation_for_Xenium.pdf"


def test_datasets_for_paper(fake_api):
    p = P.search("x").papers[0]
    acc = P.datasets_for_paper(p)
    assert acc["GEO"] == ["GSE250346"] and acc["ArrayExpress/BioStudies"] == ["E-MTAB-13530"]


def test_papers_for_dataset(fake_api):
    ds = Dataset("GEO", "GSE250346", "t", "u", publications=["PMID:38000001"])
    found = P.papers_for_dataset(ds)
    assert found[0].pmid == "38000001" and "linked from the dataset record" in found[0].found_in


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def test_pdf_download_skips_html(tmp_path, monkeypatch):
    root = tmp_path / "srv"
    root.mkdir()
    (root / "page.pdf").write_bytes(b"<html>login</html>")
    (root / "real.pdf").write_bytes(b"%PDF-1.7\n" + b"x" * 2000)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(root)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    monkeypatch.delenv("SDA_EMAIL", raising=False)
    p = P.Paper(title="A real paper", year=2024, authors=["Huang RY"], pdf_urls=[f"{base}/page.pdf", f"{base}/real.pdf"])
    logs = []
    path = P.download_pdf(p, tmp_path / "pdfs", log=logs.append)
    httpd.shutdown()
    assert path and path.read_bytes().startswith(b"%PDF") and any("not a PDF" in m for m in logs)
    assert P.download_pdf(P.Paper(title="none"), tmp_path / "pdfs", log=logs.append) is None


def test_catalog_and_cli(fake_api, tmp_path, capsys):
    rc = main(["--home", str(tmp_path), "papers", "Xenium annotation", "--bib", str(tmp_path / "r.bib")])
    out = capsys.readouterr().out
    assert rc == 0 and "OPEN ACCESS" in out and "GEO GSE250346" in out
    assert "@article" in (tmp_path / "r.bib").read_text()
    cat = Catalog(tmp_path)
    assert cat.get_paper("10.1038/s41467-024-0001").title.startswith("Benchmarking")
    assert len(cat.list_papers()) == 3
