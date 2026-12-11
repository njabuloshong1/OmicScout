"""Tissue viewer payloads."""
import anndata as ad
import numpy as np
import pandas as pd
import pytest
import scipy.sparse as sp

import synth
from spatial_data_agent.viewer import SampleView, ViewCache
from spatial_data_agent import inspector


def view(folder, **kw):
    [s] = inspector.discover(folder)
    return SampleView(s, **kw)


def test_counts_gene_labels_clusters(tmp_path):
    v = view(synth.merscope(tmp_path / "m"))
    s = v.summary()
    assert s["has_coordinates"] and s["label_columns"] == ["cell_type"] and s["n_cells"] == 250
    p = v.payload("counts")
    assert p["space"] == "tissue" and len(p["x"]) == len(p["values"]) == 250 and p["kind"] == "continuous"
    g = v.payload("gene:gene3")  # case-insensitive
    assert g["title"].startswith("GENE3") and g["detected"] > 0
    lab = v.payload("label:cell_type")
    assert lab["kind"] == "categorical" and set(lab["categories"]) == {"T cell", "Tumor", "Fibroblast", "Macrophage"}
    assert "not ground truth" in lab["note"] and sum(lab["category_counts"]) == 250
    cl = v.payload("cluster")
    assert cl["categories"][0] == "cluster 1" and "NOT cell types" in cl["note"]
    assert cl["category_counts"] == sorted(cl["category_counts"], reverse=True)
    with pytest.raises(KeyError):
        v.payload("gene:NOPE")


def test_subsample_is_stable(tmp_path):
    folder = synth.xenium(tmp_path / "x", n_cells=300)
    a, b = view(folder, max_cells=100), view(folder, max_cells=100)
    assert a.cells == b.cells and len(a.cells) == 100 and a.summary()["n_cells"] == 300


def test_single_cell_uses_pca(tmp_path):
    rng = np.random.default_rng(3)
    a = ad.AnnData(X=sp.csr_matrix(rng.poisson(2, (80, len(synth.GENES))).astype("float32")),
                   obs=pd.DataFrame({"cell_type": rng.choice(["A", "B"], 80)}, index=[f"c{i}" for i in range(80)]),
                   var=pd.DataFrame(index=synth.GENES))
    (tmp_path / "sc").mkdir()
    a.write_h5ad(tmp_path / "sc" / "ref.h5ad")
    v = view(tmp_path / "sc")
    p = v.payload("label:cell_type")
    assert p["space"] == "pca" and "not by position" in p["note"] and len(p["x"]) == 80


def test_cache(tmp_path):
    folder = synth.merscope(tmp_path / "m")
    c = ViewCache(size=1)
    assert c.get(str(folder), 0) is c.get(str(folder), 0)
    with pytest.raises(KeyError):
        c.get(str(folder), 5)
