"""Write small synthetic datasets in each vendor's real output layout."""
from __future__ import annotations

import gzip
import json
import shutil
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
import scipy.sparse as sp

RNG = np.random.default_rng(0)
GENES = [f"GENE{i}" for i in range(40)]


def _counts(n_cells, n_genes, lam=1.5):
    return sp.csr_matrix(RNG.poisson(lam, size=(n_cells, n_genes)).astype("int32"))


def write_10x_h5(path: Path, X: sp.csr_matrix, genes, barcodes, controls=()):
    names = list(genes) + list(controls)
    ctrl = sp.csr_matrix(RNG.poisson(0.05, size=(X.shape[0], len(controls))).astype("int32"))
    full = sp.hstack([X, ctrl]).tocsr() if controls else X.tocsr()
    Gc = sp.csc_matrix(full.T)  # 10x stores genes x cells in CSC (one column per cell)
    with h5py.File(path, "w") as h:
        g = h.create_group("matrix")
        g["data"] = Gc.data
        g["indices"] = Gc.indices
        g["indptr"] = Gc.indptr
        g["shape"] = np.array(Gc.shape)
        g["barcodes"] = np.array([b.encode() for b in barcodes])
        f = g.create_group("features")
        f["name"] = np.array([n.encode() for n in names])
        f["id"] = np.array([n.encode() for n in names])
        types = ["Gene Expression"] * len(genes) + ["Negative Control Probe"] * len(controls)
        f["feature_type"] = np.array([t.encode() for t in types])


def xenium(folder: Path, n_cells=300, prefix="", gz=False):
    folder.mkdir(parents=True, exist_ok=True)
    X = _counts(n_cells, len(GENES))
    cells = [f"cell{i}" for i in range(n_cells)]
    h5 = folder / f"{prefix}cell_feature_matrix.h5"
    write_10x_h5(h5, X, GENES, cells, controls=["NegControlProbe_00001", "NegControlProbe_00002"])
    if gz:
        with h5.open("rb") as src, gzip.open(str(h5) + ".gz", "wb") as dst:
            shutil.copyfileobj(src, dst)
        h5.unlink()
    pd.DataFrame({"cell_id": cells, "x_centroid": RNG.uniform(0, 1000, n_cells),
                  "y_centroid": RNG.uniform(0, 800, n_cells),
                  "transcript_counts": np.asarray(X.sum(1)).ravel()}).to_parquet(folder / f"{prefix}cells.parquet")
    (folder / f"{prefix}experiment.xenium").write_text(json.dumps(
        {"panel_name": "Synthetic Lung Panel", "panel_organism": "Human", "panel_tissue_type": "lung",
         "num_cells": n_cells, "analysis_sw_version": "xenium-3.0.0"}))
    return folder


def merscope(folder: Path, n_cells=250, annotated=True):
    folder.mkdir(parents=True, exist_ok=True)
    X = _counts(n_cells, len(GENES)).toarray()
    ids = [str(1000 + i) for i in range(n_cells)]
    df = pd.DataFrame(X, columns=GENES)
    df.insert(0, "cell", ids)
    df["Blank-0"] = 0
    df["Blank-1"] = RNG.poisson(0.1, n_cells)
    df.to_csv(folder / "cell_by_gene.csv", index=False)
    meta = pd.DataFrame({"EntityID": ids, "center_x": RNG.uniform(0, 500, n_cells),
                         "center_y": RNG.uniform(0, 500, n_cells), "volume": RNG.uniform(100, 900, n_cells)})
    if annotated:
        meta["cell_type"] = RNG.choice(["T cell", "Tumor", "Fibroblast", "Macrophage"], n_cells)
    meta.to_csv(folder / "cell_metadata.csv", index=False)
    return folder


def cosmx(folder: Path, n_cells=200):
    folder.mkdir(parents=True, exist_ok=True)
    X = _counts(n_cells, len(GENES)).toarray()
    fov = np.repeat([1, 2], n_cells // 2)
    cid = np.concatenate([np.arange(0, n_cells // 2), np.arange(1, n_cells // 2 + 1)])  # includes a cell_ID 0
    df = pd.DataFrame(X, columns=GENES)
    df.insert(0, "cell_ID", cid)
    df.insert(0, "fov", fov)
    df["NegPrb1"] = 0
    df["SystemControl1"] = 1
    df.to_csv(folder / "Lung5_Rep1_exprMat_file.csv", index=False)
    meta = pd.DataFrame({"fov": fov, "cell_ID": cid, "CenterX_global_px": RNG.uniform(0, 9000, n_cells),
                         "CenterY_global_px": RNG.uniform(0, 9000, n_cells)})
    meta.to_csv(folder / "Lung5_Rep1_metadata_file.csv", index=False)
    return folder


def visium(folder: Path, n_spots=150, hd=False):
    base = folder / "binned_outputs" / "square_008um" if hd else folder
    (base / "spatial").mkdir(parents=True, exist_ok=True)
    X = _counts(n_spots, len(GENES), lam=4)
    bcs = [f"AAAC{i:06d}-1" for i in range(n_spots)]
    write_10x_h5(base / "filtered_feature_bc_matrix.h5", X, GENES, bcs)
    pos = pd.DataFrame({"barcode": bcs, "in_tissue": 1, "array_row": RNG.integers(0, 70, n_spots),
                        "array_col": RNG.integers(0, 120, n_spots),
                        "pxl_row_in_fullres": RNG.uniform(0, 2e4, n_spots),
                        "pxl_col_in_fullres": RNG.uniform(0, 2e4, n_spots)})
    if hd:
        pos.to_parquet(base / "spatial" / "tissue_positions.parquet")
    else:
        pos.to_csv(base / "spatial" / "tissue_positions.csv", index=False)
    return folder


def h5ad(path: Path, n_cells=120):
    import anndata as ad
    path.parent.mkdir(parents=True, exist_ok=True)
    X = _counts(n_cells, len(GENES))
    obs = pd.DataFrame({"celltype": RNG.choice(["A", "B", "C"], n_cells)}, index=[f"c{i}" for i in range(n_cells)])
    a = ad.AnnData(X=X.astype("float32"), obs=obs, var=pd.DataFrame(index=GENES))
    a.obsm["spatial"] = RNG.uniform(0, 100, (n_cells, 2))
    a.write_h5ad(path)
    return path


def xenium_mtx(folder: Path, n_cells=80):
    """Xenium export with cell_feature_matrix/ as an MTX folder and a plain file named .gz."""
    from scipy.io import mmwrite
    folder.mkdir(parents=True, exist_ok=True)
    X = _counts(n_cells, len(GENES))
    names = GENES + ["NegControlProbe_1"]
    full = sp.hstack([X, sp.csr_matrix((n_cells, 1), dtype="int32")]).tocsr()
    mdir = folder / "cell_feature_matrix"
    mdir.mkdir()
    mmwrite(str(mdir / "matrix.mtx"), full.T.tocoo())
    (mdir / "matrix.mtx").rename(mdir / "matrix.mtx.gz")  # mislabeled: not actually gzipped
    types = ["Gene Expression"] * len(GENES) + ["Negative Control Probe"]
    pd.DataFrame({"id": names, "name": names, "type": types}).to_csv(
        mdir / "features.tsv.gz", sep="\t", header=False, index=False, compression="gzip")
    cells = [f"c{i}" for i in range(n_cells)]
    pd.Series(cells).to_csv(mdir / "barcodes.tsv.gz", sep="\t", header=False, index=False, compression="gzip")
    pd.DataFrame({"cell_id": cells, "x_centroid": RNG.uniform(0, 100, n_cells),
                  "y_centroid": RNG.uniform(0, 100, n_cells)}).to_parquet(folder / "cells.parquet")
    (folder / "experiment.xenium").write_text(json.dumps({"panel_organism": "Human", "num_cells": n_cells}))
    return folder


def geomx(root: Path, n_aoi=12, with_pkc=True, coords=True, layout="geo"):
    """GeoMx DSP output as deposited on GEO: RAW folder of DCC files, PKC + annotation beside it."""
    raw = root / "GSE999_RAW" if layout == "geo" else root
    raw.mkdir(parents=True, exist_ok=True)
    genes = GENES[:20]
    probes = {f"RTS{i:07d}": g for i, g in enumerate(genes)}
    probes["RTS9000001"] = "NegProbe-WTX"
    probes["RTS9000002"] = "NegProbe-WTX"
    probes["RTS9000003"] = genes[0]  # second probe for GENE0 -> geometric mean
    ids = [f"DSP-1001250007851-H-A{i:02d}" for i in range(1, n_aoi + 1)]
    for k, aoi in enumerate(ids):
        lines = ["<Header>", "FileVersion,0.02", "SoftwareVersion,\"2.0.0\"", "</Header>", "",
                 "<Scan_Attributes>", f"ID,{aoi}", "Plate_ID,1001660018", "</Scan_Attributes>", "",
                 "<NGS_Processing_Attributes>", f"Raw,{100000 + k}", f"Aligned,{90000 + k}", "</NGS_Processing_Attributes>", "",
                 "<Code_Summary>"]
        for rts in probes:
            lines.append(f"{rts},{int(RNG.poisson(30))}")
        lines.append("</Code_Summary>")
        data = "\n".join(lines).encode()
        with gzip.open(raw / f"GSM{7000000 + k}_{aoi}.dcc.gz", "wb") as fh:
            fh.write(data)
    if with_pkc:
        targets = {}
        for rts, g in probes.items():
            targets.setdefault(g, []).append({"RTS_ID": rts})
        pkc = {"Name": "Hs_R_NGS_WTA", "Version": "1.0", "Targets": [
            {"DisplayName": g, "CodeClass": "Negative" if g.startswith("Neg") else "Endogenous", "Probes": p}
            for g, p in targets.items()]}
        (root / "Hs_R_NGS_WTA_v1.0.pkc").write_text(json.dumps(pkc))
    ann = pd.DataFrame({"Sample_ID": ids, "SegmentLabel": ["PanCK" if k % 2 else "CD45" for k in range(n_aoi)],
                        "ROILabel": [k // 2 + 1 for k in range(n_aoi)], "AOINucleiCount": RNG.integers(100, 900, n_aoi)})
    if coords:
        ann["ROICoordinateX"] = RNG.uniform(0, 30000, n_aoi)
        ann["ROICoordinateY"] = RNG.uniform(0, 30000, n_aoi)
    ann.to_excel(root / "GSE999_annotation.xlsx", index=False)
    return root, ids, genes


def geomx_matrix(root: Path, n_aoi=8):
    root.mkdir(parents=True, exist_ok=True)
    genes = [f"G{i}" for i in range(150)] + ["NegProbe-WTX"]
    aois = [f"S1 | 00{k} | PanCK" for k in range(n_aoi)]
    df = pd.DataFrame(RNG.poisson(20, (len(genes), n_aoi)), columns=aois)
    df.insert(0, "TargetName", genes)
    df.to_csv(root / "GSE888_TargetCountMatrix.txt", sep="\t", index=False)
    pd.DataFrame({"SegmentDisplayName": aois, "segment": "PanCK"}).to_csv(root / "GSE888_SegmentProperties.txt", sep="\t", index=False)
    return root
