"""Connector tests against recorded API responses (no network)."""
import pytest

from spatial_data_agent import http
from spatial_data_agent.query import parse_query
from spatial_data_agent.sources import geo as geo_mod
from spatial_data_agent.sources.biostudies import BioStudies
from spatial_data_agent.sources.dryad import Dryad
from spatial_data_agent.sources.figshare import Figshare
from spatial_data_agent.sources.geo import GEO, build_term, parse_filelist, parse_listing, suppl_url
from spatial_data_agent.sources.vendors import VendorPortals
from spatial_data_agent.sources.zenodo import Zenodo

Q = parse_query("human lung cancer Xenium with at least 1000 genes")


def test_geo_term():
    t = build_term(Q)
    assert '"Xenium"' in t and '"lung"' in t and '"Homo sapiens"[Organism]' in t and "gse[ETYP]" in t
    assert "1000" not in t  # numbers are filters, not search words


def test_geo_search_and_files(monkeypatch):
    def fake_json(url, **kw):
        if "esearch" in url:
            assert "Xenium" in kw["params"]["term"]
            return {"esearchresult": {"idlist": ["200250346"]}}
        return {"result": {"uids": ["200250346"], "200250346": {
            "accession": "GSE250346", "title": "Xenium of human lung adenocarcinoma",
            "summary": "We profiled 5,000 genes...", "taxon": "Homo sapiens", "n_samples": 4,
            "pdat": "2024/05/01", "pubmedids": ["38000000"], "gdstype": "Other",
            "ftplink": "ftp://ftp.ncbi.nlm.nih.gov/geo/series/GSE250nnn/GSE250346/"}}}
    listing = ('<a href="GSE250346_RAW.tar">GSE250346_RAW.tar</a>  2024-05-01 10:00  2.5G\n'
               '<a href="filelist.txt">filelist.txt</a>  2024-05-01 10:00  1.1K\n')
    filelist = "Archive/File\tName\tTime\tSize\tType\nArchive\tGSE250346_RAW.tar\t-\t1\tTAR\n" \
               "File\tGSM1_cell_feature_matrix.h5\t-\t1\tH5\nFile\tGSM1_cells.csv.gz\t-\t1\tCSV\n"
    monkeypatch.setattr(http, "get_json", fake_json)
    monkeypatch.setattr(http, "get_text", lambda url, **kw: filelist if url.endswith("filelist.txt") else listing)
    src = GEO()
    [ds] = src.search(Q)
    assert ds.accession == "GSE250346" and ds.get("species") == ["Homo sapiens"] and ds.status("species") == "reported"
    src.list_files(ds)
    assert ds.files[0].name == "GSE250346_RAW.tar" and ds.files[0].size == int(2.5 * 1024 ** 3)
    assert ds.get("archive_contents") == ["GSM1_cell_feature_matrix.h5", "GSM1_cells.csv.gz"]


def test_geo_helpers():
    assert suppl_url("", "GSE1234") == "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE1nnn/GSE1234/suppl/"
    assert suppl_url("", "GSE123") == "https://ftp.ncbi.nlm.nih.gov/geo/series/GSEnnn/GSE123/suppl/"
    assert parse_listing('<a href="a.h5">a.h5</a>', "https://x/")[0].size is None
    assert parse_filelist("File\tx.csv\t\t1\tCSV") == ["x.csv"]


def test_zenodo(monkeypatch):
    hit = {"id": 16995699, "doi": "10.5281/zenodo.16995699",
           "metadata": {"title": "Xenium data (RA synovium)", "description": "<p>Human synovium</p>",
                        "publication_date": "2025-08-01", "access_right": "open", "keywords": ["Xenium"]},
           "links": {"self_html": "https://zenodo.org/records/16995699"},
           "files": [{"key": "RA_VisiumHD.tar.gz", "size": 3094930834, "checksum": "md5:abc",
                      "links": {"self": "https://zenodo.org/api/records/16995699/files/RA_VisiumHD.tar.gz/content"}}]}
    monkeypatch.setattr(http, "get_json", lambda url, **kw: {"hits": {"hits": [hit]}})
    [ds] = Zenodo().search(Q)
    assert ds.description == "Human synovium" and ds.files[0].checksum == "md5:abc" and ds.files_listed


def test_figshare(monkeypatch):
    monkeypatch.setattr(http, "post_json", lambda url, payload, **kw: [
        {"id": 7, "title": "CosMx lung", "doi": "10.6084/m9.figshare.7", "url_public_html": "https://figshare.com/x/7",
         "published_date": "2023-01-02T00:00:00Z"}])
    monkeypatch.setattr(http, "get_json", lambda url, **kw: {
        "description": "<b>NSCLC</b> CosMx 960-plex", "tags": ["CosMx"],
        "files": [{"name": "exprMat_file.csv.gz", "size": 10, "download_url": "https://ndownloader.figshare.com/files/1",
                   "computed_md5": "ff"}]})
    [ds] = Figshare().search(Q)
    assert ds.published == "2023-01-02" and ds.files[0].checksum == "md5:ff" and "NSCLC" in ds.description


def test_biostudies(monkeypatch):
    def fake(url, **kw):
        if url.endswith("/search"):
            return {"hits": [{"accession": "E-MTAB-1", "title": "Xenium lung", "content": "human", "isPublic": True},
                             {"accession": "S-EPMC7551628", "title": "Jellyfish microbiome", "content": "human"}]}
        if url.endswith("/info"):
            return {"httpLink": "https://ftp.ebi.ac.uk/biostudies/fire/E-MTAB-/001/E-MTAB-1"}
        return {"section": {"files": [[{"path": "outs/cells.parquet", "size": 5, "type": "file"}]],
                            "subsections": [{"files": [{"path": "outs/cell_feature_matrix.h5", "size": 9}]}]}}
    monkeypatch.setattr(http, "get_json", fake)
    src = BioStudies()
    [ds] = src.search(Q)
    src.list_files(ds)
    assert [f.name for f in ds.files] == ["outs/cells.parquet", "outs/cell_feature_matrix.h5"]
    assert ds.files[0].url.endswith("/E-MTAB-1/Files/outs/cells.parquet")


def test_dryad(monkeypatch):
    def fake(url, **kw):
        if "search" in url:
            return {"_embedded": {"stash:datasets": [{"identifier": "doi:10.5061/dryad.x", "title": "MERFISH liver",
                                                      "abstract": "mouse", "_links": {"stash:version": {"href": "/api/v2/versions/9"}}}]}}
        return {"_embedded": {"stash:files": [{"path": "cell_by_gene.csv", "size": 3,
                                               "_links": {"stash:download": {"href": "/api/v2/files/1/download"}}}]}}
    monkeypatch.setattr(http, "get_json", fake)
    src = Dryad()
    [ds] = src.search(Q)
    src.list_files(ds)
    assert ds.doi == "10.5061/dryad.x" and ds.files[0].url == "https://datadryad.org/api/v2/files/1/download"


def test_vendor_portals_only_for_requested_platform():
    assert VendorPortals().search(Q) == []  # 10x is searched directly now
    mer = VendorPortals().search(parse_query("MERSCOPE mouse brain"))
    assert [d.accession for d in mer] == ["vizgen-data-release"] and mer[0].download == "manual"
    assert VendorPortals().search(parse_query("lung cancer")) == []
