# Contributing

Thanks for helping. The project aims to stay easy to install (searching needs nothing beyond the Python standard library) and honest about evidence (verified / reported / inferred).

## Layout

```
src/omicscout/
  query.py       plain-language request -> structured Query (rule-based)
  llm.py         optional LLM refinement, validated against vocab.py
  vocab.py       platforms, species, tissues, conditions and their synonyms
  sources/       one module per repository (GEO, Zenodo, Figshare, BioStudies, Dryad, CELLxGENE, ST Atlas, 10x Genomics, vendor portals)
  papers.py      Europe PMC + OpenAlex search, open-access PDFs (Unpaywall), BibTeX/RIS, paper <-> dataset links
  infer.py       metadata guessed from text and file names (always "inferred")
  rank.py        scoring with a human-readable reason for every point
  agent.py       orchestration: parallel search, dedupe, file listings, ranking, catalog
  catalog.py     local SQLite catalog
  download.py    size-checked, resumable, checksum-verified downloads; safe extraction
  inspector.py   recognizes vendor output layouts and measures them ("verified")
  analysis.py    .h5ad conversion, QC figures, optional Scanpy clustering
  report.py      Markdown / JSON reports
  workflow.py    end-to-end steps shared by the CLI and the web UI
  cli.py         `omicscout` command
  web/           `omicscout serve` (standard-library HTTP server + one HTML page)
tests/           offline tests; synth.py writes small datasets in each vendor's layout
```

## Adding a repository

1. Create `sources/myrepo.py` with a `Source` subclass: `search(query, limit)` returns `Dataset` objects; `list_files(ds)` fills `ds.files` (skip it if search already returns files).
2. Use `http.get_json` / `http.post_json` so retries, rate limits and the User-Agent apply.
3. Only label a field `reported` when the repository provides it as structured metadata; free text goes through `infer.py`.
4. Register the class in `sources/__init__.py` and add a test with a recorded response in `tests/test_sources.py`.

## Adding a file layout

Add a `(role, regex)` entry to `inspector.ROLES`, teach `Sample.platform` to recognize it, write a reader that returns `Loaded` (cells x genes CSR matrix, gene names, cell ids, optional coordinates and metadata), and add a generator to `tests/synth.py` plus a test.

## Before opening a pull request

```bash
pip install -e ".[dev]"
pytest -q
```
