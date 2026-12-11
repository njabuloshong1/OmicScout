"""Spatial Transcriptomics Data Atlas connector (recorded response, no network)."""
from spatial_data_agent import http
from spatial_data_agent.agent import Agent
from spatial_data_agent.catalog import Catalog
from spatial_data_agent.models import Dataset, RemoteFile
from spatial_data_agent.query import parse_query
from spatial_data_agent.sources import get_sources
from spatial_data_agent.sources.statlas import STAtlas, linked_uids, panel_size, to_dataset

STUDY = {
    "atlas_id": "STA-01263", "id": "MED:39003323",
    "title": "Early human fetal lung atlas reveals the temporal dynamics of epithelial cell plasticity.",
    "doi": "10.1038/s41467-024-50281-5", "pmid": "39003323", "pmcid": "PMC11246468", "journal": "Nature communications",
    "year": 2024, "preprint": False, "platforms": ["Xenium"], "main_platform": "Xenium", "resolution": "subcellular",
    "panel": "Human Lung (289) + 50 custom", "n_sections": 2, "tissue": "lung", "tissues_all": ["lung"],
    "tissue_detail": "human fetal lung GW15 and GW18 developing airways and stroma", "species": ["human"],
    "condition": "developmental", "disease_detail": None, "sample_type": "tissue_section", "sample_prep": "FFPE",
    "other_platforms": "Visium; scRNA-seq; hPSC organoids", "reused_datasets": "", "data_status": "raw",
    "confidence": "high", "notes": "Xenium outputs on GEO",
    "data_links": [{"repo": "GEO", "accession": "GSE264425", "url": "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE264425",
                    "content": "spatial_raw", "verified": True},
                   {"repo": "Zenodo", "accession": "10.5281/zenodo.123456", "url": "https://zenodo.org/records/123456",
                    "content": "scrna", "verified": False}]}
LOW = dict(STUDY, atlas_id="STA-09999", confidence="low", doi="10.1000/other", pmid="1", title="Lung cancer CosMx study", platforms=["CosMx"],
           condition="cancer", data_links=[{"repo": "figshare", "accession": "777", "url": "https://figshare.com/x/777"}])


def test_mapping():
    ds = to_dataset(STUDY)
    assert ds.source == "ST Atlas" and ds.accession == "STA-01263" and ds.url == "https://doi.org/10.1038/s41467-024-50281-5"
    assert ds.get("platform") == ["Xenium"] and ds.status("platform") == "reported"
    assert ds.get("species") == ["Homo sapiens"] and ds.get("tissue") == ["lung"] and ds.get("n_samples") == 2
    assert ds.get("n_genes") == 339 and ds.status("n_genes") == "inferred" and ds.get("preservation") == "FFPE"
    assert ds.get("scrna_reference") is True and ds.publications == ["PMID:39003323"]
    assert linked_uids(ds) == ["GEO:GSE264425", "Zenodo:123456"]
    low = to_dataset(LOW)
    assert low.status("platform") == "inferred" and low.get("disease") == ["cancer"]


def test_panel_size():
    assert panel_size("Human Lung (289) + 50 custom") == 339
    assert panel_size("Xenium Prime 5K") == 5000
    assert panel_size("whole transcriptome") is None


def test_search_params_and_local_filter(monkeypatch):
    seen = {}
    def fake(url, **kw):
        seen.update(kw["params"])
        return {"total": 2, "offset": 0, "limit": 20, "results": [STUDY, LOW]}
    monkeypatch.setattr(http, "get_json", fake)
    hits = STAtlas().search(parse_query("human lung cancer Xenium"))
    assert seen["tissue"] == "lung" and seen["species"] == "human" and seen["platform"] == "Xenium"
    assert seen["condition"] == "cancer" and seen["status"] == "raw,processed"
    assert len(hits) == 2
    seen.clear()
    STAtlas().search(parse_query("MERSCOPE mouse brain"))
    assert seen["platform"] == "MERFISH" and seen["species"] == "mouse" and seen["tissue"] == "brain"
    assert STAtlas().search(parse_query("human lung scRNA-seq reference")) == []
    assert [d.accession for d in STAtlas().search(parse_query("Xenium plasticity"))] == ["STA-01263"]
    assert get_sources(["atlas"])[0].name == "ST Atlas"


def test_files_come_from_linked_records(monkeypatch):
    from spatial_data_agent.sources import geo, zenodo
    def geo_get(self, acc):
        d = Dataset("GEO", acc, "GEO record", "u")
        d.files = [RemoteFile("GSE264425_RAW.tar", "https://x/raw.tar", 10)]
        d.files_listed = True
        return d
    monkeypatch.setattr(geo.GEO, "get", geo_get)
    monkeypatch.setattr(zenodo.Zenodo, "get", lambda self, acc: Dataset("Zenodo", acc, "z", "u", files_listed=True,
                                                                       files=[RemoteFile("ref.h5ad", "https://x/ref.h5ad", 5)]))
    ds = to_dataset(STUDY)
    STAtlas().list_files(ds)
    assert [f.name for f in ds.files] == ["GSE264425/GSE264425_RAW.tar", "123456/ref.h5ad"]
    assert ds.extra["files_from"] == ["GEO:GSE264425", "Zenodo:123456"]
    other = to_dataset(LOW)
    STAtlas().list_files(other)
    assert other.files == [] and any("figshare.com" in w for w in other.warnings)


def test_atlas_merges_into_geo_result(tmp_path):
    from test_agent import FakeSource
    geo_ds = Dataset("GEO", "GSE264425", "Fetal lung spatial", "u", files_listed=True)
    agent = Agent(sources=["zenodo"], catalog=Catalog(tmp_path), use_llm=False)
    agent.sources = [FakeSource("GEO", [geo_ds]), FakeSource("ST Atlas", [to_dataset(STUDY), to_dataset(LOW)])]
    res = agent.search("human lung Xenium", list_files=False)
    uids = [d.uid for d in res.datasets]
    assert "ST Atlas:STA-01263" not in uids and "ST Atlas:STA-09999" in uids
    g = next(d for d in res.datasets if d.uid == "GEO:GSE264425")
    assert g.get("platform") == ["Xenium"] and g.status("platform") == "reported" and g.extra["atlas_id"] == "STA-01263"
