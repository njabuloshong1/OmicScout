"""Optional live checks against real repositories: pytest -m live"""
import pytest

from omicscout.query import parse_query
from omicscout.sources import get_sources

pytestmark = pytest.mark.live


@pytest.mark.parametrize("name", ["zenodo", "geo", "figshare", "biostudies", "dryad"])
def test_repository_answers(name):
    [src] = get_sources([name])
    results = src.search(parse_query("Xenium"), limit=3)
    assert isinstance(results, list)
    if results:
        assert results[0].title and results[0].url.startswith("http")


def test_cellxgene_live():
    [src] = get_sources(["cellxgene"])
    hits = src.search(parse_query("human lung scRNA-seq reference"), limit=3)
    assert hits and hits[0].files and hits[0].get("annotations")


@pytest.mark.parametrize("source", ["europepmc", "openalex", "crossref"])
def test_papers_live(source):
    from omicscout import papers
    res = papers.search("Xenium cell type annotation", limit=5, sources=(source,))
    if any(code in str(res.errors) for code in ("(502)", "(503)", "(504)")):
        pytest.skip(f"{source} is temporarily unavailable: {res.errors}")
    assert res.papers and not res.errors, res.errors


def test_st_atlas_live():
    [src] = get_sources(["atlas"])
    hits = src.search(parse_query("human lung Xenium"), limit=5)
    assert hits and hits[0].get("platform")


def test_author_search_live():
    from omicscout import papers
    res = papers.search("", author="Shongwe", limit=10, sources=("openalex", "crossref"))
    assert res.papers, res.errors


def test_10x_live():
    [src] = get_sources(["10x"])
    hits = src.search(parse_query("human lung Xenium"), limit=5)
    assert hits, "10x search returned nothing"
    if hits[0].download == "manual":
        pytest.skip("10x Genomics refuses automated search from this network; the agent shows a link instead")
    src.list_files(hits[0])
    assert hits[0].files, hits[0].warnings


def test_geo_accession_lookup_live(tmp_path):
    from omicscout.agent import Agent
    from omicscout.catalog import Catalog
    res = Agent(catalog=Catalog(tmp_path), use_llm=False).search("GSE240078")
    assert [d.accession for d in res.datasets] == ["GSE240078"], res.errors
    assert res.datasets[0].files


@pytest.mark.parametrize("name", ["gdc", "cbioportal"])
def test_cancer_genomics_live(name):
    [src] = get_sources([name])
    hits = src.search(parse_query("TCGA lung adenocarcinoma mutations"), limit=3)
    assert hits
    if name == "gdc":
        src.list_files(hits[0])
        assert hits[0].files


def test_related_graph_live():
    from omicscout import related
    g = related.build("10.1038/s41467-023-43458-x", n=15)
    assert g["nodes"][0]["seed"] and len(g["nodes"]) > 5
    titles = " ".join(n["title"].lower() for n in g["nodes"][1:])
    assert "spatial" in titles
    assert g["edges"] and g["prior"]
