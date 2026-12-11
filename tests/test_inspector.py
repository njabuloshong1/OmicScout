"""File inspection, conversion and figures on synthetic vendor outputs."""
import anndata as ad
import numpy as np
import pytest

import synth
from spatial_data_agent import inspector
from spatial_data_agent.analysis import qc_figures, to_h5ad
from spatial_data_agent.models import Dataset
from spatial_data_agent.workflow import analyze_folder

N_GENES = len(synth.GENES)


def one(path):
    rep = inspector.inspect_path(path)
    assert not rep["errors"], rep["errors"]
    assert len(rep["samples"]) == 1
    return rep["samples"][0]


def test_xenium(tmp_path):
    s = one(synth.xenium(tmp_path / "xen"))
    assert s["platform"] == "Xenium" and s["n_cells"] == 300 and s["n_genes"] == N_GENES
    assert s["n_control_probes"] == 2 and s["spatial_coordinates"] and s["expression"] == "raw counts"
    assert s["platform_info"]["panel_name"] == "Synthetic Lung Panel" and s["species"] == "Human"


def test_xenium_gzipped_with_geo_prefixes(tmp_path):
    folder = tmp_path / "geo"
    synth.xenium(folder, prefix="GSM1_lungA_", gz=True)
    synth.xenium(folder, prefix="GSM2_lungB_", n_cells=100, gz=True)
    rep = inspector.inspect_path(folder)
    assert sorted(s["n_cells"] for s in rep["samples"]) == [100, 300]


def test_merscope_with_annotations(tmp_path):
    s = one(synth.merscope(tmp_path / "mer"))
    assert s["platform"] == "MERSCOPE" and s["n_cells"] == 250 and s["n_genes"] == N_GENES
    assert s["n_control_probes"] == 2  # Blank-* columns are not genes
    assert s["annotations"][0]["column"] == "cell_type" and s["annotations"][0]["n_categories"] == 4


def test_cosmx_drops_background_cell(tmp_path):
    s = one(synth.cosmx(tmp_path / "cos"))
    assert s["platform"] == "CosMx" and s["n_cells"] == 199  # cell_ID 0 removed
    assert s["n_genes"] == N_GENES and s["n_control_probes"] == 2 and s["spatial_coordinates"]


def test_visium_and_visium_hd(tmp_path):
    v = one(synth.visium(tmp_path / "vis"))
    assert v["platform"] == "Visium" and v["n_cells"] == 150 and v["spatial_coordinates"]
    hd = one(synth.visium(tmp_path / "vhd", hd=True))
    assert hd["platform"] == "Visium HD" and hd["spatial_coordinates"]


def test_h5ad(tmp_path):
    s = one(synth.h5ad(tmp_path / "x" / "data.h5ad"))
    assert s["platform"] == "AnnData" and s["n_cells"] == 120 and s["annotations"][0]["column"] == "celltype"


def test_convert_and_figures(tmp_path):
    folder = synth.merscope(tmp_path / "mer")
    [sample] = inspector.discover(folder)
    path = to_h5ad(sample, tmp_path / "out")
    a = ad.read_h5ad(path)
    assert a.shape == (250, N_GENES) and a.obsm["spatial"].shape == (250, 2)
    assert "cell_type" in a.obs and not np.isnan(a.obsm["spatial"]).any()
    figs = qc_figures(sample, tmp_path / "figs")
    assert len(figs) == 2 and all(f.stat().st_size > 1000 for f in figs)


def test_analyze_folder_sets_verified_metadata(tmp_path):
    folder = synth.xenium(tmp_path / "xen")
    d = Dataset("GEO", "GSE1", "Xenium lung", "u")
    d.set("n_genes", 5000, "inferred")
    res = analyze_folder(folder, ds=d, convert=True, figures=True, log=lambda m: None)
    assert d.get("n_genes") == N_GENES and d.status("n_genes") == "verified"
    assert d.get("species") == ["Homo sapiens"] and d.get("platform") == ["Xenium"]
    assert res["report_md"].exists() and res["h5ad"] and len(res["figures"]) == 2
    assert "Synthetic Lung Panel" in res["report_md"].read_text(encoding="utf-8")


def test_empty_folder(tmp_path):
    rep = inspector.inspect_path(tmp_path)
    assert rep["samples"] == [] and rep["errors"]


def test_xenium_mtx_folder_and_mislabeled_gzip(tmp_path):
    s = one(synth.xenium_mtx(tmp_path / "xm"))
    assert s["platform"] == "Xenium" and s["n_cells"] == 80 and s["n_genes"] == N_GENES
    assert s["n_control_probes"] == 1 and s["spatial_coordinates"]
