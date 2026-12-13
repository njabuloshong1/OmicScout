"""End-to-end steps shared by the command line and the web interface."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import download as dl
from . import inspector, report
from .catalog import Catalog
from .models import Dataset


def analyze_folder(folder: Path, catalog: Optional[Catalog] = None, ds: Optional[Dataset] = None,
                   convert: bool = False, figures: bool = False, cluster: bool = False, qc: bool = False,
                   qc_thresholds: Optional[Dict[str, float]] = None,
                   log: Callable[[str], None] = print) -> Dict[str, Any]:
    """Inspect a folder, record verified metadata, optionally convert and plot. Returns paths."""
    folder = Path(folder)
    log(f"Inspecting {folder} ...")
    insp = inspector.inspect_path(folder)
    for s in insp["samples"]:
        log(f"  {s['sample']}: {s['platform']}, {s['n_cells']:,} cells, {s['n_genes']:,} genes, "
            f"annotations: {len(s['annotations'])}")
    for err in insp["errors"]:
        log(f"  ! {err}")

    out_dir = folder / "omicscout_report"
    h5ads: List[Path] = []
    figs: List[Path] = []
    qc_results: List[Dict[str, Any]] = []
    qc_report = None
    if convert or figures or cluster or qc:
        for sample in inspector.discover(folder):
            try:
                ld = inspector.load(sample)
            except Exception as exc:
                log(f"  ! could not load {sample.label}: {exc}")
                continue
            if qc:
                from .qc import run_qc
                log(f"  QC on {sample.label} ...")
                r = run_qc(sample, ld, out_dir / "qc", qc_thresholds)
                qc_results.append(r)
                if "skipped" in r:
                    log(f"  {r['skipped']}")
                else:
                    log(f"  QC: kept {r['n_kept']:,} of {r['n_cells']:,} cells ({r['pct_removed']}% removed)"
                        + "".join(f"\n    - {k}: {v:,}" for k, v in r["removed_by"].items() if v))
                    figs += [Path(f) for f in r.get("figures", [])]
                    for w in r["warnings"]:
                        log(f"  ! {w}")
            if (convert or cluster) and not qc:
                from .analysis import to_h5ad
                h5 = to_h5ad(sample, out_dir / "h5ad", ld)
                h5ads.append(h5)
                log(f"  wrote {h5}")
            if figures:
                from .analysis import qc_figures
                try:
                    figs += qc_figures(sample, out_dir, ld)
                except ImportError as exc:
                    log(f"  ! {exc}")
            if cluster:
                from .analysis import cluster as run_cluster
                from .analysis import to_anndata
                try:
                    res = run_cluster(to_anndata(ld, sample), out_dir, sample.prefix.strip("_-. ") or folder.name)
                    log(f"  clustering: {res['n_clusters']} Leiden clusters")
                    figs += sorted(out_dir.glob("*leiden*.png"))
                except ImportError as exc:
                    log(f"  ! {exc}")

    if ds is not None:
        inspector.apply_to_dataset(ds, insp)
        if catalog:
            catalog.save(ds)
            catalog.record_inspection(ds.uid, folder, insp)
    if qc_results:
        from .qc import write_html
        qc_report = write_html(out_dir / "qc", qc_results, folder)
        h5ads += [Path(r["h5ad_filtered"]) for r in qc_results if r.get("h5ad_filtered")]
        log(f"QC report: {qc_report}")
    md = report.write(out_dir / "report.md", report.dataset_markdown(ds, insp, figs, h5ads))
    js = report.write_json(out_dir / "report.json", {"dataset": ds.to_dict() if ds else None, "inspection": insp})
    log(f"Report: {md}")
    return {"inspection": insp, "report_md": md, "report_json": js, "h5ad": h5ads, "figures": figs,
            "qc": qc_results, "qc_report": qc_report}


def fetch_dataset(ds: Dataset, catalog: Catalog, root: Optional[Path] = None, include=None, exclude=None,
                  max_gb: Optional[float] = 50, extract: bool = True, yes: bool = False,
                  confirm: Callable[[str], bool] = lambda s: True, log: Callable[[str], None] = print,
                  progress: dl.ProgressFn = dl._noop) -> Optional[Path]:
    root = Path(root) if root else catalog.data_dir
    plan = dl.make_plan(ds, root, include=include, exclude=exclude,
                        max_bytes=int(max_gb * 1024 ** 3) if max_gb else None, catalog=catalog)
    log(plan.summary())
    if not plan.ok:
        return None
    if not plan.files:
        log("Nothing new to download.")
        return plan.folder
    if not yes and not confirm(plan.summary()):
        log("Cancelled.")
        return None
    report.write_json(plan.folder / "source.json", ds.to_dict())
    dl.execute(plan, catalog=catalog, extract=extract, progress=progress, log=log)
    return plan.folder
