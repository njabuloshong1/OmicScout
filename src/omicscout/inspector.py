"""Recognize spatial transcriptomics outputs on disk and measure what is really there.

Supported layouts (plain or gzipped, with or without GEO-style sample prefixes):

* Xenium      cell_feature_matrix.h5 (+ cells.parquet / cells.csv.gz, experiment.xenium)
* Visium / Visium HD  filtered_feature_bc_matrix.h5 + spatial/tissue_positions*
* MERSCOPE    cell_by_gene.csv (+ cell_metadata.csv)
* CosMx       *exprMat_file.csv (+ *metadata_file.csv)
* AnnData     *.h5ad
* 10x MTX     matrix.mtx + features.tsv / genes.tsv + barcodes.tsv

Everything measured here is labeled ``verified``. Needs the ``analysis`` extra:
``pip install "omicscout[analysis]"``.
"""
from __future__ import annotations

import gzip
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import VERIFIED, Dataset  # noqa: F401

ROLES: List[Tuple[str, str]] = [
    # (role, regex on the lower-case file name; group 1 = sample prefix)
    ("xenium_matrix", r"^(.*?)cell_feature_matrix\.h5(\.gz)?$"),
    ("xenium_experiment", r"^(.*?)experiment\.xenium$"),
    ("xenium_cells", r"^(.*?)cells\.(parquet|csv|csv\.gz)$"),
    ("tenx_h5", r"^(.*?)(?:filtered|raw)_feature_bc_matrix\.h5(\.gz)?$"),
    ("tissue_positions", r"^(.*?)tissue_positions(?:_list)?\.(csv|parquet|csv\.gz)$"),
    ("merscope_cbg", r"^(.*?)cell_by_gene\.csv(\.gz)?$"),
    ("merscope_meta", r"^(.*?)cell_metadata\.csv(\.gz)?$"),
    ("cosmx_expr", r"^(.*?)exprmat_file\.csv(\.gz)?$"),
    ("cosmx_meta", r"^(.*?)metadata_file\.csv(\.gz)?$"),
    ("h5ad", r"^(.*?)\.h5ad$"),
    ("mtx", r"^(.*?)matrix\.mtx(\.gz)?$"),
    ("mtx_features", r"^(.*?)(?:features|genes)\.tsv(\.gz)?$"),
    ("mtx_barcodes", r"^(.*?)barcodes\.tsv(\.gz)?$"),
]
ANNOTATION_COL = re.compile(
    r"(cell[ _.\-]?type|celltype|annotation|annot|label|cluster|leiden|louvain|subclass|cell[ _]?class|lineage)",
    re.IGNORECASE)
CONTROL_GENE = re.compile(
    r"^(blank|negprb|neg_?control|negative|systemcontrol|falsecode|unassigned|deprecated|antisense|"
    r"intergenic|genomic_control|negcontrol|neg_control_probe|neg_control_codeword|blank-)",
    re.IGNORECASE)


def _need(module: str):
    try:
        return __import__(module)
    except ImportError as exc:
        raise ImportError(
            f"'{module}' is needed to inspect files. Install with: pip install \"omicscout[analysis]\""
        ) from exc


@dataclass
class Sample:
    """One tissue section / run found on disk."""
    folder: Path
    prefix: str
    files: Dict[str, Path] = field(default_factory=dict)
    extra_tables: List[Path] = field(default_factory=list)
    geomx: Dict[str, List[Path]] = field(default_factory=dict)  # dcc / pkc / matrix / annotation file lists

    @property
    def platform(self) -> str:
        if self.geomx.get("dcc") or self.geomx.get("matrix"):
            return "GeoMx"
        f = self.files
        if "xenium_matrix" in f or "xenium_experiment" in f:
            return "Xenium"
        if "tenx_h5" in f:
            near = [self.folder.name, self.folder.parent.name] + [p.name for p in f.values()]
            names = " ".join(n.lower() for n in near)
            if re.search(r"square_\d+um|binned_outputs", names):
                return "Visium HD"
            if "tissue_positions" in f or (self.folder / "spatial").is_dir():
                return "Visium"
            return "10x Chromium"  # a Cell Ranger matrix with no spatial folder is single-cell data
        if "merscope_cbg" in f:
            return "MERSCOPE"
        if "cosmx_expr" in f:
            return "CosMx"
        if "h5ad" in f:
            return "AnnData"
        if "mtx" in f:
            return "10x MTX"
        return "unknown"

    @property
    def label(self) -> str:
        return f"{self.folder.name}/{self.prefix}".rstrip("/_- ") if self.prefix else self.folder.name


def discover(root: Path) -> List[Sample]:
    """Group recognizable files into samples."""
    root = Path(root)
    paths = [root] if root.is_file() else [p for p in root.rglob("*") if p.is_file()]
    groups: Dict[Tuple[Path, str], Sample] = {}
    tables: List[Path] = []
    geomx_files: Dict[str, List[Path]] = {}
    for p in paths:
        if p.name.endswith((".part", ".bad")) or "_sda_cache" in p.parts or "sda_report" in p.parts or "omicscout_report" in p.parts:
            continue  # partial downloads, caches and the agent's own converted copies
        name = p.name.lower()
        matched = False
        for role, pattern in ROLES:
            m = re.match(pattern, name)
            if not m:
                continue
            prefix = m.group(1)
            folder = p.parent
            if role == "tissue_positions" and folder.name == "spatial":
                folder = folder.parent  # Visium keeps positions in spatial/
            key = (folder, prefix)
            sample = groups.setdefault(key, Sample(folder=folder, prefix=prefix))
            if role == "tenx_h5" and "tenx_h5" in sample.files and "filtered" in name:
                sample.files[role] = p  # prefer filtered over raw Cell Ranger matrices
            else:
                sample.files.setdefault(role, p)
            matched = True
            break
        if not matched:
            from .geomx import classify
            role = classify(p)
            if role:
                geomx_files.setdefault(role, []).append(p)
                if role in ("dcc", "pkc"):
                    continue
        if not matched and re.search(r"\.(csv|tsv|txt)(\.gz)?$", name) and ANNOTATION_COL.search(name):
            tables.append(p)

    # Positions and cell tables are often unprefixed while matrices are prefixed: attach by folder.
    samples = [s for s in groups.values() if s.platform != "unknown"]

    # GeoMx: one sample for the whole folder (DCCs usually sit in an unpacked RAW folder, with the
    # PKC, annotation sheet and processed matrices beside it). Generic-looking tables only count as
    # GeoMx when DCC/PKC files are present or their names say GeoMx/DSP/AOI/ROI/WTA/Q3.
    from .geomx import STRONG_NAME
    evidence = bool(geomx_files.get("dcc") or geomx_files.get("pkc"))
    gm = {k: [p for p in v if evidence or STRONG_NAME.search(p.name)] for k, v in geomx_files.items()}
    if gm.get("dcc") or gm.get("matrix"):
        base = root if root.is_dir() else root.parent
        gs = Sample(folder=base, prefix="")
        gs.geomx = {k: sorted(v) for k, v in gm.items() if v}
        for k, v in gs.geomx.items():
            gs.files[f"geomx_{k}"] = v[0]
        samples.append(gs)
    leftovers = [s for s in groups.values() if s.platform == "unknown"]
    for lo in leftovers:
        # Same folder first; otherwise the closest sample folder above it (10x ships Visium
        # positions in a separate *_spatial.tar.gz that unpacks into its own subfolder).
        owners = [s for s in samples if s.folder == lo.folder] or \
                 sorted([s for s in samples if s.folder in lo.folder.parents], key=lambda s: -len(s.folder.parts))[:1]
        if len(owners) > 1 and "tissue_positions" in lo.files:
            continue  # ambiguous: several matrices share this folder
        for s in owners:
            for role, p in lo.files.items():
                s.files.setdefault(role, p)
    # Xenium may ship its matrix as cell_feature_matrix/ (MTX) next to experiment.xenium.
    for x in [s for s in samples if s.platform == "Xenium" and "xenium_matrix" not in s.files]:
        for m in [s for s in samples if s.platform == "10x MTX"]:
            if m.folder.parent == x.folder and m.folder.name.lower().endswith("cell_feature_matrix"):
                for role in ("mtx", "mtx_features", "mtx_barcodes"):
                    if role in m.files:
                        x.files[role] = m.files[role]
                samples.remove(m)
    for t in tables:
        for s in samples:
            if t.parent == s.folder or s.folder in t.parents:
                s.extra_tables.append(t)
    return sorted(samples, key=lambda s: (str(s.folder), s.prefix))


# ---------------------------------------------------------------- readers

@dataclass
class Loaded:
    X: Any  # scipy.sparse.csr_matrix, cells x genes
    genes: List[str]
    cells: List[str]
    controls: List[str] = field(default_factory=list)
    coords: Any = None  # DataFrame indexed by cell id with columns x, y
    obs: Any = None  # DataFrame of per-cell metadata (may hold annotations)
    info: Dict[str, Any] = field(default_factory=dict)
    control_counts: Any = None  # per-cell total of negative-control / blank probes, if any


def _is_gzip(path: Path) -> bool:
    """Check the magic bytes: some repositories name plain files *.gz and vice versa."""
    with open(path, "rb") as fh:
        return fh.read(2) == b"\x1f\x8b"


def _comp(path: Path) -> Dict[str, Any]:
    return {"compression": "gzip" if _is_gzip(path) else None}


def _ungzip(path: Path) -> Path:
    """h5py cannot read .h5.gz directly; unpack once next to the file."""
    if not _is_gzip(path):
        return path
    cache = path.parent / "_sda_cache"
    cache.mkdir(exist_ok=True)
    out = cache / (path.name[:-3] if path.name.endswith(".gz") else path.name + ".unzipped")
    if not out.exists() or out.stat().st_mtime < path.stat().st_mtime:
        with gzip.open(path, "rb") as src, out.open("wb") as dst:
            shutil.copyfileobj(src, dst)
    return out


def _ctrl_sum(X, idx):
    """Per-cell total of the control columns (None if there are none)."""
    if not idx:
        return None
    np = _need("numpy")
    return np.asarray(X[:, idx].sum(axis=1)).ravel()


def _add(a, b):
    if a is None:
        return b
    return a if b is None else a + b


def _split_controls(genes: List[str], X):
    """Remove negative-control and blank probes from the gene columns. Returns
    (X, genes, control names, per-cell control counts or None)."""
    keep = [i for i, g in enumerate(genes) if not CONTROL_GENE.match(g)]
    ctrl = [i for i, g in enumerate(genes) if CONTROL_GENE.match(g)]
    if not ctrl:
        return X, genes, [], None
    return X[:, keep], [genes[i] for i in keep], [genes[i] for i in ctrl], _ctrl_sum(X, ctrl)


def read_10x_h5(path: Path) -> Loaded:
    h5py = _need("h5py")
    _need("scipy")
    import scipy.sparse as sp
    path = _ungzip(path)
    with h5py.File(path, "r") as h:
        grp = h["matrix"] if "matrix" in h else h[list(h.keys())[0]]
        data, indices, indptr = grp["data"][:], grp["indices"][:], grp["indptr"][:]
        shape = tuple(grp["shape"][:])
        barcodes = [b.decode() if isinstance(b, bytes) else str(b) for b in grp["barcodes"][:]]
        if "features" in grp:
            names = [x.decode() for x in grp["features"]["name"][:]]
            ftype = [x.decode() for x in grp["features"]["feature_type"][:]] if "feature_type" in grp["features"] \
                else ["Gene Expression"] * len(names)
        else:  # Cell Ranger v2
            names = [x.decode() for x in grp["gene_names"][:]]
            ftype = ["Gene Expression"] * len(names)
    M = sp.csc_matrix((data, indices, indptr), shape=shape)  # genes x cells
    X = M.T.tocsr()
    gene_idx = [i for i, t in enumerate(ftype) if t == "Gene Expression"]
    controls = [names[i] for i, t in enumerate(ftype) if t != "Gene Expression"]
    ctrl_counts = _ctrl_sum(X, [i for i, t in enumerate(ftype) if t != "Gene Expression"])
    X = X[:, gene_idx]
    genes = [names[i] for i in gene_idx]
    X, genes, more, more_counts = _split_controls(genes, X)
    return Loaded(X=X, genes=genes, cells=barcodes, controls=controls + more,
                  control_counts=_add(ctrl_counts, more_counts))


def _read_table(path: Path, **kw):
    pd = _need("pandas")
    if path.name.lower().endswith(".parquet"):
        return pd.read_parquet(path)
    kw.setdefault("compression", _comp(path)["compression"])
    return pd.read_csv(path, **kw)


def read_xenium(s: Sample) -> Loaded:
    _need("pandas")
    if "xenium_matrix" in s.files:
        ld = read_10x_h5(s.files["xenium_matrix"])
    elif "mtx" in s.files:
        ld = read_mtx(s)
    else:
        raise ValueError("Xenium folder without cell_feature_matrix (.h5 or MTX folder)")
    if "xenium_cells" in s.files:
        cells = _read_table(s.files["xenium_cells"])
        if "cell_id" in cells.columns:
            cells["cell_id"] = [c.decode() if isinstance(c, bytes) else str(c) for c in cells["cell_id"]]
            cells = cells.set_index("cell_id")
        if {"x_centroid", "y_centroid"} <= set(cells.columns):
            ld.coords = cells[["x_centroid", "y_centroid"]].rename(columns={"x_centroid": "x", "y_centroid": "y"})
        ld.obs = cells
    if "xenium_experiment" in s.files:
        try:
            exp = json.loads(s.files["xenium_experiment"].read_text())
            for k in ("panel_name", "panel_organism", "panel_tissue_type", "panel_num_targets_predesigned",
                      "panel_num_targets_custom", "num_cells", "region_name", "analysis_sw_version",
                      "instrument_sw_version"):
                if k in exp:
                    ld.info[k] = exp[k]
        except Exception:
            pass
    return ld


def read_visium(s: Sample) -> Loaded:
    pd = _need("pandas")
    ld = read_10x_h5(s.files["tenx_h5"])
    tp = s.files.get("tissue_positions")
    if tp is not None:
        if tp.name.endswith("tissue_positions_list.csv"):
            pos = pd.read_csv(tp, header=None, **_comp(tp), names=["barcode", "in_tissue", "array_row", "array_col",
                                                      "pxl_row_in_fullres", "pxl_col_in_fullres"])
        else:
            pos = _read_table(tp)
        pos = pos.set_index(pos.columns[0])
        pos.index = pos.index.astype(str)
        if {"pxl_col_in_fullres", "pxl_row_in_fullres"} <= set(pos.columns):
            ld.coords = pos[["pxl_col_in_fullres", "pxl_row_in_fullres"]].rename(
                columns={"pxl_col_in_fullres": "x", "pxl_row_in_fullres": "y"})
        ld.obs = pos
    return ld


def _csv_to_sparse(path: Path, index_cols: List[str]) -> Tuple[Any, List[str], Any]:
    """Read a wide cells x genes CSV in chunks into a sparse matrix."""
    pd = _need("pandas")
    import scipy.sparse as sp
    blocks, ids, genes = [], [], None
    for chunk in pd.read_csv(path, chunksize=20000, **_comp(path)):
        if genes is None:
            idx = [c for c in chunk.columns if c in index_cols or c.lower() in index_cols or str(c).startswith("Unnamed")]
            genes = [c for c in chunk.columns if c not in idx]
        ids.append(chunk[[c for c in chunk.columns if c not in genes]])
        blocks.append(sp.csr_matrix(chunk[genes].to_numpy(dtype="float32")))
    return sp.vstack(blocks).tocsr(), genes or [], pd.concat(ids, ignore_index=True)


def read_merscope(s: Sample) -> Loaded:
    pd = _need("pandas")
    X, genes, ids = _csv_to_sparse(s.files["merscope_cbg"], ["cell", "cell_id", "entityid", "entity_id"])
    cell_ids = ids.iloc[:, 0].astype(str).tolist()
    X, genes, controls, ctrl_counts = _split_controls(genes, X)
    ld = Loaded(X=X, genes=genes, cells=cell_ids, controls=controls, control_counts=ctrl_counts)
    if "merscope_meta" in s.files:
        meta = pd.read_csv(s.files["merscope_meta"], **_comp(s.files["merscope_meta"]))
        meta = meta.set_index(meta.columns[0])
        meta.index = meta.index.astype(str)
        if {"center_x", "center_y"} <= set(meta.columns):
            ld.coords = meta[["center_x", "center_y"]].rename(columns={"center_x": "x", "center_y": "y"})
        ld.obs = meta
    return ld


def read_cosmx(s: Sample) -> Loaded:
    pd = _need("pandas")
    X, genes, ids = _csv_to_sparse(s.files["cosmx_expr"], ["fov", "cell_id", "cell"])
    cols = {c.lower(): c for c in ids.columns}
    if "fov" in cols and "cell_id" in cols:
        fov, cid = ids[cols["fov"]].astype(int), ids[cols["cell_id"]].astype(int)
        keep = (cid != 0).to_numpy()  # cell_ID 0 collects transcripts outside cells
        X, fov, cid = X[keep], fov[keep], cid[keep]
        cell_ids = [f"{f}_{c}" for f, c in zip(fov, cid)]
    else:
        cell_ids = ids.iloc[:, 0].astype(str).tolist()
    X, genes, controls, ctrl_counts = _split_controls(genes, X)
    ld = Loaded(X=X, genes=genes, cells=cell_ids, controls=controls, control_counts=ctrl_counts)
    if "cosmx_meta" in s.files:
        meta = pd.read_csv(s.files["cosmx_meta"], **_comp(s.files["cosmx_meta"]))
        mcols = {c.lower(): c for c in meta.columns}
        if "fov" in mcols and "cell_id" in mcols:
            meta.index = [f"{int(f)}_{int(c)}" for f, c in zip(meta[mcols["fov"]], meta[mcols["cell_id"]])]
        xcol = next((mcols[c] for c in ("centerx_global_px", "x_slide_mm", "centerx_local_px") if c in mcols), None)
        ycol = next((mcols[c] for c in ("centery_global_px", "y_slide_mm", "centery_local_px") if c in mcols), None)
        if xcol and ycol:
            ld.coords = meta[[xcol, ycol]].rename(columns={xcol: "x", ycol: "y"})
        ld.obs = meta
    return ld


def read_mtx(s: Sample) -> Loaded:
    pd = _need("pandas")
    from scipy.io import mmread
    mpath = s.files["mtx"]
    with (gzip.open(mpath, "rb") if _is_gzip(mpath) else open(mpath, "rb")) as fh:
        import scipy.sparse as sp
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)  # scipy sparse-array transition
            M = sp.csr_matrix(mmread(fh))  # genes x cells (10x convention)
    def tsv(role):
        f = s.files.get(role)
        return pd.read_csv(f, sep="\t", header=None, **_comp(f)) if f else None
    feats, bcs = tsv("mtx_features"), tsv("mtx_barcodes")
    genes = (feats[1] if feats is not None and feats.shape[1] > 1 else feats[0]).astype(str).tolist() \
        if feats is not None else [f"gene{i}" for i in range(M.shape[0])]
    if M.shape[0] != len(genes) and M.shape[1] == len(genes):
        M = M.T.tocsr()
    X = M.T.tocsr()
    cells = bcs[0].astype(str).tolist() if bcs is not None else [f"cell{i}" for i in range(X.shape[0])]
    controls: List[str] = []
    ctrl_counts = None
    if feats is not None and feats.shape[1] > 2:  # third column = feature type (10x convention)
        types = feats[2].astype(str).tolist()
        keep = [i for i, t in enumerate(types) if t == "Gene Expression"]
        controls = [genes[i] for i, t in enumerate(types) if t != "Gene Expression"]
        ctrl_counts = _ctrl_sum(X, [i for i, t in enumerate(types) if t != "Gene Expression"])
        X = X[:, keep]
        genes = [genes[i] for i in keep]
    X, genes, more, more_counts = _split_controls(genes, X)
    return Loaded(X=X, genes=genes, cells=cells, controls=controls + more, control_counts=_add(ctrl_counts, more_counts))


def read_h5ad(s: Sample) -> Loaded:
    ad = _need("anndata")
    import scipy.sparse as sp
    a = ad.read_h5ad(s.files["h5ad"])
    X = a.layers["counts"] if "counts" in a.layers else (a.raw.X if a.raw is not None and a.raw.shape == a.shape else a.X)
    X = sp.csr_matrix(X)
    genes = a.var_names.astype(str).tolist()
    # CELLxGENE and many atlases index genes by Ensembl ID and keep symbols in a column.
    for col in ("feature_name", "gene_symbols", "gene_symbol", "gene_name", "symbol", "gene_short_name"):
        if col in a.var.columns:
            genes = a.var[col].astype(str).tolist()
            break
    X, genes, controls, ctrl_counts = _split_controls(genes, X)
    ld = Loaded(X=X, genes=genes, cells=a.obs_names.astype(str).tolist(), controls=controls, obs=a.obs.copy(),
                control_counts=ctrl_counts)
    pd = _need("pandas")
    for key in ("spatial", "X_spatial", "spatial_coords"):
        if key in a.obsm:
            xy = a.obsm[key]
            ld.coords = pd.DataFrame(xy[:, :2], index=a.obs_names.astype(str), columns=["x", "y"])
            break
    ld.info["obsm_keys"] = list(a.obsm.keys())
    ld.info["layers"] = list(a.layers.keys())
    return ld


def read_geomx(s: Sample) -> Loaded:
    _need("pandas")
    from .geomx import assemble
    X, genes, aois, controls, obs, coords, info = assemble(
        s.geomx.get("dcc", []), s.geomx.get("pkc", []), s.geomx.get("matrix", []), s.geomx.get("annotation", []))
    info["n_dcc_files"] = len(s.geomx.get("dcc", []))
    return Loaded(X=X, genes=list(genes), cells=list(aois), controls=list(controls), coords=coords, obs=obs, info=info)


SPATIAL_LAYOUTS = {"Xenium", "Visium", "Visium HD", "MERSCOPE", "CosMx", "GeoMx"}
READERS = {"Xenium": read_xenium, "Visium": read_visium, "Visium HD": read_visium,
           "10x Chromium": lambda s: read_10x_h5(s.files["tenx_h5"]), "GeoMx": read_geomx,
           "MERSCOPE": read_merscope, "CosMx": read_cosmx, "AnnData": read_h5ad, "10x MTX": read_mtx}


def load(s: Sample) -> Loaded:
    return READERS[s.platform](s)


# ---------------------------------------------------------------- metrics

def _annotations(ld: Loaded, s: Sample) -> List[Dict[str, Any]]:
    pd = _need("pandas")
    found = []

    def check(df, origin):
        for col in df.columns:
            if not ANNOTATION_COL.search(str(col)):
                continue
            series = df[col]
            if pd.api.types.is_float_dtype(series) and series.nunique() > 200:
                continue  # continuous score, not a label
            if str(col).endswith("_ontology_term_id"):
                continue  # the readable label column next to it is reported instead
            vc = series.dropna().astype(str).value_counts()
            if 1 < len(vc) <= 500:
                found.append({"source": origin, "column": str(col), "n_categories": int(len(vc)),
                              "examples": [str(u) for u in vc.index[:8]],
                              "counts": {str(k): int(v) for k, v in vc.head(25).items()}})

    if ld.obs is not None:
        check(ld.obs, "cell metadata")
    for t in s.extra_tables:
        try:
            sep = "\t" if ".tsv" in t.name.lower() else ","
            check(pd.read_csv(t, sep=sep, nrows=50000, **_comp(t)), t.name)
        except Exception:
            continue
    return found


def measure(ld: Loaded) -> Dict[str, Any]:
    np = _need("numpy")
    X = ld.X
    n_cells, n_genes = X.shape
    counts = np.asarray(X.sum(axis=1)).ravel()
    genes_per_cell = np.diff(X.indptr) if hasattr(X, "indptr") else (X > 0).sum(axis=1)
    nnz = X.nnz
    sample = X.data[: min(len(X.data), 200000)]
    is_int = bool(len(sample) == 0 or np.allclose(sample, np.round(sample)))
    gene_totals = np.asarray(X.sum(axis=0)).ravel()
    top = np.argsort(gene_totals)[::-1][:10]
    return {
        "n_cells": int(n_cells),
        "n_genes": int(n_genes),
        "n_control_probes": len(ld.controls),
        "expression": "raw counts" if is_int else "normalized / non-integer values",
        "median_counts_per_cell": float(np.median(counts)) if n_cells else 0.0,
        "mean_counts_per_cell": float(counts.mean()) if n_cells else 0.0,
        "median_genes_per_cell": float(np.median(genes_per_cell)) if n_cells else 0.0,
        "cells_with_zero_counts": int((counts == 0).sum()),
        "sparsity": round(1 - nnz / float(n_cells * n_genes), 4) if n_cells and n_genes else None,
        "total_transcripts": float(counts.sum()),
        "top_genes": [ld.genes[i] for i in top if gene_totals[i] > 0],
    }


def inspect_sample(s: Sample) -> Dict[str, Any]:
    report: Dict[str, Any] = {
        "sample": s.label,
        "folder": str(s.folder),
        "platform": s.platform,
        "files": {k: str(v) for k, v in s.files.items()},
        "warnings": [],
    }
    ld = load(s)
    report.update(measure(ld))
    report["gene_panel"] = ld.genes
    report["control_probes"] = ld.controls[:200]
    report["spatial_coordinates"] = ld.coords is not None
    if ld.coords is not None:
        c = ld.coords
        report["coordinate_range"] = {"x": [float(c["x"].min()), float(c["x"].max())],
                                      "y": [float(c["y"].min()), float(c["y"].max())]}
        matched = len(set(c.index.astype(str)) & set(ld.cells))
        if matched < 0.9 * len(ld.cells):
            report["warnings"].append(f"Only {matched:,} of {len(ld.cells):,} cells have coordinates.")
    elif s.platform == "GeoMx":
        report["warnings"].append("No ROI coordinates found (GeoMx stores them, if at all, in the annotation sheet).")
    elif s.platform in SPATIAL_LAYOUTS:
        report["warnings"].append("No spatial coordinates found next to the expression matrix.")
    report["unit"] = "AOIs" if s.platform == "GeoMx" else "cells"
    for key in ("warning", "annotation_warning"):
        if ld.info.get(key):
            report["warnings"].append(ld.info[key])
    report["modality"] = "spatial" if ld.coords is not None or s.platform in SPATIAL_LAYOUTS else "single-cell"
    report["annotations"] = _annotations(ld, s)
    report["platform_info"] = ld.info
    if s.platform == "Xenium" and "panel_organism" in ld.info:
        report["species"] = ld.info["panel_organism"]
    if s.platform == "Xenium" and "panel_tissue_type" in ld.info:
        report["tissue"] = ld.info["panel_tissue_type"]
    if report["n_cells"] == 0:
        report["warnings"].append("Matrix has no cells.")
    if report["median_counts_per_cell"] < 10 and report["n_cells"] and s.platform != "GeoMx":
        report["warnings"].append("Very low counts per cell; check the data or segmentation.")
    return report


def inspect_path(root: Path) -> Dict[str, Any]:
    samples = discover(Path(root))
    out: Dict[str, Any] = {"path": str(root), "samples": [], "errors": []}
    if not samples:
        out["errors"].append("No files this tool can check here yet. It checks spatial, single-cell and GeoMx data; "
                             "cancer genomics downloads (GDC, cBioPortal) are saved but not checked.")
    for s in samples:
        try:
            out["samples"].append(inspect_sample(s))
        except Exception as exc:
            out["errors"].append(f"{s.label}: {exc}")
    return out


def best_annotation(annotations: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The column most likely to hold cell-type labels."""
    if not annotations:
        return None
    def rank(a):
        col = a["column"].lower().replace(".", "_").replace(" ", "_")
        if col in ("cell_type", "celltype", "cell_types"):
            return 0
        if "cell_type" in col or "celltype" in col:
            return 1
        if "annot" in col or "label" in col:
            return 2
        return 3  # clusters
    return sorted(annotations, key=rank)[0]


def apply_to_dataset(ds: Dataset, report: Dict[str, Any]) -> None:
    """Replace inferred metadata with verified values from the files."""
    samples = report.get("samples", [])
    if not samples:
        return
    platforms = sorted({s["platform"] for s in samples if s["platform"] not in ("AnnData", "10x MTX")})
    note = f"measured from {len(samples)} sample(s)"
    if platforms:
        ds.set("platform", platforms, VERIFIED, note)
    ds.set("modality", sorted({s.get("modality", "spatial") for s in samples}), VERIFIED, note)
    best = [best_annotation(s["annotations"]) for s in samples]
    best = [b for b in best if b]
    if best:
        ds.set("n_cell_types", max(b["n_categories"] for b in best), VERIFIED, f"column '{best[0]['column']}'")
    ds.set("n_samples", len(samples), VERIFIED, note)
    cell_samples = [s for s in samples if s.get("unit", "cells") == "cells"]
    if cell_samples:
        ds.set("n_cells", sum(s["n_cells"] for s in cell_samples), VERIFIED, note)
    region_samples = [s for s in samples if s.get("unit") == "AOIs"]
    if region_samples:
        ds.set("n_regions", sum(s["n_cells"] for s in region_samples), VERIFIED, note + " (GeoMx AOIs)")
    ds.set("n_genes", max(s["n_genes"] for s in samples), VERIFIED, note)
    ds.set("annotations", any(s["annotations"] for s in samples), VERIFIED, note)
    ds.set("spatial_coordinates", all(s["spatial_coordinates"] for s in samples), VERIFIED, note)
    ds.set("expression", sorted({s["expression"] for s in samples}), VERIFIED, note)
    from . import vocab
    species = [vocab.find_first(str(s["species"]), vocab.SPECIES) or str(s["species"])
               for s in samples if s.get("species")]
    if species:
        ds.set("species", sorted(set(species)), VERIFIED, "from experiment.xenium")
