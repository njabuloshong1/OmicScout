"""Turn inspected samples into analysis-ready files and figures.

* ``to_h5ad``   - AnnData with raw counts in X, coordinates in ``obsm['spatial']``
                  and per-cell metadata (including any annotations) in ``obs``.
                  Works with Scanpy, Squidpy and most annotation tools.
* ``qc_figures`` - spatial map, counts / genes per cell histograms (matplotlib).
* ``cluster``    - optional PCA, neighbors, Leiden and UMAP with Scanpy.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from .inspector import Loaded, Sample, load


def to_anndata(ld: Loaded, sample: Optional[Sample] = None):
    try:
        import anndata as ad
        import pandas as pd
    except ImportError as exc:
        raise ImportError('Conversion needs anndata: pip install "spatial-data-agent[analysis]"') from exc
    obs = pd.DataFrame(index=pd.Index(ld.cells, name="cell_id").astype(str))
    if ld.obs is not None:
        meta = ld.obs.copy()
        meta.index = meta.index.astype(str)
        meta = meta[~meta.index.duplicated()]
        obs = obs.join(meta, how="left")
    for col in obs.columns:  # h5ad can't store mixed object columns
        if obs[col].dtype == object:
            obs[col] = obs[col].astype(str)
    adata = ad.AnnData(X=ld.X.astype("float32"), obs=obs, var=pd.DataFrame(index=pd.Index(ld.genes, name="gene")))
    adata.var_names_make_unique()
    if ld.coords is not None:
        xy = ld.coords.copy()
        xy.index = xy.index.astype(str)
        xy = xy[~xy.index.duplicated()].reindex(adata.obs_names)
        adata.obsm["spatial"] = xy[["x", "y"]].to_numpy(dtype="float64")
    adata.uns["spatial_data_agent"] = {
        "platform": sample.platform if sample else "unknown",
        "source_files": {k: str(v) for k, v in (sample.files.items() if sample else [])},
        "control_probes": list(ld.controls),
        "platform_info": {k: str(v) for k, v in ld.info.items()},
    }
    return adata


def to_h5ad(sample: Sample, out_dir: Path, ld: Optional[Loaded] = None) -> Path:
    ld = ld or load(sample)
    adata = to_anndata(ld, sample)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = (sample.prefix.strip("_-. ") or sample.folder.name) + ".h5ad"
    path = out_dir / name
    adata.write_h5ad(path, compression="gzip")
    return path


def qc_figures(sample: Sample, out_dir: Path, ld: Optional[Loaded] = None) -> List[Path]:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
    except ImportError as exc:
        raise ImportError('Figures need matplotlib: pip install "spatial-data-agent[standard]"') from exc
    ld = ld or load(sample)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = sample.prefix.strip("_-. ") or sample.folder.name
    counts = np.asarray(ld.X.sum(axis=1)).ravel()
    genes = np.diff(ld.X.indptr)
    paths = []

    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6))
    axes[0].hist(counts, bins=60, color="#3a6ea5")
    axes[0].set_xlabel("transcripts per cell"); axes[0].set_ylabel("cells")
    axes[1].hist(genes, bins=60, color="#5a9e6f")
    axes[1].set_xlabel("genes detected per cell")
    fig.suptitle(f"{stem} · {sample.platform} · {len(ld.cells):,} cells · {len(ld.genes):,} genes")
    fig.tight_layout()
    p = out_dir / f"{stem}_qc_histograms.png"
    fig.savefig(p, dpi=130); plt.close(fig); paths.append(p)

    if ld.coords is not None:
        xy = ld.coords.copy()
        xy.index = xy.index.astype(str)
        xy = xy[~xy.index.duplicated()]
        order = {c: i for i, c in enumerate(ld.cells)}
        common = [c for c in xy.index if c in order]
        if common:
            idx = [order[c] for c in common]
            fig, ax = plt.subplots(figsize=(7, 7))
            sc = ax.scatter(xy.loc[common, "x"], xy.loc[common, "y"], c=np.log1p(counts[idx]),
                            s=max(0.2, 20000 / max(len(common), 1)), cmap="viridis", linewidths=0, rasterized=True)
            ax.set_aspect("equal"); ax.invert_yaxis(); ax.set_xticks([]); ax.set_yticks([])
            fig.colorbar(sc, ax=ax, shrink=0.7, label="log1p transcripts per cell")
            ax.set_title(f"{stem}: tissue map")
            fig.tight_layout()
            p = out_dir / f"{stem}_spatial_counts.png"
            fig.savefig(p, dpi=130); plt.close(fig); paths.append(p)
    return paths


def cluster(adata, out_dir: Path, stem: str) -> Dict[str, object]:
    """Standard Scanpy workflow; returns cluster sizes. Needs the 'plots' extra."""
    try:
        import scanpy as sc
    except ImportError as exc:
        raise ImportError('Clustering needs scanpy: pip install "spatial-data-agent[plots]"') from exc
    ad = adata.copy()
    sc.pp.filter_cells(ad, min_counts=10)
    ad.layers["counts"] = ad.X.copy()
    sc.pp.normalize_total(ad)
    sc.pp.log1p(ad)
    sc.pp.pca(ad, n_comps=min(30, ad.n_vars - 1, ad.n_obs - 1))
    sc.pp.neighbors(ad)
    sc.tl.leiden(ad, flavor="igraph", n_iterations=2, directed=False)
    sc.tl.umap(ad)
    out_dir.mkdir(parents=True, exist_ok=True)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig = sc.pl.umap(ad, color="leiden", return_fig=True, show=False)
    fig.savefig(out_dir / f"{stem}_umap_leiden.png", dpi=130); plt.close(fig)
    if "spatial" in ad.obsm:
        fig = sc.pl.embedding(ad, basis="spatial", color="leiden", return_fig=True, show=False)
        fig.savefig(out_dir / f"{stem}_spatial_leiden.png", dpi=130); plt.close(fig)
    return {"n_clusters": int(ad.obs["leiden"].nunique()),
            "cluster_sizes": ad.obs["leiden"].value_counts().to_dict()}
