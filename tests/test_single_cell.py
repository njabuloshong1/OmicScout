"""Single-cell reference mode and the CELLxGENE connector (recorded response, no network)."""
import anndata as ad
import numpy as np
import pandas as pd
import scipy.sparse as sp

import synth
from spatial_data_agent import http, inspector
from spatial_data_agent.models import Dataset
from spatial_data_agent.query import parse_query
from spatial_data_agent.rank import rank
from spatial_data_agent.infer import apply_text_inference
from spatial_data_agent.sources import cellxgene
from spatial_data_agent.sources.geo import build_term
from spatial_data_agent.workflow import analyze_folder

RECORDS = [
    {"dataset_id": "aaa", "title": "Human lung cell atlas (core)", "cell_count": 584944,
     "organism": [{"label": "Homo sapiens"}], "tissue": [{"label": "lung parenchyma"}, {"label": "bronchus"}],
     "disease": [{"label": "normal"}], "assay": [{"label": "10x 3' v2"}, {"label": "Smart-seq2"}],
     "cell_type": [{"label": "alveolar macrophage"}, {"label": "type II pneumocyte"}, {"label": "T cell"}],
     "citation": "Publication: https://doi.org/10.1038/s41591-023-02327-2 Dataset Version: x",
     "explorer_url": "https://cellxgene.cziscience.com/e/aaa.cxg/", "mean_genes_per_cell": 1800.4,
     "assets": [{"filetype": "H5AD", "url": "https://datasets.cellxgene.cziscience.com/aaa.h5ad", "filesize": 5_000_000_000},
                {"filetype": "RDS", "url": "https://datasets.cellxgene.cziscience.com/aaa.rds", "filesize": 4}]},
    {"dataset_id": "bbb", "title": "Lung adenocarcinoma tumor cells", "cell_count": 20000,
     "organism": [{"label": "Homo sapiens"}], "tissue": [{"label": "lung"}], "disease": [{"label": "lung adenocarcinoma"}],
     "assay": [{"label": "10x 3' v3"}], "cell_type": [{"label": "malignant cell"}], "citation": "", "assets": []},
    {"dataset_id": "ccc", "title": "Mouse lung development", "cell_count": 90000,
     "organism": [{"label": "Mus musculus"}], "tissue": [{"label": "lung"}], "disease": [{"label": "normal"}],
     "assay": [{"label": "10x 3' v3"}], "cell_type": [{"label": "fibroblast"}], "citation": "", "assets": []},
    {"dataset_id": "ddd", "title": "Visium of human lung", "cell_count": 4000,
     "organism": [{"label": "Homo sapiens"}], "tissue": [{"label": "lung"}], "disease": [{"label": "normal"}],
     "assay": [{"label": "Visium Spatial Gene Expression"}], "cell_type": [{"label": "unknown"}], "assets": []},
]


def test_modes():
    q = parse_query("human lung scRNA-seq reference with at least 50,000 cells")
    assert q.modality == "single-cell" and q.require_annotations and q.min_cells == 50000
    assert "single cell" in build_term(q) and "Xenium" not in build_term(q)
    assert parse_query("Xenium lung with matched scRNA-seq reference").modality == "spatial"
    assert parse_query("lung cancer", modality="single-cell").modality == "single-cell"


def test_cellxgene_filtering(monkeypatch, tmp_path):
    monkeypatch.setenv("SDA_HOME", str(tmp_path))
    calls = []
    monkeypatch.setattr(http, "get_json", lambda url, **kw: calls.append(url) or RECORDS)
    src = cellxgene.CELLxGENE()
    hits = src.search(parse_query("human lung scRNA-seq reference with at least 50,000 cells"))
    assert [d.accession for d in hits] == ["aaa"]
    d = hits[0]
    assert d.get("annotations") and d.get("n_cell_types") == 3 and d.get("n_cells") == 584944
    assert d.get("species") == ["Homo sapiens"] and "healthy" in d.get("disease") and d.get("tissue") == ["lung"]
    assert d.get("modality") == ["single-cell"] and d.files[0].name == "aaa.h5ad" and len(d.files) == 1
    assert d.publications == ["10.1038/s41591-023-02327-2"]
    # cancer filter, and cached index (no second download)
    assert [x.accession for x in src.search(parse_query("human lung cancer single-cell"))] == ["bbb"]
    assert [x.accession for x in src.search(parse_query("human lung Visium"))] == ["ddd"]
    assert len(calls) == 1


def test_modality_ranking():
    q = parse_query("human lung single-cell atlas")
    sc = Dataset("GEO", "1", "Single-cell RNA-seq atlas of human lung", "u", files_listed=True)
    spatial = Dataset("GEO", "2", "Xenium spatial map of human lung", "u", files_listed=True)
    for d in (sc, spatial):
        apply_text_inference(d)
    assert [d.accession for d in rank([spatial, sc], q)] == ["1", "2"]


def test_chromium_matrix_is_single_cell(tmp_path):
    folder = tmp_path / "outs"
    folder.mkdir()
    X = sp.csr_matrix(np.random.default_rng(1).poisson(2, (60, len(synth.GENES))))
    synth.write_10x_h5(folder / "filtered_feature_bc_matrix.h5", X, synth.GENES, [f"b{i}" for i in range(60)])
    synth.write_10x_h5(folder / "raw_feature_bc_matrix.h5", X, synth.GENES, [f"b{i}" for i in range(60)])
    rep = inspector.inspect_path(folder)
    [s] = rep["samples"]
    assert s["platform"] == "10x Chromium" and s["modality"] == "single-cell" and not s["warnings"]
    assert s["files"]["tenx_h5"].endswith("filtered_feature_bc_matrix.h5")


def test_cellxgene_style_h5ad(tmp_path):
    n = 90
    rng = np.random.default_rng(2)
    var = pd.DataFrame({"feature_name": synth.GENES}, index=[f"ENSG{i:011d}" for i in range(len(synth.GENES))])
    obs = pd.DataFrame({"cell_type": rng.choice(["T cell", "B cell", "macrophage"], n, p=[.5, .3, .2]),
                        "cell_type_ontology_term_id": "CL:0000084", "leiden": rng.choice(list("0123"), n)},
                       index=[f"c{i}" for i in range(n)])
    counts = sp.csr_matrix(rng.poisson(1.5, (n, len(synth.GENES))).astype("float32"))
    a = ad.AnnData(X=counts.copy(), obs=obs, var=var)
    a.raw = a.copy()
    a.X = sp.csr_matrix(np.log1p(counts.toarray()))  # normalized X, counts in raw (CELLxGENE style)
    path = tmp_path / "ref" / "ref.h5ad"
    path.parent.mkdir()
    a.write_h5ad(path)
    d = Dataset("CELLxGENE", "x", "ref", "u")
    res = analyze_folder(path.parent, ds=d, log=lambda m: None)
    [s] = res["inspection"]["samples"]
    assert s["gene_panel"][0] == "GENE0" and s["expression"] == "raw counts" and s["modality"] == "single-cell"
    cols = [x["column"] for x in s["annotations"]]
    assert "cell_type" in cols and "cell_type_ontology_term_id" not in cols
    assert inspector.best_annotation(s["annotations"])["column"] == "cell_type"
    assert d.get("n_cell_types") == 3 and d.get("modality") == ["single-cell"]
    assert "Cell-type composition" in res["report_md"].read_text(encoding="utf-8")
