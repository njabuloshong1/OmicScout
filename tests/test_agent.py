"""Ranking, inference, agent orchestration and catalog."""
from omicscout.agent import Agent
from omicscout.catalog import Catalog
from omicscout.infer import apply_text_inference, infer_from_filenames, infer_gene_count
from omicscout.models import INFERRED, REPORTED, VERIFIED, Dataset, RemoteFile
from omicscout.query import parse_query
from omicscout.rank import rank
from omicscout.sources.base import Source


def ds(title, desc="", source="Zenodo", acc="1", files=None, **meta):
    d = Dataset(source=source, accession=acc, title=title, url="u", description=desc,
                files=files or [RemoteFile("a.h5", "http://x/a.h5", 10)], files_listed=True)
    apply_text_inference(d)
    for k, (v, st) in meta.items():
        d.set(k, v, st)
    return d


def test_gene_count_inference():
    assert infer_gene_count("a 5,000-gene panel") == 5000
    assert infer_gene_count("CosMx 960-plex") == 960
    assert infer_gene_count("Xenium Prime 5K") == 5000
    assert infer_gene_count("we sampled 3 patients") is None


def test_evidence_never_downgraded():
    d = ds("Xenium lung")
    d.set("n_genes", 377, VERIFIED)
    d.set("n_genes", 5000, INFERRED)
    assert d.get("n_genes") == 377 and d.status("n_genes") == VERIFIED


def test_ranking_prefers_matches_and_explains():
    q = parse_query("human lung cancer Xenium with at least 1000 genes")
    good = ds("Xenium Prime 5K human lung adenocarcinoma", acc="good")
    small = ds("Xenium human lung cancer", acc="small", n_genes=(377, VERIFIED))
    wrong = ds("MERSCOPE mouse brain atlas", acc="wrong")
    ranked = rank([wrong, small, good], q)
    assert [d.accession for d in ranked] == ["good", "small", "wrong"]
    assert any("5,000 genes" in r for r in ranked[0].reasons)
    assert any("only 377 genes" in r for r in ranked[1].reasons)


def test_reported_species_mismatch_penalized():
    q = parse_query("human Xenium")
    mouse = ds("Xenium brain", acc="m", species=(["Mus musculus"], REPORTED))
    human = ds("Xenium brain", acc="h", species=(["Homo sapiens"], REPORTED))
    assert rank([mouse, human], q)[0].accession == "h"


def test_title_vs_files_warning():
    d = ds("Xenium data (RA synovium)", files=[RemoteFile("RA_VisiumHD.tar.gz", "u", 1)])
    infer_from_filenames(d)
    assert d.get("platform_from_files") == ["Visium HD"]
    assert any("file names look like Visium HD" in w for w in d.warnings)


class FakeSource(Source):
    def __init__(self, name, results, fail=False):
        self.name, self._results, self._fail = name, results, fail

    def search(self, query, limit=20):
        if self._fail:
            raise RuntimeError("boom")
        return self._results


def test_agent_dedupes_survives_failures_and_catalogs(tmp_path):
    a = Dataset("A", "1", "Xenium human lung cancer", "u", doi="10.1/x", files_listed=True)
    b = Dataset("B", "2", "Same record elsewhere", "u", doi="10.1/X", files_listed=True)
    c = Dataset("A", "3", "Mentions GSE111 in text", "u", description="reanalysis of GSE111", files_listed=True)
    g = Dataset("GEO", "GSE111", "Original", "u", files_listed=True)
    cat = Catalog(tmp_path)
    agent = Agent(sources=["zenodo"], catalog=cat, use_llm=False)
    agent.sources = [FakeSource("A", [a, c]), FakeSource("B", [b]), FakeSource("GEO", [g]), FakeSource("C", [], fail=True)]
    res = agent.search("human lung cancer Xenium", list_files=False)
    uids = [d.uid for d in res.datasets]
    assert len(uids) == 3 and ("A:1" in uids) != ("B:2" in uids)  # same DOI collapsed to one
    assert res.errors == {"C": "boom"}
    assert any("GSE111" in w for d in res.datasets for w in d.warnings)
    assert {r["uid"] for r in cat.list()} == set(uids)
    assert cat.get("GSE111").title == "Original"


def test_catalog_keeps_verified_on_research(tmp_path):
    cat = Catalog(tmp_path)
    d = Dataset("GEO", "GSE1", "t", "u")
    d.set("n_genes", 480, VERIFIED)
    cat.save(d)
    again = Dataset("GEO", "GSE1", "t", "u")
    again.set("n_genes", 5000, INFERRED)
    cat.save(again)
    assert cat.get("GEO:GSE1").get("n_genes") == 480


def test_search_uses_previously_verified_facts(tmp_path):
    cat = Catalog(tmp_path)
    old = Dataset("A", "1", "Xenium human lung cancer 5,000-gene panel", "u", files_listed=True)
    old.set("n_genes", 377, VERIFIED)
    cat.save(old)
    agent = Agent(sources=["zenodo"], catalog=cat, use_llm=False)
    agent.sources = [FakeSource("A", [Dataset("A", "1", "Xenium human lung cancer 5,000-gene panel", "u", files_listed=True)])]
    [d] = agent.search("human lung cancer Xenium with at least 1000 genes", list_files=False).datasets
    assert d.get("n_genes") == 377 and any("only 377 genes" in r for r in d.reasons)


def test_weak_free_text_matches_hidden(tmp_path):
    def mk(source, acc, title):
        d = Dataset(source, acc, title, "u", files_listed=True)
        return d
    jelly = mk("BioStudies", "E-MTAB-1", "Parasitic infection in human-associated jellyfish")
    emphysema = mk("Zenodo", "2", "Emphysema and lung cancer risk in human cohorts")
    xen = mk("Zenodo", "3", "Xenium spatial map of human lung cancer")
    spatial_no_platform = mk("Figshare", "4", "Spatial transcriptomics of human lung adenocarcinoma")
    geo = mk("GEO", "GSE9", "Human lung cancer cohort")  # GEO's own query already required the platform
    agent = Agent(sources=["zenodo"], catalog=Catalog(tmp_path), use_llm=False)
    agent.sources = [FakeSource("BioStudies", [jelly]), FakeSource("Zenodo", [emphysema, xen]),
                     FakeSource("Figshare", [spatial_no_platform]), FakeSource("GEO", [geo])]
    res = agent.search("human lung cancer Xenium", list_files=False)
    kept = {d.accession for d in res.datasets}
    assert kept == {"3", "4", "GSE9"} and res.hidden == 2
    assert len(agent.search("human lung cancer Xenium", list_files=False, show_all=True).datasets) == 5


def test_old_home_folder_is_moved(tmp_path, monkeypatch):
    from omicscout import catalog
    monkeypatch.delenv("OMICSCOUT_HOME", raising=False)
    monkeypatch.delenv("SDA_HOME", raising=False)
    monkeypatch.setattr(catalog.Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / ".spatial-data-agent" / "data").mkdir(parents=True)
    (tmp_path / ".spatial-data-agent" / "catalog.db").write_text("x")
    assert catalog.default_home() == tmp_path / ".omicscout"
    assert (tmp_path / ".omicscout" / "catalog.db").exists() and not (tmp_path / ".spatial-data-agent").exists()
