"""GeoMx DSP reading: DCC + PKC, DCC without PKC, processed matrices, accession lookup."""
import numpy as np
import pytest

import synth
from spatial_data_agent import inspector
from spatial_data_agent.agent import Agent, find_accessions
from spatial_data_agent.catalog import Catalog
from spatial_data_agent.models import Dataset, RemoteFile
from spatial_data_agent.viewer import SampleView
from spatial_data_agent.workflow import analyze_folder


def test_dcc_pkc_annotation(tmp_path):
    root, ids, genes = synth.geomx(tmp_path / "GEO_GSE999")
    rep = inspector.inspect_path(root)
    assert not rep["errors"], rep["errors"]
    [s] = rep["samples"]
    assert s["platform"] == "GeoMx" and s["unit"] == "AOIs" and s["n_cells"] == 12
    assert s["n_genes"] == 20 and s["n_control_probes"] == 1  # NegProbe-WTX collapsed, kept apart
    assert s["platform_info"]["pkc"] == ["Hs_R_NGS_WTA 1.0"] and s["spatial_coordinates"]
    assert any(a["column"] == "SegmentLabel" for a in s["annotations"])
    d = Dataset("GEO", "GSE999", "GeoMx TNBC", "u")
    res = analyze_folder(root, ds=d, figures=False, log=lambda m: None)
    assert d.get("n_regions") == 12 and d.get("n_cells") is None and d.get("platform") == ["GeoMx"]
    assert "Aois | 12" in res["report_md"].read_text(encoding="utf-8")


def test_geometric_mean_for_multi_probe_target(tmp_path):
    root, ids, genes = synth.geomx(tmp_path / "g")
    [sample] = inspector.discover(root)
    ld = inspector.load(sample)
    j = ld.genes.index(genes[0])
    raw = {}
    from spatial_data_agent.geomx import read_dcc
    aoi, counts, _ = read_dcc(sorted(sample.geomx["dcc"])[0])
    expect = np.exp(np.mean(np.log(np.maximum([counts["RTS0000000"], counts["RTS9000003"]], 1))))
    assert ld.cells[0] == aoi and abs(ld.X[0, j] - expect) < 1e-3


def test_dcc_without_pkc_warns(tmp_path, monkeypatch):
    monkeypatch.setenv("SDA_HOME", str(tmp_path / "home"))
    root, ids, genes = synth.geomx(tmp_path / "nopkc", with_pkc=False, coords=False)
    [s] = inspector.inspect_path(root)["samples"]
    assert s["n_genes"] == 23 and s["gene_panel"][0].startswith("RTS")  # probe level
    assert any("PKC" in w for w in s["warnings"]) and any("ROI coordinates" in w for w in s["warnings"])
    # a PKC dropped in the shared PKC folder is picked up automatically
    pkc_dir = tmp_path / "home" / "pkc"
    pkc_dir.mkdir(parents=True)
    synth.geomx(tmp_path / "tmp_with", with_pkc=True)
    (tmp_path / "tmp_with" / "Hs_R_NGS_WTA_v1.0.pkc").rename(pkc_dir / "Hs_R_NGS_WTA_v1.0.pkc")
    [s2] = inspector.inspect_path(root)["samples"]
    assert s2["n_genes"] == 20


def test_processed_matrix(tmp_path):
    root = synth.geomx_matrix(tmp_path / "m")
    [s] = inspector.inspect_path(root)["samples"]
    assert s["platform"] == "GeoMx" and s["n_cells"] == 8 and s["n_genes"] == 150 and s["n_control_probes"] == 1
    assert s["platform_info"]["source"].startswith("count matrix")


def test_generic_tables_are_not_geomx(tmp_path):
    import pandas as pd
    (tmp_path / "sc").mkdir()
    pd.DataFrame({"gene": [f"g{i}" for i in range(200)], "c1": 1, "c2": 2, "c3": 3}).to_csv(
        tmp_path / "sc" / "GSE1_raw_counts.csv", index=False)
    assert inspector.discover(tmp_path / "sc") == []


def test_viewer_on_geomx(tmp_path):
    root, ids, genes = synth.geomx(tmp_path / "v")
    [sample] = inspector.discover(root)
    v = SampleView(sample)
    assert v.summary()["unit"] == "AOIs" and v.summary()["label_columns"]
    p = v.payload("label:SegmentLabel")
    assert p["space"] == "tissue" and set(p["categories"]) == {"PanCK", "CD45"}


def test_accession_lookup(tmp_path, monkeypatch):
    assert find_accessions("GSE295927 and https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE265899") == \
        [("GEO", "GSE295927"), ("GEO", "GSE265899")]
    assert find_accessions("https://zenodo.org/records/13207308") == [("Zenodo", "13207308")]
    from spatial_data_agent.sources import geo
    def fake_get(self, acc):
        return None if acc == "GSE1" else Dataset("GEO", acc, f"GeoMx study {acc}", "u")
    def fake_list(self, ds):
        ds.files = [RemoteFile(f"{ds.accession}_RAW.tar", "https://x", 10)]
        ds.extra["listed"] = True
        ds.set("archive_contents", ["GSM1_DSP-1-A01.dcc.gz"], "reported")
        ds.files_listed = True
    monkeypatch.setattr(geo.GEO, "get", fake_get)
    monkeypatch.setattr(geo.GEO, "list_files", fake_list)
    agent = Agent(sources=["geo"], catalog=Catalog(tmp_path), use_llm=False)
    res = agent.search("GSE295927, GSE1")
    assert [d.accession for d in res.datasets] == ["GSE295927"] and "GSE1" in res.errors
    d = res.datasets[0]
    assert d.files and d.get("platform_from_files") == ["GeoMx"] and d.reasons[0] == "+ looked up by accession"
