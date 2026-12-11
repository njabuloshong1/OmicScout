"""10x Genomics connector (recorded responses) and 10x Visium download layout."""
import tarfile

import numpy as np
import pandas as pd
import scipy.sparse as sp

import synth
from spatial_data_agent import http, inspector
from spatial_data_agent.download import extract_archive
from spatial_data_agent.query import parse_query
from spatial_data_agent.sources import get_sources
from spatial_data_agent.sources.tenx import TenX, parse_file_links, to_dataset

XEN = {"slug": "xenium-human-lung-cancer-post-xenium-technote", "path": "/datasets/xenium-human-lung-cancer-post-xenium-technote",
       "title": "Post-Xenium Technical Note: Xenium v1 and Xenium Prime 5K for FFPE Human Lung Cancer",
       "body": "**Overview**\n\nXenium data for [lung](/x) adenocarcinoma using the Xenium Prime 5K panel.",
       "platformName": ["Xenium"], "productName": "Xenium In Situ Gene Expression", "chemistries": ["v1", "Xenium Prime"],
       "speciesName": "Human", "anatomicalEntities": ["Lung"], "diseaseStateNames": ["Lung Cancer"],
       "preservationMethods": ["FFPE"], "pipeline": "3.0.0", "softwareName": "Xenium Onboard Analysis", "publishedAt": "1730929438"}
CHROM = {"slug": "pbmc-10k", "title": "10k Human PBMCs, 3' v3.1", "platformName": ["Chromium Single Cell"],
         "productName": "Single Cell Gene Expression", "speciesName": "Human", "anatomicalEntities": ["Blood"],
         "diseaseStateNames": ["Healthy"], "publishedAt": "1600000000"}
MOUSE = dict(XEN, slug="mouse-brain-xenium", title="Xenium mouse brain", speciesName="Mouse", anatomicalEntities=["Brain"])
PAGE = ('<a href="https://cf.10xgenomics.com/samples/xenium/3.0.0/X/X_outs.zip">outs</a> '
        '"https://cf.10xgenomics.com/samples/xenium/3.0.0/X/X_gene_panel.json" '
        'https://cf.10xgenomics.com/samples/xenium/3.0.0/X/X_outs.zip again')


def test_mapping():
    ds = to_dataset(XEN)
    assert ds.uid == "10x Genomics:xenium-human-lung-cancer-post-xenium-technote"
    assert ds.url == "https://www.10xgenomics.com/datasets/xenium-human-lung-cancer-post-xenium-technote"
    assert ds.get("platform") == ["Xenium"] and ds.get("modality") == ["spatial"] and ds.status("platform") == "reported"
    assert ds.get("species") == ["Homo sapiens"] and ds.get("tissue") == ["lung"] and ds.get("disease") == ["cancer"]
    assert ds.get("preservation") == "FFPE" and ds.published == "2024-11-06" and "**" not in ds.description
    c = to_dataset(CHROM)
    assert c.get("platform") == ["10x Chromium"] and c.get("modality") == ["single-cell"] and c.get("disease") == ["healthy"]


def test_search_filters_and_widening(monkeypatch):
    calls = []
    def fake(url, **kw):
        calls.append(kw["params"]["search"])
        if kw["params"]["search"] == "Xenium lung":
            return {"data": {"meta": {"count": 0}, "results": []}}
        return {"data": {"meta": {"count": 3}, "results": [XEN, MOUSE, CHROM]}}
    monkeypatch.setattr(http, "get_json", fake)
    hits = TenX().search(parse_query("human lung Xenium"))
    assert calls == ["Xenium lung", "Xenium"]  # strict search widened, then filtered locally
    assert [d.accession for d in hits] == ["xenium-human-lung-cancer-post-xenium-technote"]
    sc = TenX().search(parse_query("human PBMC scRNA-seq"))
    assert [d.accession for d in sc] == ["pbmc-10k"]
    assert get_sources(["10x"])[0].name == "10x Genomics"


def test_file_links(monkeypatch):
    assert [f.name for f in parse_file_links(PAGE)] == ["X_outs.zip", "X_gene_panel.json"]
    monkeypatch.setattr(http, "get_text", lambda url, **kw: PAGE)
    ds = to_dataset(XEN)
    TenX().list_files(ds)
    assert len(ds.files) == 2 and ds.files_listed and any("xe_outs" in w for w in ds.warnings)


def test_visium_download_layout(tmp_path):
    """10x ships Visium as X_filtered_feature_bc_matrix.h5 plus X_spatial.tar.gz (spatial/... inside)."""
    root = tmp_path / "10x Genomics_visium-lung"
    work = tmp_path / "work"
    synth.visium(work)
    root.mkdir()
    (work / "filtered_feature_bc_matrix.h5").rename(root / "CytAssist_Lung_filtered_feature_bc_matrix.h5")
    tar = root / "CytAssist_Lung_spatial.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        t.add(work / "spatial", arcname="spatial")
    extract_archive(tar)
    rep = inspector.inspect_path(root)
    [s] = rep["samples"]
    assert s["platform"] == "Visium" and s["spatial_coordinates"] and s["n_cells"] == 150


def test_refusal_falls_back_to_link(monkeypatch):
    calls = []
    def refuse(url, **kw):
        calls.append(kw.get("retries"))
        raise http.HttpError(url, 429, "HTTP error")
    monkeypatch.setattr(http, "get_json", refuse)
    [d] = TenX().search(parse_query("human lung Xenium"))
    assert d.download == "manual" and d.url == "https://www.10xgenomics.com/datasets?search=Xenium+lung"
    assert "429" in d.warnings[0] and calls == [1]  # no slow retry loop on a refusal
    monkeypatch.setattr(http, "get_text", lambda url, **kw: (_ for _ in ()).throw(http.HttpError(url, 403, "x")))
    page = to_dataset(XEN)
    TenX().list_files(page)
    assert page.download == "manual" and page.files == [] and "403" in page.warnings[0]
