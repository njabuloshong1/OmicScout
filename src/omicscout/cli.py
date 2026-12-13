"""Command line interface: ``omicscout <command>``. Run ``omicscout --help`` for details."""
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
                       ("n_cells", "cells"), ("n_cases", "patients"), ("n_genes", "genes"), ("n_cell_types", "cell types"),
                       ("data_types", ""),
                       ("annotations", "annotated")):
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
    links = [d for d in result.datasets if d.download == "manual"]
    items = [d for d in result.datasets if d.download != "manual"]
    if links:
        print("\nAlso check by hand (these sites can't be searched automatically):")
        for d in links:
            print(f"  - {d.title}\n    {d.url}")
            if d.warnings:
                print(f"    {d.warnings[0]}")
    result = type(result)(query=result.query, datasets=items, errors=result.errors, searched=result.searched)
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
    if result.hidden:
        print(f"({result.hidden} weak matches hidden; add --all to see them)")
    print("\nNext: omicscout show <id>   ·   omicscout download <id>   ·   omicscout run \"<request>\" to do it all")


def cmd_search(args) -> int:
    from .agent import Agent
    from . import report
    agent = Agent(sources=args.sources, catalog=_catalog(args), use_llm=not args.no_llm)
    log = (lambda m: None) if args.json else (lambda m: print(f"  {m}", file=sys.stderr))
    result = agent.search(args.request, limit=args.limit, list_files=not args.no_files, progress=log,
                          modality=args.mode, show_all=args.all)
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
        print(f"Unknown dataset '{uid}'. Run `omicscout search` first, or check `omicscout catalog`.", file=sys.stderr)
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


def cmd_qc(args) -> int:
    from .workflow import analyze_folder
    cat = _catalog(args)
    thr = {"min_counts": args.min_counts, "min_genes": args.min_genes, "max_pct_control": args.max_control,
           "max_pct_mito": args.max_mito, "outlier_mads": args.mads}
    res = analyze_folder(Path(args.path), catalog=cat, qc=True, qc_thresholds={k: v for k, v in thr.items() if v is not None})
    if res["qc_report"]:
        print(f"\nOpen the report: {res['qc_report']}")
    return 0 if res["qc"] else 1


def cmd_reference(args) -> int:
    from . import reference as R
    from .models import human_size
    cat = _catalog(args)
    target = args.target
    if target and Path(target).exists():
        ctx = R.context_from_folder(Path(target))
    elif target:
        ds = _get(cat, target)
        if not ds:
            return 1
        ctx = R.context_from_dataset(ds)
    else:
        ctx = {"platform": None, "species": None, "tissue": None, "disease": None, "n_genes": None, "sources": {}}
    for k in ("species", "tissue", "disease"):
        v = getattr(args, k)
        if v:
            ctx[k] = v
            ctx["sources"][k] = "you"
    hits = R.find(ctx, limit=args.limit, log=lambda m: print(m, file=sys.stderr))
    print("\nLooking for: " + ", ".join(f"{k} = {ctx[k]} ({ctx['sources'].get(k, '')})" for k in
                                         ("species", "tissue", "disease") if ctx.get(k)))
    if not ctx.get("tissue"):
        print("Tip: the tissue wasn't found in the data; add --tissue for much better matches.")
    for i, h in enumerate(hits, 1):
        ds = h["dataset"]
        cat.save(ds)
        print(f"\n{i:>2}. [{h['score']:.1f}] {ds.title[:100]}\n    {'; '.join(h['reasons'])}"
              f"\n    download: {human_size(h['size']) if h['size'] else 'size unknown'} · id {ds.uid}")
    if hits:
        print("\nDownload one with: omicscout download <id>")
    return 0 if hits else 1


def cmd_run(args) -> int:
    """Find -> pick -> download -> analyze, asking before anything large happens."""
    from .agent import Agent
    from .workflow import analyze_folder, fetch_dataset
    cat = _catalog(args)
    agent = Agent(sources=args.sources, catalog=cat, use_llm=not args.no_llm)
    result = agent.search(args.request, limit=args.limit, progress=lambda m: print(f"  {m}", file=sys.stderr),
                          modality=args.mode, show_all=args.all)
    print_results(result, args.show)
    candidates = [d for d in result.datasets if d.download == "direct" and d.files]
    if not candidates:
        print("\nNo directly downloadable candidates.")
        return 1
    pick = args.pick
    if pick is None:
        try:
            raw = input(f"\nWhich result should I download? [1-{len([d for d in result.datasets if d.download != 'manual'])}, Enter = 1, q = quit] ").strip()
        except EOFError:
            raw = "q"
        if raw.lower() == "q":
            return 0
        pick = int(raw) if raw else 1
    numbered = [d for d in result.datasets if d.download != "manual"]  # same numbering as printed
    if not 1 <= pick <= len(numbered):
        print(f"Pick a number between 1 and {len(numbered)}.")
        return 1
    ds = numbered[pick - 1]
    folder = fetch_dataset(ds, cat, root=args.dest, include=args.include, exclude=args.exclude, max_gb=args.max_gb,
                           yes=args.yes, confirm=_confirm, progress=_progress)
    if folder:
        analyze_folder(folder, catalog=cat, ds=ds, convert=True, figures=True)
    return 0


def _print_paper(i, p) -> None:
    oa = "OPEN ACCESS" if (p.open_access or p.pdf_urls) else "paywalled?"
    cites = f" · cited {p.cited_by:,}" if p.cited_by else ""
    print(f"{i:>2}. {p.title[:110]}")
    print(f"     {p.citation()[:110]}")
    print(f"     {p.key}  ·  {oa}{cites}  ·  {p.url}")
    if p.accessions:
        print("     data: " + "; ".join(f"{k} {', '.join(v[:4])}" for k, v in p.accessions.items()))
    if p.pdf_path:
        print(f"     PDF: {p.pdf_path}")


def cmd_papers(args) -> int:
    from . import papers as P
    cat = _catalog(args)
    res = P.search(args.request or "", limit=args.limit, oa_only=args.oa_only, sort=args.sort, author=args.author,
                   sources=tuple(args.sources) if args.sources else P.DEFAULT_PAPER_SOURCES)
    for name, err in res.errors.items():
        print(f"  ! {name} unavailable: {err[:160]}", file=sys.stderr)
    folder = Path(args.dest) if args.dest else cat.papers_dir
    if args.download:
        print(f"Downloading open-access PDFs to {folder} ...", file=sys.stderr)
        for p in res.papers:
            if P.download_pdf(p, folder, log=lambda m: print(m, file=sys.stderr)):
                print(f"  saved {Path(p.pdf_path).name}", file=sys.stderr)
    for p in res.papers:
        cat.save_paper(p)
    if args.bib:
        Path(args.bib).write_text("\n".join(P.bibtex(p) for p in res.papers), encoding="utf-8")
        print(f"BibTeX written to {args.bib}", file=sys.stderr)
    if args.ris:
        Path(args.ris).write_text("\n".join(P.ris(p) for p in res.papers), encoding="utf-8")
        print(f"RIS written to {args.ris}", file=sys.stderr)
    if args.json:
        print(json.dumps({"query": res.query, "errors": res.errors, "papers": [p.to_dict() for p in res.papers]},
                         indent=2, default=str))
        return 0
    print(f"\nSearched for: {res.query}   ({len(res.papers)} papers)\n")
    for i, p in enumerate(res.papers, 1):
        _print_paper(i, p)
    if args.download:
        got = sum(1 for p in res.papers if p.pdf_path)
        print(f"\n{got} of {len(res.papers)} PDFs downloaded (only legal open-access copies are fetched).")
    print("\nNext: omicscout paper <key> --datasets   ·   omicscout paper <key> --download")
    return 0


def cmd_paper(args) -> int:
    from . import papers as P
    from .agent import Agent
    cat = _catalog(args)
    p = cat.get_paper(args.id) or P.lookup_any(args.id)
    if not p:
        print(f"No paper found for '{args.id}'.", file=sys.stderr)
        return 1
    print(f"\n{p.title}\n{', '.join(p.authors[:8])}{' et al.' if len(p.authors) > 8 else ''}")
    print(f"{p.journal} {p.year or ''} · {p.key} · {p.url}")
    if p.abstract:
        print("\n" + p.abstract[:2500])
    if args.download:
        path = P.download_pdf(p, Path(args.dest) if args.dest else cat.papers_dir,
                              log=lambda m: print(m, file=sys.stderr))
        print(f"\nPDF: {path}" if path else "\nNo open-access PDF found. Open the link above through your library.")
    if args.datasets:
        acc = P.datasets_for_paper(p)
        if not acc:
            print("\nNo data accessions found in the abstract or the open-access full text.")
        else:
            print("\nData mentioned in this paper:")
            agent = Agent(catalog=cat, use_llm=False)
            for kind, ids in acc.items():
                for a in ids:
                    ds = agent.get_by_accession(kind, a)
                    if ds:
                        print(f"  {kind:<24} {a:<28} -> omicscout show {ds.uid}   ({ds.title[:60]})")
                    else:
                        print(f"  {kind:<24} {a}")
    cat.save_paper(p)
    return 0


def _find_paper(cat, ident):
    from . import papers as P
    p = cat.get_paper(ident) or P.lookup_any(ident)
    if not p:
        print(f"No paper found for '{ident}'.", file=sys.stderr)
    return p


def cmd_related(args) -> int:
    from . import related as R
    cat = _catalog(args)
    try:
        g = R.build(args.id, n=args.n, log=lambda m: print(m, file=sys.stderr))
    except LookupError as exc:
        print(exc, file=sys.stderr)
        return 1
    for p in R.papers_of(g):
        cat.save_paper(p)
    cat.cache_put(f"related:{args.id.strip().lower()}:{args.n}", g)
    if args.json:
        print(json.dumps(g, indent=2, default=str))
        return 0

    def line(d, extra=""):
        first = d["authors"][0].split()[-1] + (" et al." if len(d["authors"]) > 1 else "") if d["authors"] else ""
        return f"{first} {d.get('year') or ''}: {d['title'][:90]}{extra}   [{d['key']}]"

    seed, rest = g["nodes"][0], g["nodes"][1:]
    print(f"\nPapers most similar to: {seed['title']}\n(co-citation + bibliographic coupling, OpenAlex)\n")
    for i, d in enumerate(rest, 1):
        print(f"{i:>3}. {d['similarity']:.2f}  {line(d)}")
    if g["prior"]:
        print("\nPrior works (cited by many of these papers):")
        for d in g["prior"][:10]:
            print(f"     {d['graph_citations']:>2}×  {line(d)}")
    if g["derivative"]:
        print("\nDerivative works (newer papers citing many of these):")
        for d in g["derivative"][:10]:
            print(f"     {d['graph_citations']:>2}×  {line(d)}")
    print("\nSee it as a graph in the app: Papers tab → Related papers.")
    return 0


def cmd_keypoints(args) -> int:
    from .keypoints import key_points
    cat = _catalog(args)
    p = _find_paper(cat, args.id)
    if not p:
        return 1
    k = key_points(p)
    cat.save_paper(p)
    print(f"\n{p.title}\n{p.journal} {p.year or ''}\n")
    if k["sections"]:
        for name, text in k["sections"].items():
            print(f"{name}: {text}\n")
    else:
        for pt in k["points"]:
            print(f"• {pt}")
    if k.get("note"):
        print(k["note"])
    if k["tags"]:
        print("\nMentions: " + " · ".join(k["tags"]))
    print("\n(The authors' own sentences, picked by rules. For an AI summary: omicscout summarize ...)")
    return 0


def cmd_summarize(args) -> int:
    from . import llm
    cat = _catalog(args)
    if not llm.enabled():
        print("No AI model is set up. Free options: omicscout llm --provider ollama  (or groq, gemini, openrouter).\n"
              "Run 'omicscout llm' to see all choices.", file=sys.stderr)
        return 1
    p = _find_paper(cat, args.id)
    if not p:
        return 1
    try:
        s = llm.summarize(p, use_fulltext=not args.abstract_only)
    except Exception as exc:
        print(f"Summary failed: {exc}", file=sys.stderr)
        return 1
    cat.save_paper(p)
    print(f"\n{p.title}\n\n{s.get('one_sentence', '')}\n")
    for pt in s.get("key_points", []):
        print(f"• {pt}")
    for k in ("methods", "data", "limitations"):
        if s.get(k):
            print(f"\n{k.capitalize()}: {s[k]}")
    print(f"\nAI summary from {s['source'].lower()} by {s['provider']} / {s['model']}. Check details against the paper.")
    return 0


def cmd_mark(args) -> int:
    cat = _catalog(args)
    p = _find_paper(cat, args.id)
    if not p:
        return 1
    cat.save_paper(p)
    status = {"to-read": "to_read", "read": "read", "none": ""}.get(args.status) if args.status else None
    cite = True if args.cite else False if args.no_cite else None
    if args.remove:
        status, cite = "", False
        args.note = ""
    st = cat.mark(p.key, status=status, cite=cite, project=args.project, note=args.note)
    if not st["in_library"]:
        print(f"Removed from your list: {p.title}")
        return 0
    flags = [{"to_read": "to read", "read": "read"}.get(st["status"], "")] + (["to cite"] if st["cite"] else [])
    print(f"{p.title}\n  {' · '.join(f for f in flags if f)}" + (f" · project {st['project']}" if st["project"] else ""))
    return 0


def cmd_mylist(args) -> int:
    cat = _catalog(args)
    status = {"to-read": "to_read", "read": "read"}.get(args.status or "", "")
    rows = cat.library(status=status, cite=True if args.cite else None, project=args.project or "")
    if not rows:
        print("Your list is empty. Mark papers with: omicscout mark <doi> --status to-read  (or --cite)")
        return 0
    for r in rows:
        lib = r["lib"]
        flags = {"to_read": "to read", "read": "read"}.get(lib["status"], "") + (" · to cite" if lib["cite"] else "")
        first = (r.get("authors") or ["?"])[0]
        print(f"[{flags.strip(' ·'):<16}] {first.split()[-1] if first else ''} {r.get('year') or ''}: {r['title'][:80]}"
              + (f"  ({lib['project']})" if lib["project"] else "") + f"\n{'':<19}{r['key']}"
              + (f"\n{'':<19}note: {lib['note']}" if lib["note"] else ""))
    return 0


def cmd_cite(args) -> int:
    from . import cite
    from .papers import Paper
    cat = _catalog(args)
    if args.ids:
        papers = [p for p in (_find_paper(cat, i) for i in args.ids) if p]
    else:
        papers = [Paper.from_dict(r) for r in reversed(cat.library(cite=True, project=args.project or ""))]
    if not papers:
        print("Nothing to cite. Mark papers with: omicscout mark <doi> --cite", file=sys.stderr)
        return 1
    for p in papers:
        cite.enrich(p)
        cat.save_paper(p)
    if args.format == "bib":
        text = cite.bibtex(papers)
    elif args.format == "ris":
        text = cite.ris(papers)
    else:
        text = "\n\n".join(r["text"] for r in cite.reference_list(papers, args.style)) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Wrote {len(papers)} references to {args.output}")
    else:
        print(text)
    return 0


def cmd_folders(args) -> int:
    from . import storage
    cat = _catalog(args)
    if args.data is not None or args.papers is not None or args.reset:
        current = storage.read_all(cat.home).get("storage") or {}
        data = "" if args.reset else (args.data if args.data is not None else current.get("data_dir", ""))
        papers = "" if args.reset else (args.papers if args.papers is not None else current.get("papers_dir", ""))
        try:
            storage.save(cat.home, data, papers)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
    if args.ollama:
        try:
            storage.set_ollama_models_dir(args.ollama)
            print("Ollama will save models there after it restarts. Quit Ollama and open it again.")
        except (RuntimeError, ValueError) as exc:
            print(exc, file=sys.stderr)
            return 1
    o = storage.ollama_models_dir()
    print(f"Datasets:      {cat.data_dir}  ({storage.free_gb(cat.data_dir)} GB free)")
    print(f"Papers:        {cat.papers_dir}  ({storage.free_gb(cat.papers_dir)} GB free)")
    print(f"Catalog:       {cat.home}")
    print(f"Ollama models: {o['path']}" + ("  (default)" if o["is_default"] else ""))
    return 0


def cmd_llm(args) -> int:
    from . import llm
    if args.provider:
        key = args.key
        if key == "-":
            import getpass
            key = getpass.getpass("API key (input hidden): ")
        try:
            llm.save_settings(args.provider, args.model or "", key, args.base_url or "")
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        print(f"Saved to {llm.settings_path()}")
    info = llm.public_settings()
    s = info["settings"]
    if args.models:
        try:
            print("\n".join(llm.list_models()))
        except Exception as exc:
            print(f"Could not list models: {exc}", file=sys.stderr)
            return 1
        return 0
    if args.test:
        try:
            r = llm.test()
            print(f"Working: {r['provider']} / {r['model']} replied '{r['reply']}'")
        except Exception as exc:
            print(f"Not working: {exc}", file=sys.stderr)
            return 1
        return 0
    print(f"\nCurrent: {s['provider']}" + (f" / {s['model']}" if s['provider'] != 'none' else "")
          + ("" if s["enabled"] or s["provider"] == "none" else "  (not ready: an API key is needed)")
          + (f"  key {s['key_hint']}" if s["has_key"] else ""))
    print("\nChoices (omicscout llm --provider NAME [--model M] [--key -] [--base-url URL]):")
    for name, p in info["providers"].items():
        tier = {"free": "free", "paid": "paid, your API key", "other": ""}.get(p["tier"], "")
        print(f"  {name:<11} {p['label']}{f' ({tier})' if tier else ''}\n              {p['help']}")
    print("\nUse '--key -' to type the key without it appearing in your shell history.")
    return 0


def cmd_links(args) -> int:
    from . import papers as P
    cat = _catalog(args)
    ds = _get(cat, args.id)
    if not ds:
        return 1
    found = P.papers_for_dataset(ds, limit=args.limit)
    if not found:
        print("No linked papers found.")
        return 0
    print(f"\nPapers linked to {ds.uid}:\n")
    for i, p in enumerate(found, 1):
        _print_paper(i, p)
        print(f"     ({'; '.join(p.found_in)})")
        cat.save_paper(p)
    return 0


def cmd_catalog(args) -> int:
    cat = _catalog(args)
    rows = cat.list(args.text or "")
    if not rows:
        print("Catalog is empty. Run `omicscout search` first.")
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


def cmd_app(args) -> int:
    from .desktop import main as desktop_main
    return desktop_main(["--home", args.home] if args.home else [])


def cmd_serve(args) -> int:
    from .web.server import serve
    serve(host=args.host, port=args.port, home=Path(args.home) if args.home else None, open_browser=not args.no_browser)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="omicscout", description="OmicScout: find, download and characterize public spatial "
                                "transcriptomics, single-cell, GeoMx and cancer genomics data, and the papers behind them.")
    p.add_argument("--version", action="version", version=f"omicscout {__version__}")
    p.add_argument("--home", help="where the catalog and downloads live (default ~/.omicscout or $OMICSCOUT_HOME)")
    sub = p.add_subparsers(dest="command", required=True)

    def add_search_opts(sp):
        sp.add_argument("request", help='e.g. "human lung cancer Xenium with at least 1000 genes"')
        sp.add_argument("--limit", type=int, default=20, help="records per repository (default 20)")
        sp.add_argument("--show", type=int, default=15, help="results to print (default 15)")
        sp.add_argument("--sources", type=lambda s: s.split(","),
                        help="comma list: geo,zenodo,figshare,biostudies,dryad,cellxgene,atlas,10x,gdc,cbioportal,vendor")
        sp.add_argument("--no-llm", action="store_true", help="never call the AI model, even if one is set up")
        sp.add_argument("--all", action="store_true", help="also show weak matches that are hidden by default")
        sp.add_argument("--mode", choices=["spatial", "single-cell", "cancer-genomics"],
                        help="force the data type (default: read from the request)")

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

    sp = sub.add_parser("qc", help="quality control: metrics, filtering, filtered .h5ad and an HTML report")
    sp.add_argument("path", help="folder with one or more samples (Xenium, CosMx, MERSCOPE, Visium, h5ad, 10x)")
    sp.add_argument("--min-counts", type=float, help="minimum transcripts per cell (default: by platform)")
    sp.add_argument("--min-genes", type=float, help="minimum genes per cell (default: by platform)")
    sp.add_argument("--max-control", type=float, help="maximum %% counts from negative-control probes (default 5)")
    sp.add_argument("--max-mito", type=float, help="maximum %% mitochondrial counts (whole-transcriptome data)")
    sp.add_argument("--mads", type=float, help="outlier cutoff in median absolute deviations (default 5)")
    sp.set_defaults(func=cmd_qc)

    sp = sub.add_parser("reference", help="find single-cell references (CELLxGENE) matching a spatial dataset")
    sp.add_argument("target", nargs="?", help="a local folder or a catalog dataset id (optional)")
    sp.add_argument("--species", help="e.g. 'Homo sapiens' (default: read from the data, else human)")
    sp.add_argument("--tissue", help="e.g. lung")
    sp.add_argument("--disease", help="e.g. cancer, healthy, fibrosis")
    sp.add_argument("--limit", type=int, default=10)
    sp.set_defaults(func=cmd_reference)

    sp = sub.add_parser("run", help="do everything: search, pick, download, analyze")
    add_search_opts(sp)
    add_dl_opts(sp)
    sp.add_argument("--pick", type=int, help="result number to download (asks if omitted)")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("catalog", help="list datasets you have searched, downloaded or inspected")
    sp.add_argument("text", nargs="?", help="filter by title or id")
    sp.set_defaults(func=cmd_catalog)

    sp = sub.add_parser("papers", help="search research articles (Europe PMC, OpenAlex, Crossref)")
    sp.add_argument("request", nargs="?", default="",
                    help='topic, a DOI/PMID, or "topic by Surname", e.g. "data hiding by Shongwe"')
    sp.add_argument("--author", help="only papers by this author (surname works best)")
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--oa-only", action="store_true", help="only open-access papers")
    sp.add_argument("--sort", choices=["relevance", "cited", "recent"], default="relevance")
    sp.add_argument("--sources", type=lambda s: s.split(","), help="europepmc,openalex,crossref")
    sp.add_argument("--download", action="store_true", help="download the open-access PDFs")
    sp.add_argument("--dest", help="PDF folder (default <home>/papers)")
    sp.add_argument("--bib", help="write a BibTeX file")
    sp.add_argument("--ris", help="write an RIS file (EndNote, Zotero, Mendeley)")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_papers)

    sp = sub.add_parser("paper", help="one paper by key, DOI or PMID: details, PDF, datasets it used")
    sp.add_argument("id")
    sp.add_argument("--download", action="store_true", help="download the open-access PDF")
    sp.add_argument("--datasets", action="store_true", help="find datasets the paper deposited or used")
    sp.add_argument("--dest", help="PDF folder")
    sp.set_defaults(func=cmd_paper)

    sp = sub.add_parser("related", help="papers similar to one paper (like Connected Papers; no AI)")
    sp.add_argument("id", help="DOI, PMID, OpenAlex id or title words")
    sp.add_argument("--n", type=int, default=30, help="papers in the graph (default 30)")
    sp.add_argument("--json", action="store_true", help="print the whole graph as JSON")
    sp.set_defaults(func=cmd_related)

    sp = sub.add_parser("keypoints", help="key points of a paper from its abstract (no AI)")
    sp.add_argument("id", help="DOI, PMID or paper key")
    sp.set_defaults(func=cmd_keypoints)

    sp = sub.add_parser("summarize", help="AI summary of a paper (set up a model with 'omicscout llm')")
    sp.add_argument("id", help="DOI, PMID or paper key")
    sp.add_argument("--abstract-only", action="store_true", help="don't read the open-access full text")
    sp.set_defaults(func=cmd_summarize)

    sp = sub.add_parser("mark", help="mark a paper: to read, read, to cite; add a project or note")
    sp.add_argument("id", help="DOI, PMID or paper key")
    sp.add_argument("--status", choices=["to-read", "read", "none"], help="reading status")
    sp.add_argument("--cite", action="store_true", help="add to the papers to cite")
    sp.add_argument("--no-cite", action="store_true", help="remove from the papers to cite")
    sp.add_argument("--project", help="project name, e.g. Thesis")
    sp.add_argument("--note", help="a note to keep with the paper")
    sp.add_argument("--remove", action="store_true", help="take the paper off your list")
    sp.set_defaults(func=cmd_mark)

    sp = sub.add_parser("mylist", help="your reading list")
    sp.add_argument("--status", choices=["to-read", "read"])
    sp.add_argument("--cite", action="store_true", help="only papers to cite")
    sp.add_argument("--project")
    sp.set_defaults(func=cmd_mylist)

    sp = sub.add_parser("cite", help="reference list (APA, Vancouver, IEEE, Nature, Harvard) or BibTeX/RIS")
    sp.add_argument("ids", nargs="*", help="DOIs or PMIDs; default: every paper marked to cite")
    sp.add_argument("--style", default="apa", choices=["apa", "vancouver", "ieee", "nature", "harvard"])
    sp.add_argument("--format", default="text", choices=["text", "bib", "ris"])
    sp.add_argument("--project", help="only papers to cite in this project")
    sp.add_argument("-o", "--output", help="write to a file instead of the screen")
    sp.set_defaults(func=cmd_cite)

    sp = sub.add_parser("folders", help="show or change where datasets, papers and Ollama models are saved")
    sp.add_argument("--data", help="folder for downloaded datasets (empty string = default)")
    sp.add_argument("--papers", help="folder for paper PDFs (empty string = default)")
    sp.add_argument("--ollama", help="folder for Ollama's AI models (Windows; restart Ollama afterwards)")
    sp.add_argument("--reset", action="store_true", help="go back to the default folders for datasets and papers")
    sp.set_defaults(func=cmd_folders)

    sp = sub.add_parser("llm", help="choose an AI model: free (Ollama, Groq, Gemini, OpenRouter) or paid")
    sp.add_argument("--provider", help="ollama, groq, gemini, openrouter, openai, anthropic, custom or none")
    sp.add_argument("--model", help="model name (default: the provider's suggested model)")
    sp.add_argument("--key", help="API key; use '-' to type it hidden")
    sp.add_argument("--base-url", help="server address (custom or a non-default Ollama)")
    sp.add_argument("--test", action="store_true", help="send a tiny request to check it works")
    sp.add_argument("--models", action="store_true", help="list the models this provider offers")
    sp.set_defaults(func=cmd_llm)

    sp = sub.add_parser("links", help="papers that describe or use a dataset")
    sp.add_argument("id", help="dataset id, e.g. GEO:GSE250346")
    sp.add_argument("--limit", type=int, default=10)
    sp.set_defaults(func=cmd_links)

    sp = sub.add_parser("sources", help="list supported repositories")
    sp.set_defaults(func=cmd_sources)

    sp = sub.add_parser("app", help="open OmicScout in its own desktop window")
    sp.set_defaults(func=cmd_app)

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
    if getattr(args, "home", None):
        from . import llm
        llm.set_home(Path(args.home))
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\nStopped. Partial downloads resume next time.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
