"""One-click quality control for spatial and single-cell samples.

For each sample in a folder: per-cell QC metrics, standard filters with
platform-appropriate defaults, outlier flags, figures, a filtered ``.h5ad``
and one self-contained HTML report covering every sample.

Per-cell metrics (stored in ``obs`` with a ``qc_`` prefix):

* ``qc_total_counts``  transcripts (or UMIs) per cell
* ``qc_n_genes``       genes detected per cell
* ``qc_pct_control``   % of the cell's counts from negative-control / blank probes
* ``qc_pct_mito``      % from mitochondrial genes (whole-transcriptome data only)
* ``qc_area``          cell area or volume, when the platform reports it
* ``qc_pass``          kept by every rule; ``qc_fail`` names the rules that removed it

Rules: minimum counts and genes (platform defaults below, editable), maximum
control-probe and mitochondrial percentages, and robust outliers: cells whose
counts or area lie more than 5 median absolute deviations from the median on a
log scale (often merged or broken segmentation). Thresholds are reported in
the output so the filtering can be described in a methods section.
"""
from __future__ import annotations

import base64
import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .inspector import Loaded, Sample

TARGETED = 1500  # fewer genes than this = a targeted in-situ panel, not whole transcriptome

DEFAULTS: Dict[str, Dict[str, float]] = {
    "Xenium": {"min_counts": 10, "min_genes": 3, "max_pct_control": 5},
    "CosMx": {"min_counts": 20, "min_genes": 5, "max_pct_control": 5},
    "MERSCOPE": {"min_counts": 10, "min_genes": 3, "max_pct_control": 5},
    "Visium": {"min_counts": 200, "min_genes": 100, "max_pct_mito": 30},
    "Visium HD": {"min_counts": 20, "min_genes": 10, "max_pct_mito": 30},
    "whole transcriptome": {"min_counts": 500, "min_genes": 200, "max_pct_mito": 20},
    "targeted": {"min_counts": 10, "min_genes": 3, "max_pct_control": 5},
}
AREA_COLUMNS = ("cell_area", "area", "Area", "volume", "Area.um2", "cell_volume")
MAD_K = 5.0


def thresholds_for(platform: str, n_genes: int, overrides: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    if platform in DEFAULTS:
        t = dict(DEFAULTS[platform])
    else:
        t = dict(DEFAULTS["targeted" if n_genes < TARGETED else "whole transcriptome"])
    t["outlier_mads"] = MAD_K
    for k, v in (overrides or {}).items():
        if v is not None and v != "":
            t[k] = float(v)
    return t


def _mad_bounds(values, k: float = MAD_K):
    import numpy as np
    v = np.log1p(values[values > 0])
    if len(v) < 20:
        return None
    med = float(np.median(v))
    mad = float(np.median(np.abs(v - med))) * 1.4826
    if mad == 0:
        return None
    return float(np.expm1(med - k * mad)), float(np.expm1(med + k * mad))


def metrics(ld: Loaded) -> Dict[str, Any]:
    import numpy as np
    X = ld.X
    counts = np.asarray(X.sum(axis=1)).ravel().astype(float)
    n_genes = np.diff(X.indptr) if hasattr(X, "indptr") else np.asarray((X > 0).sum(axis=1)).ravel()
    out: Dict[str, Any] = {"total_counts": counts, "n_genes": n_genes.astype(float)}
    if ld.control_counts is not None:
        ctrl = np.asarray(ld.control_counts, dtype=float).ravel()
        if len(ctrl) == len(counts):
            out["pct_control"] = 100 * ctrl / np.maximum(counts + ctrl, 1)
    obs = None
    if ld.obs is not None:
        obs = ld.obs.copy()
        obs.index = obs.index.astype(str)
        obs = obs[~obs.index.duplicated()].reindex(ld.cells)
    if obs is not None and "pct_control" not in out:  # Xenium cells table, CosMx metadata
        cols = [c for c in obs.columns if any(w in c.lower() for w in ("control_probe_counts", "control_codeword",
                                                                      "unassigned_codeword", "negprobe", "negcontrol"))]
        if cols:
            ctrl = obs[cols].apply(lambda s: s.astype(float)).fillna(0).sum(axis=1).to_numpy()
            out["pct_control"] = 100 * ctrl / np.maximum(counts + ctrl, 1)
    mito = [i for i, g in enumerate(ld.genes) if g.upper().startswith("MT-")]
    if len(ld.genes) >= TARGETED and mito:
        out["pct_mito"] = 100 * np.asarray(X[:, mito].sum(axis=1)).ravel() / np.maximum(counts, 1)
    if obs is not None:
        col = next((c for c in AREA_COLUMNS if c in obs.columns), None)
        if col:
            area = obs[col].astype(float).to_numpy()
            if np.isfinite(area).sum() > 0.5 * len(area):
                out["area"] = area
                out["area_name"] = col
    return out


def apply_rules(m: Dict[str, Any], t: Dict[str, Any]):
    """Boolean keep-mask and, per rule, how many cells it removes."""
    import numpy as np
    n = len(m["total_counts"])
    fail = {}
    fail["too few counts"] = m["total_counts"] < t["min_counts"]
    fail["too few genes"] = m["n_genes"] < t["min_genes"]
    if "pct_control" in m and "max_pct_control" in t:
        fail["high control-probe signal"] = m["pct_control"] > t["max_pct_control"]
    if "pct_mito" in m and "max_pct_mito" in t:
        fail["high mitochondrial %"] = m["pct_mito"] > t["max_pct_mito"]
    bounds = _mad_bounds(m["total_counts"], t["outlier_mads"])
    if bounds:
        fail["unusually high counts (possible merged cells)"] = m["total_counts"] > bounds[1]
    if "area" in m:
        a = np.nan_to_num(m["area"], nan=0.0)
        b = _mad_bounds(a, t["outlier_mads"])
        if b:
            fail["unusual cell size"] = (a > 0) & ((a < b[0]) | (a > b[1]))
    keep = np.ones(n, dtype=bool)
    for mask in fail.values():
        keep &= ~mask
    reasons = [";".join(name for name, mask in fail.items() if mask[i]) for i in range(n)] if n <= 2_000_000 else []
    return keep, {k: int(v.sum()) for k, v in fail.items()}, reasons


LABELS = {"total_counts": "Transcripts per cell", "n_genes": "Genes per cell", "pct_control": "% control probes",
          "pct_mito": "% mitochondrial", "area": "Cell size"}
LOG_METRICS = {"total_counts", "n_genes", "area"}
THRESH = {"total_counts": "min_counts", "n_genes": "min_genes", "pct_control": "max_pct_control",
          "pct_mito": "max_pct_mito"}
KEPT, REMOVED, BODY = "#9fbfc3", "#c0392b", "#3a7d85"


def _violin(ax, groups, key, t=None, names=None, keeps=None):
    """One QC metric as violins (one per group), with dots for a sample of cells and the threshold line.
    Counts, genes and size are drawn on a log scale, as is usual for these metrics."""
    import numpy as np
    log = key in LOG_METRICS
    rng = np.random.default_rng(0)
    data = []
    for v in groups:
        v = np.asarray(v, dtype=float)
        v = v[np.isfinite(v)]
        data.append(np.log10(v[v > 0]) if log else v)
    pos = np.arange(1, len(data) + 1)
    ok = [d if len(d) > 1 else np.array([0.0, 0.0]) for d in data]
    parts = ax.violinplot(ok, positions=pos, widths=0.8, showextrema=False)
    for b in parts["bodies"]:
        b.set_facecolor(BODY)
        b.set_alpha(0.55)
        b.set_edgecolor("none")
    for g, (p, v) in enumerate(zip(pos, groups)):
        v = np.asarray(v, dtype=float)
        idx = rng.choice(len(v), min(len(v), 2500), replace=False) if len(v) else []
        k = np.asarray(keeps[g])[idx] if keeps is not None else np.ones(len(idx), bool)
        y = v[idx]
        y = np.where(y > 0, np.log10(np.maximum(y, 1e-9)), np.nan) if log else y
        x = p + rng.uniform(-0.28, 0.28, len(idx))
        ax.scatter(x[k], y[k], s=1.2, c=KEPT, linewidths=0, rasterized=True)
        ax.scatter(x[~k], y[~k], s=2.5, c=REMOVED, linewidths=0, rasterized=True)
        med = np.nanmedian(np.asarray(data[g])) if len(data[g]) else None
        if med is not None:
            ax.hlines(med, p - 0.3, p + 0.3, color="#1d2b2e", lw=1.5)
    if t and THRESH.get(key) in t:
        thr = t[THRESH[key]]
        ax.axhline(np.log10(thr) if log and thr > 0 else thr, color=REMOVED, lw=1.2, ls="--")
    if log:
        lo, hi = ax.get_ylim()
        ticks = [x for x in range(int(np.floor(lo)), int(np.ceil(hi)) + 1)]
        ax.set_yticks(ticks)
        ax.set_yticklabels([f"{10 ** x:,.0f}" if x >= 0 else f"{10 ** x:g}" for x in ticks])
    ax.set_xticks(pos)
    ax.set_xticklabels(names or [""] * len(pos), rotation=30 if names and len(names) > 3 else 0, ha="right" if names and len(names) > 3 else "center", fontsize=8)
    ax.set_title(LABELS.get(key, key), fontsize=10)
    ax.spines[["top", "right"]].set_visible(False)


def _figures(stem: str, m: Dict[str, Any], t: Dict[str, Any], keep, ld: Loaded, out_dir: Path) -> List[Path]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    keys = [k for k in ("total_counts", "n_genes", "pct_control", "pct_mito", "area") if k in m]
    fig, axes = plt.subplots(1, len(keys), figsize=(2.6 * len(keys), 3.6))
    for ax, key in zip(np.atleast_1d(axes), keys):
        _violin(ax, [m[key]], key, t, keeps=[keep])
    fig.suptitle(f"{stem}: {int(keep.sum()):,} of {len(keep):,} cells kept "
                 f"(dots: sample of cells, red = removed; dashed line: threshold; black bar: median)", fontsize=9)
    fig.tight_layout()
    paths = [out_dir / f"{stem}_qc_violins.png"]
    fig.savefig(paths[0], dpi=120)
    plt.close(fig)
    if ld.coords is not None:
        xy = ld.coords.copy()
        xy.index = xy.index.astype(str)
        xy = xy[~xy.index.duplicated()].reindex(ld.cells)
        ok = xy["x"].notna().to_numpy()
        if ok.any():
            idx = np.where(ok)[0]
            if len(idx) > 150_000:
                idx = np.sort(np.random.default_rng(0).choice(idx, 150_000, replace=False))
            fig, ax = plt.subplots(figsize=(6.5, 6))
            k = keep[idx]
            s = max(0.15, 15000 / max(len(idx), 1))
            ax.scatter(xy["x"].to_numpy()[idx][k], xy["y"].to_numpy()[idx][k], s=s, c=KEPT, linewidths=0,
                       rasterized=True, label="kept")
            ax.scatter(xy["x"].to_numpy()[idx][~k], xy["y"].to_numpy()[idx][~k], s=s * 3, c=REMOVED, linewidths=0,
                       rasterized=True, label="removed")
            ax.set_aspect("equal")
            ax.invert_yaxis()
            ax.set_xticks([])
            ax.set_yticks([])
            from matplotlib.lines import Line2D
            ax.legend(handles=[Line2D([], [], marker="o", ls="", color=KEPT, markersize=5, label="kept"),
                               Line2D([], [], marker="o", ls="", color=REMOVED, markersize=5, label="removed")],
                      loc="upper right", fontsize=8)
            ax.set_title(f"{stem}: where removed cells are", fontsize=10)
            fig.tight_layout()
            p = out_dir / f"{stem}_qc_spatial.png"
            fig.savefig(p, dpi=110)
            plt.close(fig)
            paths.append(p)
    return paths


def combined_violins(results: List[Dict[str, Any]], out_dir: Path) -> Optional[Path]:
    """With several samples: one figure comparing them, metric by metric (before filtering)."""
    done = [r for r in results if r.get("_sample_metrics")]
    if len(done) < 2:
        return None
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    keys = [k for k in ("total_counts", "n_genes", "pct_control", "pct_mito", "area")
            if any(k in r["_sample_metrics"] for r in done)]
    fig, axes = plt.subplots(1, len(keys), figsize=(max(2.6, 0.7 * len(done) + 1.2) * len(keys), 3.8))
    import numpy as np
    for ax, key in zip(np.atleast_1d(axes), keys):
        groups = [r["_sample_metrics"].get(key, []) for r in done]
        keeps = [r["_sample_metrics"]["keep"] for r in done]
        _violin(ax, groups, key, None, names=[r["sample"] for r in done], keeps=keeps)
    fig.suptitle("All samples, before filtering (red dots: cells removed)", fontsize=10)
    fig.tight_layout()
    path = out_dir / "all_samples_qc_violins.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def run_qc(sample: Sample, ld: Loaded, out_dir: Path, overrides: Optional[Dict[str, float]] = None,
           write_h5ad: bool = True, keep_all: bool = False,
           step=lambda text: None) -> Dict[str, Any]:
    """QC one sample. Writes the filtered .h5ad (and, with ``keep_all``, every cell with its QC flags)."""
    import numpy as np
    stem = sample.prefix.strip("_-. ") or sample.folder.name
    out_dir.mkdir(parents=True, exist_ok=True)
    if sample.platform == "GeoMx":
        return {"sample": stem, "platform": sample.platform, "skipped": "GeoMx data are regions, not cells; "
                "per-cell QC doesn't apply. See the inspection report instead."}
    t = thresholds_for(sample.platform, len(ld.genes), overrides)
    step("computing QC metrics")
    m = metrics(ld)
    keep, removed_by, reasons = apply_rules(m, t)
    med = lambda v, mask=None: float(np.median(v if mask is None else v[mask])) if len(v) and (mask is None or mask.any()) else 0.0  # noqa: E731
    res: Dict[str, Any] = {
        "sample": stem, "platform": sample.platform, "folder": str(sample.folder), "thresholds": t,
        "n_cells": int(len(keep)), "n_kept": int(keep.sum()), "n_genes": len(ld.genes),
        "pct_removed": round(100 * (1 - keep.mean()), 1) if len(keep) else 0.0,
        "removed_by": removed_by,
        "median_counts": med(m["total_counts"]), "median_counts_kept": med(m["total_counts"], keep),
        "median_genes": med(m["n_genes"]), "median_genes_kept": med(m["n_genes"], keep),
        "metrics_available": [k for k in ("pct_control", "pct_mito", "area") if k in m],
        "warnings": [],
    }
    if "pct_control" in m:
        res["median_pct_control"] = round(med(m["pct_control"]), 2)
    if res["pct_removed"] > 30:
        res["warnings"].append(f"{res['pct_removed']}% of cells were removed; check the thresholds or the data.")
    if sample.platform in ("Xenium", "CosMx", "MERSCOPE") and res["median_counts"] < 20:
        res["warnings"].append("Median counts per cell are low for this platform; segmentation or tissue quality "
                               "may be poor.")
    step("drawing QC plots")
    try:
        res["figures"] = [str(p) for p in _figures(stem, m, t, keep, ld, out_dir)]
    except ImportError:
        res["figures"] = []
    rng = np.random.default_rng(1)
    pick = np.sort(rng.choice(len(keep), min(len(keep), 20000), replace=False)) if len(keep) else []
    res["_sample_metrics"] = {k: np.asarray(m[k], dtype=float)[pick] for k in
                              ("total_counts", "n_genes", "pct_control", "pct_mito", "area") if k in m}
    res["_sample_metrics"]["keep"] = keep[pick]
    step("writing the filtered .h5ad (the slowest step for big samples)")
    if write_h5ad:
        from .analysis import to_anndata
        adata = to_anndata(ld, sample)
        for k in ("total_counts", "n_genes", "pct_control", "pct_mito", "area"):
            if k in m:
                adata.obs[f"qc_{k}"] = np.asarray(m[k], dtype="float32")
        adata.obs["qc_pass"] = keep
        if reasons:
            adata.obs["qc_fail"] = reasons
        adata.uns["omicscout_qc"] = {"thresholds": t, "removed_by": removed_by,
                                     "date": datetime.now().isoformat(timespec="seconds")}
        h5 = out_dir / "h5ad"
        h5.mkdir(exist_ok=True)
        filt = h5 / f"{stem}_filtered.h5ad"
        adata[keep].copy().write_h5ad(filt, compression="lzf")  # lzf: several times faster than gzip
        res["h5ad_filtered"] = str(filt)
        if keep_all:
            full = h5 / f"{stem}_all_cells.h5ad"
            adata.write_h5ad(full, compression="lzf")
            res["h5ad_all"] = str(full)
    return res


# ---------------------------------------------------------------- report

def _img(path: str) -> str:
    try:
        data = base64.b64encode(Path(path).read_bytes()).decode()
    except OSError:
        return ""
    return f'<img src="data:image/png;base64,{data}" style="max-width:100%">'


def methods_text(results: List[Dict[str, Any]]) -> str:
    """A sentence for a methods section describing the filtering that was applied."""
    done = [r for r in results if "thresholds" in r]
    if not done:
        return ""
    parts = []
    for r in done:
        t = r["thresholds"]
        rules = [f"fewer than {t['min_counts']:g} transcripts", f"fewer than {t['min_genes']:g} detected genes"]
        if "max_pct_control" in t and "pct_control" in r["metrics_available"]:
            rules.append(f"more than {t['max_pct_control']:g}% of counts from negative-control probes")
        if "max_pct_mito" in t and "pct_mito" in r["metrics_available"]:
            rules.append(f"more than {t['max_pct_mito']:g}% mitochondrial counts")
        rules.append(f"total counts{' or cell area' if 'area' in r['metrics_available'] else ''} more than "
                     f"{t['outlier_mads']:g} median absolute deviations from the median (log scale)")
        parts.append(f"{r['sample']} ({r['platform']}): cells with " + ", ".join(rules[:-1]) + f", or {rules[-1]} "
                     f"were removed, keeping {r['n_kept']:,} of {r['n_cells']:,} cells.")
    return " ".join(parts)


def write_html(out_dir: Path, results: List[Dict[str, Any]], folder: Path) -> Path:
    rows = []
    for r in results:
        if "skipped" in r:
            rows.append(f"<tr><td>{html.escape(r['sample'])}</td><td>{html.escape(r['platform'])}</td>"
                        f"<td colspan=6>{html.escape(r['skipped'])}</td></tr>")
            continue
        rows.append(
            f"<tr><td>{html.escape(r['sample'])}</td><td>{html.escape(r['platform'])}</td>"
            f"<td>{r['n_cells']:,}</td><td>{r['n_kept']:,}</td><td>{r['pct_removed']}%</td>"
            f"<td>{r['median_counts']:.0f} → {r['median_counts_kept']:.0f}</td>"
            f"<td>{r['median_genes']:.0f} → {r['median_genes_kept']:.0f}</td>"
            f"<td>{'⚠ ' + html.escape(' '.join(r['warnings'])) if r['warnings'] else 'OK'}</td></tr>")
    sections = []
    for r in results:
        if "skipped" in r:
            continue
        rem = "".join(f"<li>{html.escape(k)}: {v:,} cells</li>" for k, v in r["removed_by"].items())
        thr = ", ".join(f"{html.escape(k)} = {v:g}" for k, v in r["thresholds"].items())
        files = "".join(f"<li><code>{html.escape(r[k])}</code></li>" for k in ("h5ad_filtered", "h5ad_all") if r.get(k))
        sections.append(f"""<h2>{html.escape(r['sample'])} <small>{html.escape(r['platform'])} · {r['n_genes']:,} genes</small></h2>
<p>Thresholds: {thr}</p><p>Removed (a cell can fail several rules):</p><ul>{rem}</ul>
{''.join(_img(f) for f in r.get('figures', []))}
<p>Files:</p><ul>{files}</ul>""")
    py = ("import scanpy as sc\nadata = sc.read_h5ad(r\"…_filtered.h5ad\")  # QC metrics in adata.obs['qc_*'], "
          "positions in adata.obsm['spatial']")
    r_code = ("library(zellkonverter)  # or: library(anndata)\nsce <- readH5AD(\"…_filtered.h5ad\")\n"
              "seu <- Seurat::as.Seurat(sce, counts = \"X\", data = NULL)")
    doc = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>QC report: {html.escape(folder.name)}</title>
<style>body{{font-family:system-ui,Segoe UI,Arial,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#1d2b2e}}
table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{border-bottom:1px solid #dde5e6;padding:6px 8px;text-align:left}}
th{{background:#eef4f5}}h2 small{{color:#677;font-weight:400;font-size:14px}}code,pre{{background:#f3f6f7;padding:2px 5px;border-radius:4px}}
pre{{padding:10px;overflow:auto}}.m{{color:#677;font-size:13px}}</style></head><body>
<h1>QC report</h1><p class="m">{html.escape(str(folder))} · {datetime.now():%Y-%m-%d %H:%M} · made with OmicScout</p>
<table><tr><th>Sample</th><th>Platform</th><th>Cells</th><th>Kept</th><th>Removed</th><th>Median counts (before → after)</th>
<th>Median genes</th><th>Notes</th></tr>{''.join(rows)}</table>
<h2>For your methods section</h2><p>{html.escape(methods_text(results))}</p>
{''.join(sections)}
<h2>Using the files</h2><p>Python:</p><pre>{html.escape(py)}</pre><p>R:</p><pre>{html.escape(r_code)}</pre>
</body></html>"""
    path = out_dir / "qc_report.html"
    path.write_text(doc, encoding="utf-8")
    (out_dir / "qc_summary.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    return path
