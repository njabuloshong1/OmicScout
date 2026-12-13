# Contributing

Thanks for helping. The project aims to stay easy to install (searching needs nothing beyond the Python standard library) and honest about evidence (verified / reported / inferred).

## Layout

```
src/omicscout/
  query.py       plain-language request -> structured Query (rule-based): data type, platform, tissue, filters
  llm.py         optional AI model: provider settings (free and paid), paper summaries, request refinement
  storage.py     chosen folders for datasets, papers and Ollama models (settings.json)
  reader.py      papers as sections and sentences (Europe PMC JATS XML, PDFs via pypdf)
  notes.py       notes from reader marks (Markdown, Word)
  cite.py        citation styles (APA, Vancouver, IEEE, Nature, Harvard), BibTeX, RIS; Crossref details
  qc.py          per-cell QC metrics, filters, filtered h5ad, HTML report
  reference.py   ranking CELLxGENE references for a spatial dataset
  keypoints.py   key points from abstracts without AI (structured sections or scored sentences)
  related.py     related-papers graph from OpenAlex citations (co-citation + bibliographic coupling)
  vocab.py       platforms, species, tissues, conditions, data types and their synonyms
  config.py      settings from OMICSCOUT_* (or legacy SDA_*) environment variables
  sources/       one module per data source: GEO, Zenodo, Figshare, BioStudies, Dryad, CELLxGENE,
                 ST Atlas, 10x Genomics, GDC, cBioPortal, and links to portals that can't be searched
  papers.py      Europe PMC, OpenAlex and Crossref search, open-access PDFs (Unpaywall), BibTeX/RIS,
                 paper <-> dataset links
  infer.py       metadata guessed from text and file names (always "inferred")
  rank.py        scoring with a human-readable reason for every point
  agent.py       orchestration: accession lookup, parallel search, dedupe, file listings, ranking, catalog
  catalog.py     local SQLite catalog of datasets, downloads, inspections and papers
  download.py    size-checked, resumable, checksum-verified downloads; safe extraction
  inspector.py   recognizes vendor output layouts and measures them ("verified")
  geomx.py       GeoMx DSP readers (DCC + PKC, count matrices, annotation sheets)
  analysis.py    .h5ad conversion, QC figures, optional Scanpy clustering
  viewer.py      data for the tissue viewer (subsampling, coloring, clusters)
  report.py      Markdown / JSON reports
  workflow.py    end-to-end steps shared by the command line and the app
  cli.py         the `omicscout` command
  desktop.py     the desktop window (pywebview) around the local server
  web/           local HTTP server (standard library) + the one-page interface
packaging/       PyInstaller recipe, icons, Windows shortcut script
tests/           offline tests; synth.py writes small datasets in each vendor's layout;
                 test_live.py holds the optional tests against real services
```

## Adding a data source (another database to search)

1. Create `sources/myrepo.py` with a `Source` subclass: `search(query, limit)` returns `Dataset` objects; `list_files(ds)` fills `ds.files` (skip it if search already returns files).
2. Use `http.get_json` / `http.post_json` so retries, rate limits and the User-Agent apply.
3. Only label a field `reported` when the repository provides it as structured metadata; free text goes through `infer.py`.
4. Register the class in `sources/__init__.py`, add a test with a recorded response (see `tests/test_sources.py`) and a live check in `tests/test_live.py`.
5. If the site refuses automated requests, return a `download="manual"` link instead of working around it.

## Adding a file format

Add a `(role, regex)` entry to `inspector.ROLES`, teach `Sample.platform` to recognize it, write a reader that returns `Loaded` (cells x genes CSR matrix, gene names, cell ids, optional coordinates and metadata), and add a generator to `tests/synth.py` plus a test.

## Before opening a pull request

```bash
pip install -e ".[dev]"
pytest -q
```
