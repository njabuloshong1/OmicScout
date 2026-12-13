"""One-click QC on synthetic vendor outputs."""
from pathlib import Path

import anndata as ad
import numpy as np

from omicscout import inspector, qc
from omicscout.workflow import analyze_folder

import synth


def test_qc_xenium_and_merscope(tmp_path):
    synth.xenium(tmp_path / "run" / "xen", n_cells=300)
    synth.merscope(tmp_path / "run" / "mer", n_cells=250)
    steps = []
    res = analyze_folder(tmp_path / "run", qc=True, qc_keep_all=True, log=lambda m: None,
                         step=lambda t, i, n: steps.append((t, i, n)))
    assert len(res["qc"]) == 2 and res["qc_report"].exists()
    x = next(r for r in res["qc"] if r["platform"] == "Xenium")
    assert x["thresholds"]["min_counts"] == 10 and "pct_control" in x["metrics_available"]
    assert x["n_kept"] <= x["n_cells"] and set(x["removed_by"]) >= {"too few counts", "too few genes"}
    a = ad.read_h5ad(x["h5ad_all"])
    f = ad.read_h5ad(x["h5ad_filtered"])
    assert {"qc_total_counts", "qc_n_genes", "qc_pct_control", "qc_pass"} <= set(a.obs.columns)
    assert f.n_obs == int(a.obs["qc_pass"].sum()) == x["n_kept"] and "spatial" in f.obsm
    html = res["qc_report"].read_text()
    assert "For your methods section" in html and "data:image/png;base64" in html
    assert "fewer than 10 transcripts" in qc.methods_text(res["qc"])


def test_rules_and_overrides(tmp_path):
    synth.xenium(tmp_path / "x", n_cells=300)
    s = inspector.discover(tmp_path / "x")[0]
    ld = inspector.load(s)
    t = qc.thresholds_for("Xenium", len(ld.genes), {"min_counts": 70})
    m = qc.metrics(ld)
    keep, removed, reasons = qc.apply_rules(m, t)
    expected = (m["total_counts"] < 70).sum()
    assert removed["too few counts"] == expected and not keep[m["total_counts"] < 70].any()
    assert any("too few counts" in r for r in reasons)
    # a cell with 100x the usual counts is flagged as a likely merged cell
    m2 = dict(m)
    m2["total_counts"] = m["total_counts"].copy()
    m2["total_counts"][0] = m["total_counts"].mean() * 100
    _, removed2, _ = qc.apply_rules(m2, qc.thresholds_for("Xenium", 40))
    assert removed2["unusually high counts (possible merged cells)"] >= 1


def test_whole_transcriptome_defaults():
    assert qc.thresholds_for("10x Chromium", 20000)["min_genes"] == 200
    assert qc.thresholds_for("AnnData", 300)["min_counts"] == 10
    assert np.isclose(qc.thresholds_for("CosMx", 1000, {"max_pct_control": "2"})["max_pct_control"], 2)


def test_progress_and_combined_plot(tmp_path):
    synth.xenium(tmp_path / "run" / "a", n_cells=200)
    synth.xenium(tmp_path / "run" / "b", n_cells=150)
    steps = []
    res = analyze_folder(tmp_path / "run", qc=True, log=lambda m: None, step=lambda t, i, n: steps.append((t, i, n)))
    assert steps[0][0].startswith("Reading") and any("filtered .h5ad" in t for t, _, _ in steps)
    nums = [i for _, i, n in steps[1:]]
    assert nums == sorted(nums) and steps[-1][1] == steps[-1][2] - 1 == 9
    assert any(str(f).endswith("all_samples_qc_violins.png") for f in res["figures"])
    assert all("_sample_metrics" not in r for r in res["qc"]) and "h5ad_all" not in res["qc"][0]


def test_whole_drive_refused():
    import pytest
    with pytest.raises(ValueError, match="whole drive"):
        analyze_folder(Path("/"), qc=True, log=lambda m: None)
