"""Markdown and JSON reports for searches and inspected datasets."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import Dataset, human_size

STATUS_MARK = {"verified": "✔ verified", "reported": "● reported", "inferred": "○ inferred"}


def _fmt(v: Any) -> str:
    if isinstance(v, list):
        return ", ".join(str(x) for x in v[:12]) + (" …" if len(v) > 12 else "")
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def metadata_table(ds: Dataset) -> List[str]:
    lines = ["| Field | Value | Evidence |", "|---|---|---|"]
    for key in ("modality", "data_types", "n_cases", "n_files", "platform", "platform_from_files", "assay", "species", "tissue", "disease", "n_samples",
                "n_cells", "n_regions", "n_genes", "panel", "resolution", "annotations", "n_cell_types", "mean_genes_per_cell", "spatial_coordinates",
                "expression", "preservation", "scrna_reference", "experiment_type"):
        ev = ds.metadata.get(key)
        if ev:
            lines.append(f"| {key.replace('_', ' ')} | {_fmt(ev.value)} | {STATUS_MARK.get(ev.status, ev.status)} |")
    return lines


def search_markdown(result) -> str:
    q = result.query
    out = [f"# Spatial Data Agent search", "",
           f"**Request:** {q.text}  ", f"**Understood as:** {q.describe()} (parsed by {q.parsed_by})  ",
           f"**Searched:** {', '.join(result.searched)}  ", f"**Run:** {datetime.now():%Y-%m-%d %H:%M}", ""]
    for name, err in result.errors.items():
        out.append(f"> ⚠ {name} failed: {err}")
    if result.errors:
        out.append("")
    out.append("Evidence: ✔ verified from files · ● reported in repository metadata · ○ inferred from text")
    out.append("")
    for i, ds in enumerate(result.datasets, 1):
        out += [f"## {i}. {ds.title}", "",
                f"{ds.source} `{ds.accession}` · score {ds.score:.1f} · [open record]({ds.url})"
                + (f" · DOI {ds.doi}" if ds.doi else ""), ""]
        out += metadata_table(ds) + [""]
        out += ["**Why it ranks here:**", ""] + [f"- {r}" for r in ds.reasons] + [""]
        if ds.files:
            out.append(f"**Files:** {len(ds.files)} · total {human_size(ds.total_size)}")
            for f in ds.files[:10]:
                out.append(f"- `{f.name}` ({human_size(f.size)})")
            if len(ds.files) > 10:
                out.append(f"- … {len(ds.files) - 10} more")
            out.append("")
        for w in ds.warnings:
            out.append(f"> ⚠ {w}")
        out.append("")
    return "\n".join(out)


def dataset_markdown(ds: Optional[Dataset], inspection: Dict[str, Any], figures: List[Path] = (),
                     h5ads: List[Path] = ()) -> str:
    title = ds.title if ds else Path(inspection["path"]).name
    out = [f"# Dataset report: {title}", ""]
    if ds:
        out += [f"{ds.source} `{ds.accession}` · [record]({ds.url})" + (f" · DOI {ds.doi}" if ds.doi else ""), ""]
        out += metadata_table(ds) + [""]
    out += [f"Local folder: `{inspection['path']}`", ""]
    for err in inspection.get("errors", []):
        out.append(f"> ⚠ {err}")
    for s in inspection.get("samples", []):
        out += [f"## Sample: {s['sample']}", "",
                "| Metric | Value |", "|---|---|",
                f"| Platform | {s['platform']} |",
                f"| {s.get('unit', 'cells').capitalize()} | {s['n_cells']:,} |",
                f"| Genes (excluding controls) | {s['n_genes']:,} |",
                f"| Control probes | {s['n_control_probes']:,} |",
                f"| Expression | {s['expression']} |",
                f"| Median transcripts per cell | {s['median_counts_per_cell']:.1f} |",
                f"| Median genes per cell | {s['median_genes_per_cell']:.1f} |",
                f"| Sparsity | {s['sparsity']} |",
                f"| Spatial coordinates | {'yes' if s['spatial_coordinates'] else 'no'} |",
                f"| Data type | {s.get('modality', 'spatial')} |", ""]
        info = s.get("platform_info") or {}
        if info:
            out += ["Platform metadata: " + "; ".join(f"{k} = {v}" for k, v in info.items()), ""]
        if s["annotations"]:
            out.append("**Existing annotations:**")
            for a in s["annotations"]:
                out.append(f"- `{a['column']}` in {a['source']}: {a['n_categories']} categories "
                           f"(e.g. {', '.join(a['examples'][:5])})")
            from .inspector import best_annotation
            best = best_annotation(s["annotations"])
            if best and best.get("counts"):
                out += ["", f"**Cell-type composition** (`{best['column']}`, top {len(best['counts'])}):", "",
                        "| Label | Cells |", "|---|---|"]
                out += [f"| {k} | {v:,} |" for k, v in best["counts"].items()]
        else:
            out.append("**Existing annotations:** none found")
        out += ["", f"**Gene panel ({len(s['gene_panel'])}):** " + ", ".join(s["gene_panel"][:60])
                + (" …" if len(s["gene_panel"]) > 60 else ""), ""]
        for w in s.get("warnings", []):
            out.append(f"> ⚠ {w}")
        out.append("")
    if h5ads:
        out += ["## Analysis-ready files", ""] + [f"- `{p}`" for p in h5ads] + [""]
    if figures:
        out += ["## Figures", ""] + [f"![{p.stem}]({p.name})" for p in figures] + [""]
    return "\n".join(out)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_json(path: Path, data: Any) -> Path:
    return write(path, json.dumps(data, indent=2, default=str))
