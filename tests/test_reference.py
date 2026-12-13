"""Matching single-cell references from a (fake) CELLxGENE catalog."""
from omicscout import reference as R
from omicscout.sources import cellxgene as cx

import synth

GB = 1024 ** 3


def rec(did, tissue, disease, cells, n_types, assay="10x 3' v3", organism="Homo sapiens", size=1 * GB):
    return {"dataset_id": did, "title": f"{tissue} {disease} atlas {did}", "organism": [{"label": organism}],
            "tissue": [{"label": tissue}], "disease": [{"label": disease}], "assay": [{"label": assay}],
            "cell_type": [{"label": f"type{i}"} for i in range(n_types)], "cell_count": cells,
            "assets": [{"filetype": "H5AD", "url": f"https://example.org/{did}.h5ad", "filesize": size}]}


INDEX = [
    rec("luad", "lung", "lung adenocarcinoma", 200_000, 60),
    rec("lungnormal", "lung", "normal", 500_000, 50),
    rec("lungcovid", "lung", "COVID-19", 100_000, 30),
    rec("liver", "liver", "normal", 900_000, 70),
    rec("mouselung", "lung", "normal", 50_000, 30, organism="Mus musculus"),
    rec("lungspatial", "lung", "lung adenocarcinoma", 80_000, 20, assay="Visium Spatial Gene Expression"),
    rec("lunghuge", "lung", "lung adenocarcinoma", 2_000_000, 60, size=25 * GB),
    {**rec("fetal", "lung", "normal", 700_000, 50), "development_stage": [{"label": "10th week post-fertilization stage"}]},
]


def test_ranking(monkeypatch):
    monkeypatch.setattr(cx, "load_index", lambda refresh=False: INDEX)
    ctx = {"species": "Homo sapiens", "tissue": "lung", "disease": "cancer", "sources": {}}
    hits = R.find(ctx)
    ids = [h["dataset"].accession for h in hits]
    assert ids[0] == "luad"  # same tissue and disease
    assert "liver" not in ids and "mouselung" not in ids and "lungspatial" not in ids
    assert ids.index("lungnormal") < ids.index("lungcovid")  # healthy same organ beats a different disease
    huge = next(h for h in hits if h["dataset"].accession == "lunghuge")
    assert any("large download" in r for r in huge["reasons"])
    assert hits[0]["dataset"].files and hits[0]["n_cell_types"] == 60
    healthy = R.find({"species": "Homo sapiens", "tissue": "lung", "sources": {}})
    hids = [h["dataset"].accession for h in healthy]
    assert hids.index("lungnormal") < hids.index("fetal")


def test_context_from_xenium_folder(tmp_path):
    synth.xenium(tmp_path / "xenium_lung_tumor", n_cells=50)
    ctx = R.context_from_folder(tmp_path / "xenium_lung_tumor")
    assert ctx["platform"] == "Xenium" and ctx["species"] == "Homo sapiens" and ctx["tissue"] == "lung"
    assert ctx["sources"]["tissue"] == "instrument metadata"
