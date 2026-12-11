"""Command line interface: ``sda <command>``. Run ``sda --help`` for details."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .catalog import Catalog
from .models import human_size

MARK = {"verified": "✔", "reported": "●", "inferred": "○"}


def _catalog(args) -> Catalog:
    return Catalog(Path(args.home) if args.home else None)


def _progress(name: str, done: int, total: Optional[int]) -> None:
    pct = f"{100 * done / total:5.1f}%" if total else "     "
    sys.stderr.write(f"\r  {name[:50]:<50} {pct} {human_size(done):>10}")
    if total and done >= total:
        sys.stderr.write("\n")
    sys.stderr.flush()


def _confirm(_: str) -> bool:
    try:
        return input("Download these files? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _meta_line(ds) -> str:
    bits = []
    for key, label in (("platform", ""), ("species", ""), ("tissue", ""), ("disease", ""),
                       ("n_cells", "cells"), ("n_genes", "genes"), ("annotations", "annotated")):
        ev = ds.metadata.get(key)
        if not ev:
            continue
        v = ev.value
        if isinstance(v, list):
            v = "/".join(str(x) for x in v[:3])
        elif isinstance(v, bool):
            if not v:
                continue
            v = ""
        elif isinstance(v, int):
            v = f"{v:,}"
        bits.append(f"{MARK.get(ev.status, '')}{v}{(' ' + label) if label else ''}".strip())
    return "  ".join(bits)


def print_results(result, show: int) -> None:
    print(f"\nUnderstood as: {result.query.describe()}  [{result.query.parsed_by}]")
    for name, err in result.errors.items():
        print(f"  ! {name} unavailable: {err[:160]}")
    if not result.datasets:
        print("\nNo datasets found. Try fewer words, or another platform name.")
        return
    print(f"\n{len(result.datasets)} candidates (✔ verified ● repository metadata ○ guessed from text)\n")
    for i, ds in enumerate(result.datasets[:show], 1):
        size = human_size(ds.total_size) if ds.files else ("manual download" if ds.download == "manual" else "files not listed")
        print(f"{i:>2}. [{ds.score:4.1f}] {ds.title[:100]}")
        print(f"     {ds.uid}  ·  {size}  ·  {ds.url}")
        meta = _meta_line(ds)
        if meta:
            print(f"     {meta}")
        unknown = [r for r in ds.reasons if r.startswith("?") or r.startswith("-")]
        for r in unknown[:2]:
            print(f"     {r}")
        for w in ds.warnings[:2]:
            print(f"     ⚠ {w}")
    if len(result.datasets) > show:
        print(f"\n… {len(result.datasets) - show} more (use --show {len(result.datasets)})")
    print("\nNext: sda show <id>   ·   sda download <id>   ·   sda run \"<request>\" to do it all")


def cmd_search(args) -> int:
    from .agent import Agent
    from . import report
    agent = Agent(sources=args.sources, catalog=_catalog(args), use_llm=not args.no_llm)
    log = (lambda m: None) if args.json else (lambda m: print(f"  {m}", file=sys.stderr))
    result = agent.search(args.request, limit=args.limit, list_files=not args.no_files, progress=log)
    if args.report:
        report.write(Path(args.report), report.search_markdown(result))
        print(f"Report written to {args.report}", file=sys.stderr)
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, default=str))
    else:
        print_results(result, args.show)
    return 0


def _get(cat: Catalog, uid: str):
    ds = cat.get(uid)
    if ds is None:
        print(f"Unknown dataset '{uid}'. Run `sda search` first, or check `sda catalog`.", file=sys.stderr)
    return ds


def cmd_show(args) -> int:
    from .agent import Agent
    from . import report
    cat = _catalog(args)
    ds = _get(cat, args.id)
    if not ds:
        return 1
    Agent(sources=[ds.source] if ds.source != "Vendor portal" else ["vendor"], catalog=cat, use_llm=False).list_files(ds)
    print(f"\n{ds.title}\n{ds.uid} · {ds.url}" + (f" · DOI {ds.doi}" if ds.doi else ""))
    print("\n".join(report.metadata_table(ds)))
    if ds.description:
        print("\n" + ds.description[:1200] + ("…" if len(ds.description) > 1200 else ""))
    print(f"\nFiles ({len(ds.files)}, {human_size(ds.total_size)}):")
    for f in ds.files[:200]:
        print(f"  {human_size(f.size):>10}  {f.name}")
    done = cat.downloaded(ds.uid)
    if done:
        print(f"\nAlready downloaded: {len(done)} file(s) in {Path(next(iter(done.values()))).parent}")
    for w in ds.warnings:
        print(f"⚠ {w}")
    return 0


def cmd_download(args) -> int:
    from .agent import Agent
    from .workflow import analyze_folder, fetch_dataset
    cat = _catalog(args)
    ds = _get(cat, args.id)
    if not ds:
        return 1
    if ds.source != "Vendor portal":
        Agent(sources=[ds.source], catalog=cat, use_llm=False).list_files(ds)
    folder = fetch_dataset(ds, cat, root=args.dest, include=args.include, exclude=args.exclude,
                           max_gb=args.max_gb, extract=not args.no_extract, yes=args.yes,
                           confirm=_confirm, progress=_progress)
    if folder and args.analyze:
        analyze_folder(folder, catalog=cat, ds=ds, convert=True, figures=True)
    return 0 if folder else 1


def cmd_inspect(args) -> int:
    from .workflow import analyze_folder
    cat = _catalog(args)
    ds = _get(cat, args.dataset) if args.dataset else None
    if args.dataset and not ds:
        return 1
    res = analyze_folder(Path(args.path), catalog=cat, ds=ds, convert=args.convert, figures=args.figures,
                         cluster=args.cluster, log=(lambda m: None) if args.json else print)
    if args.json:
        print(json.dumps(res["inspection"], indent=2, default=str))
    return 0 if res["inspection"]["samples"] else 1


def cmd_run(args) -> int:
    """Find -> pick -> download -> analyze, asking before anything large happens."""
    from .agent import Agent
    from .workflow import analyze_folder, fetch_dataset
    cat = _catalog(args)
    agent = Agent(sources=args.sources, catalog=cat, use_llm=not args.no_llm)
    result = agent.search(args.request, limit=args.limit, progress=lambda m: print(f"  {m}", file=sys.stderr))
    print_results(result, args.show)
    candidates = [d for d in result.datasets if d.download == "direct" and d.files]
    if not candidates:
        print("\nNo directly downloadable candidates.")
        return 1
    pick = args.pick
    if pick is None:
        try:
            raw = input(f"\nWhich result should I download? [1-{len(result.datasets)}, Enter = 1, q = quit] ").strip()
        except EOFError:
            raw = "q"
        if raw.lower() == "q":
            return 0
        pick = int(raw) if raw else 1
    ds = result.datasets[pick - 1]
    folder = fetch_dataset(ds, cat, root=args.dest, include=args.include, exclude=args.exclude, max_gb=args.max_gb,
                           yes=args.yes, confirm=_confirm, progress=_progress)
    if folder:
        analyze_folder(folder, catalog=cat, ds=ds, convert=True, figures=True)
    return 0


def cmd_catalog(args) -> int:
    cat = _catalog(args)
    rows = cat.list(args.text or "")
    if not rows:
        print("Catalog is empty. Run `sda search` first.")
        return 0
    print(f"{len(rows)} dataset(s) in {cat.path}\n")
    for r in rows:
        flags = ("⬇" if r["files_downloaded"] else " ") + ("🔬" if r["inspected"] else " ")
        print(f"{flags} {r['uid']:<34} {r['title'][:80]}")
    return 0


def cmd_sources(args) -> int:
    from .sources import ALL_SOURCES
    for key, cls in ALL_SOURCES.items():
        print(f"{cls.name:<14} {getattr(cls, 'homepage', '')}")
    return 0


def cmd_serve(args) -> int:
    from .web.server import serve
    serve(host=args.host, port=args.port, home=Path(args.home) if args.home else None, open_browser=not args.no_browser)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sda", description="Find, download and characterize public spatial "
                                "transcriptomics datasets from a plain-language description.")
    p.add_argument("--version", action="version", version=f"spatial-data-agent {__version__}")
    p.add_argument("--home", help="where the catalog and downloads live (default ~/.spatial-data-agent or $SDA_HOME)")
    sub = p.add_subparsers(dest="command", required=True)

    def add_search_opts(sp):
        sp.add_argument("request", help='e.g. "human lung cancer Xenium with at least 1000 genes"')
        sp.add_argument("--limit", type=int, default=20, help="records per repository (default 20)")
        sp.add_argument("--show", type=int, default=15, help="results to print (default 15)")
        sp.add_argument("--sources", type=lambda s: s.split(","), help="comma list: geo,zenodo,figshare,biostudies,dryad,vendor")
        sp.add_argument("--no-llm", action="store_true", help="never call an LLM, even if an API key is set")

    def add_dl_opts(sp):
        sp.add_argument("--include", nargs="+", help='only files matching these patterns, e.g. "*.h5" "*cells*"')
        sp.add_argument("--exclude", nargs="+", help='skip files matching these, e.g. "*transcripts*" "*.tif"')
        sp.add_argument("--max-gb", type=float, default=50, help="refuse downloads larger than this (default 50)")
        sp.add_argument("--dest", help="download folder (default <home>/data)")
        sp.add_argument("--yes", "-y", action="store_true", help="don't ask for confirmation")

    sp = sub.add_parser("search", help="find datasets")
    add_search_opts(sp)
    sp.add_argument("--no-files", action="store_true", help="skip file listings (faster)")
    sp.add_argument("--json", action="store_true", help="print machine-readable JSON")
    sp.add_argument("--report", help="also write a Markdown report to this path")
    sp.set_defaults(func=cmd_search)

    sp = sub.add_parser("show", help="details and file list for one dataset")
    sp.add_argument("id", help="dataset id from search, e.g. GEO:GSE250346 or Zenodo:16995699")
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("download", help="download a dataset (size-checked, resumable)")
    sp.add_argument("id")
    add_dl_opts(sp)
    sp.add_argument("--no-extract", action="store_true", help="keep archives packed")
    sp.add_argument("--analyze", action="store_true", help="inspect, convert to .h5ad and plot QC afterwards")
    sp.set_defaults(func=cmd_download)

    sp = sub.add_parser("inspect", help="inspect a local folder (works on any downloaded data)")
    sp.add_argument("path")
    sp.add_argument("--dataset", help="catalog id to attach verified metadata to")
    sp.add_argument("--convert", action="store_true", help="write analysis-ready .h5ad files")
    sp.add_argument("--figures", action="store_true", help="save QC histograms and a tissue map")
    sp.add_argument("--cluster", action="store_true", help="PCA, Leiden and UMAP with Scanpy")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_inspect)

    sp = sub.add_parser("run", help="do everything: search, pick, download, analyze")
    add_search_opts(sp)
    add_dl_opts(sp)
    sp.add_argument("--pick", type=int, help="result number to download (asks if omitted)")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("catalog", help="list datasets you have searched, downloaded or inspected")
    sp.add_argument("text", nargs="?", help="filter by title or id")
    sp.set_defaults(func=cmd_catalog)

    sp = sub.add_parser("sources", help="list supported repositories")
    sp.set_defaults(func=cmd_sources)

    sp = sub.add_parser("serve", help="open the browser interface")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--no-browser", action="store_true")
    sp.set_defaults(func=cmd_serve)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\nStopped. Partial downloads resume next time.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
