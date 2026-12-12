# OmicScout

Describe the spatial transcriptomics data, single-cell reference, cancer genomics data or research papers you need in plain language. The agent searches public repositories, ranks what it finds, downloads what you choose and reports what is actually inside the files.

```
omicscout search "human lung cancer Xenium datasets with at least 1,000 genes"
omicscout search "human lung scRNA-seq reference with at least 50,000 cells"
omicscout papers "cell type annotation spatial transcriptomics benchmark" --download
omicscout download Zenodo:13207308 --analyze
```

## Two ways to use it

| | App (point and click) | Command line |
|---|---|---|
| Start | Desktop/Start-menu shortcut, `OmicScout.exe`, or `omicscout app` | `omicscout <command>` in any terminal |
| Find data | **Find data** tab | `omicscout search "…"` |
| Download | **Download & analyze** button | `omicscout download <id>` |
| Check files | **Inspect a local folder** tab | `omicscout inspect <folder>` |
| Look at tissue | **View tissue** tab | `omicscout inspect <folder> --figures` |
| Papers | **Papers** tab | `omicscout papers "…"` |
| What you have | **My catalog** tab | `omicscout catalog` |

Both use the same catalog and download folder, so you can switch between them at any time. The command line also suits scripts and servers (`--json` output, `--yes` to skip questions).

OmicScout was previously called Spatial Data Agent: settings named `SDA_…` (such as `SDA_EMAIL`) still work alongside the new `OMICSCOUT_…` names, and an existing `~/.spatial-data-agent` folder is moved to `~/.omicscout` automatically.

It works from the command line or in your browser (`omicscout serve`), runs on Windows, macOS and Linux, and needs no API key or GPU.

## What it does

1. **Understands the request.** It pulls out platform, species, tissue, condition, minimum genes or cells, whether annotations or an scRNA-seq reference are required, and FFPE versus fresh frozen. Words it doesn't recognize (a new platform name, say) are kept as search keywords.
2. **Searches several repositories at once:** NCBI GEO, Zenodo, Figshare, EMBL-EBI BioStudies (including ArrayExpress), Dryad, CZ CELLxGENE Discover, 10x Genomics public datasets and the [Spatial Transcriptomics Data Atlas](https://spatial.kilianmaire.com/) (a curated catalog of published spatial studies by Kilian Maire). For MERSCOPE and CosMx it also points you to the Vizgen and Bruker data portals, which are browsed by hand because their downloads sit behind sign-up pages.
3. **Ranks and explains.** Weak matches from loosely searched repositories (BioStudies, Zenodo, Figshare, Dryad) are hidden unless they mention the requested platform or data type (`--all` shows them), and BioStudies journal-article supplements (`S-EPMC…`) are skipped. Every result comes with the reasons for its score ("+ platform Xenium", "- only 377 genes < 1,000", "? species not stated"). It merges duplicates that share a DOI and warns when a record's title disagrees with its files (for example, a "Xenium" record that contains Visium HD archives).
4. **Downloads safely.** Before downloading it checks total size against your limit and your free disk space. It filters files by pattern, resumes interrupted downloads, verifies checksums when the repository publishes them, extracts archives safely and never downloads the same file twice.
5. **Inspects the files.** It recognizes Xenium, Visium, Visium HD, MERSCOPE, CosMx, `.h5ad` and 10x MTX outputs, including GEO-style sample prefixes and gzipped files. It measures cells, genes (with control probes counted separately), the gene panel, transcripts and genes per cell, sparsity, raw versus normalized values, spatial coordinates and any existing cell-type annotations.
6. **Prepares the data for analysis.** It writes `.h5ad` files (counts in `X`, coordinates in `obsm["spatial"]`, metadata and annotations in `obs`) ready for Scanpy, Squidpy or annotation tools, plus QC figures, an optional Leiden/UMAP clustering, and a Markdown + JSON report.
7. **Shows the tissue.** The browser's **View tissue** tab draws cells at their measured positions, colored by total counts, any gene, the labels that came with the dataset (shown as the authors' labels, not ground truth) or k-means clusters (clearly marked as clusters, not cell types). Scroll to zoom, drag to pan, click legend entries to hide groups. Large datasets show a fixed random sample of 60,000 cells. Single-cell data without coordinates is drawn by expression similarity (PCA) and labeled as such.
8. **Remembers.** A local catalog keeps everything you have searched, downloaded and inspected.

### Cancer genomics (bulk RNA, DNA, clinical, cell lines)

Ask for things like "TCGA lung adenocarcinoma mutations and survival", "breast cancer bulk RNA-seq" or "cancer cell line expression" (or pick **Cancer genomics** in the Data type menu, `--mode cancer-genomics`). The agent then searches:

- **NCI Genomic Data Commons (GDC)**: TCGA, CPTAC, TARGET and other NCI programs. Each result is one project and one data type (gene expression as STAR counts, somatic mutations as MAF, gene-level copy number, clinical supplements, methylation) with its open-access files, sizes and checksums, ready to download. Controlled-access data (raw reads, germline variants) needs dbGaP approval and is out of scope.
- **cBioPortal**: hundreds of curated public studies (TCGA PanCancer Atlas, MSK, CPTAC, published cohorts, CCLE cell lines). Each study lists its data types (mutations, copy number, expression, methylation, clinical) and downloads as one complete DataHub archive.
- **GEO** (bulk expression and sequencing series) and the general repositories.
- **DepMap** (cell lines) is shown as a link: it asks every visitor to pass a browser check, so it is not searched automatically.

Saying "TCGA" keeps results to TCGA projects and studies. These downloads are saved and cataloged but not yet checked file by file.

### GeoMx DSP and accession lookup

GeoMx measures regions (ROIs/AOIs), not single cells, so GeoMx reports count **AOIs** and the viewer draws regions at their ROI coordinates when the annotation sheet has them. Raw DCC files need the matching **PKC** probe file to name genes (multi-probe targets are combined by geometric mean, as GeomxTools does). GEO deposits often leave the PKC out; then counts are reported per probe with a warning. Download the PKC once from Bruker and put it in the dataset folder or in `~/.omicscout/pkc` (or `OMICSCOUT_PKC_DIR`), and it is used automatically from then on. GeoMx searches also link to Bruker's Spatial Organ Atlas.

Type or paste accessions or links (`GSE295927`, a GEO page URL, `E-MTAB-…`, a Zenodo record link) instead of a description to fetch exactly those records.

### 10x Genomics datasets

Xenium, Visium, Visium HD and Chromium (single-cell) example datasets from 10x Genomics are searched with their curated platform, tissue, species, disease and preservation details, and downloaded directly. Xenium output bundles can be many GB, so check the size first and consider `--exclude "*xe_outs.zip" "*.ome.tif"` (the `xe_outs` file is a smaller Xenium Explorer copy of the same run). This uses the search the 10x website itself uses, which is not a documented public API. **10x may refuse automated requests** (in testing on Windows it answered "429 Too Many Requests" to the tool while the same search worked in a browser). The agent respects that and does not disguise itself as a browser: it shows a link to the same search on the 10x website instead, and you can check files you download there with `omicscout inspect`. Check 10x's terms of use before redistributing their data.

### Spatial Transcriptomics Data Atlas

The atlas curates published spatial studies with platform, tissue, species, condition, gene panel, sample preparation and links to where the data was deposited. The agent uses its open API (no key) and only asks for studies whose data is marked downloadable (raw or processed).

- When a study links to a GEO or Zenodo record that is also in your results, the atlas details are merged into that record (labeled ● reported) instead of listing it twice.
- Otherwise the study is listed on its own, and its files are fetched from the linked GEO/Zenodo records so it can be downloaded directly.
- Entries the atlas marks as low confidence (filled from the abstract only) are labeled ○ inferred.
- Panel descriptions such as "Human Lung (289) + 50 custom" become an estimated gene count (339), still marked inferred until the files are inspected.

Please cite the atlas if it helps your work (`https://spatial.kilianmaire.com/citation.bib`).

### Single-cell references

Mention scRNA-seq, snRNA-seq or single-cell (and no spatial platform) and the agent switches to single-cell mode, or force it with `--mode single-cell` or the Data type menu in the browser. In this mode:

- GEO and the other repositories are searched for single-cell studies instead of spatial ones.
- **CELLxGENE Discover** is searched as well. Every CELLxGENE dataset has curated cell-type labels (Cell Ontology), standardized tissue, disease and assay fields, and a ready `.h5ad` download, which makes it the best first stop for annotation references. The full CELLxGENE index is downloaded once and cached for a week, so the first search takes longer.
- Asking for a "reference" means cell-type labels are required.
- Inspection reports the cell-type composition of the best label column, reads gene symbols from `var["feature_name"]` (CELLxGENE indexes genes by Ensembl ID) and uses raw counts from `raw`/`layers["counts"]` when present. A Cell Ranger matrix with no `spatial/` folder is recognized as 10x Chromium single-cell data.

A spatial request that also mentions scRNA-seq ("Xenium lung with a matched scRNA-seq reference") stays in spatial mode and treats the reference as a requirement.

### Research papers

```bash
omicscout papers "cell type annotation spatial transcriptomics" --sort cited
omicscout papers "Xenium lung cancer" --oa-only --download --bib references.bib
omicscout papers "data hiding by Shongwe" --sort recent  # author filter (or --author Shongwe)
omicscout papers 10.1109/xxxx                           # look up one paper by DOI or PMID
omicscout paper 10.1038/s41467-024-xxxx --datasets      # data a paper deposited or used
omicscout links GEO:GSE250346                           # papers that describe or cite a dataset
```

- Searches **Europe PMC** (PubMed plus open-access full text), **OpenAlex** and **Crossref** together, merging duplicates by DOI and PMID. Sort by relevance, citations or year. Crossref lists a paper as soon as its DOI is registered and covers engineering and computer-science venues (IEEE, ACM, Springer, Elsevier) that Europe PMC lacks.
- **Author search:** end the request with "by Surname" or use `--author` (the Author box in the browser). Plain topic search does not match author names in OpenAlex, so use the author filter to find a specific person's papers.
- `--download` saves **only legal open-access PDFs** (from PubMed Central/Europe PMC, publisher open-access copies, and Unpaywall when `OMICSCOUT_EMAIL` is set). Each file is checked to be a real PDF, not a login page. Paywalled papers are listed with a link to open through your library.
- Exports BibTeX (`--bib`) and RIS (`--ris`) for Zotero, EndNote or Mendeley.
- **Paper to data:** finds GEO, ArrayExpress, SRA, Zenodo, Figshare, Dryad and CELLxGENE accessions in the abstract and, for open-access papers, in the full text (Europe PMC's text mining). GEO and Zenodo datasets it finds go straight into your catalog, ready for `omicscout download`.
- **Data to paper:** for a dataset, it looks up the publication the repository links to, plus papers that mention the accession.

The browser interface has a **Papers** tab with the same features, and every dataset page has a **Find papers about this dataset** button. PDFs go to `~/.omicscout/papers` (or `OMICSCOUT_PAPERS_DIR`).

### Every fact carries its evidence

| Mark | Meaning |
|---|---|
| ✔ verified | measured from the downloaded files |
| ● reported | stated in the repository's structured metadata (e.g. GEO organism) |
| ○ inferred | guessed from the title or description |

Metadata never gets downgraded: once a gene count is verified from the files, later searches use the verified value and rank the dataset accordingly. A request for "at least 1,000 genes" can only be answered for sure after inspection, because most repository records never state the panel size.

## Install

Python 3.10 or newer.

```bash
pip install "omicscout[standard] @ git+https://github.com/njabuloshong1/OmicScout"
```

Add the desktop window with `omicscout[desktop]` instead of `omicscout[standard]`. To update later, run the same command with `--upgrade`. From a downloaded copy of the repository, `pip install -e ".[standard]"` inside the folder does the same.

While the repository is private, only invited collaborators can install it this way, and git asks them to sign in to GitHub the first time.

| Extra | Adds | Needed for |
|---|---|---|
| *(none)* | nothing; standard library only | searching and downloading |
| `analysis` | numpy, pandas, scipy, h5py, pyarrow, anndata | inspecting files, `.h5ad` conversion |
| `standard` | `analysis` + matplotlib | the above plus QC figures (recommended) |
| `plots` | `standard` + scanpy, igraph, leidenalg | `--cluster` (PCA, Leiden, UMAP) |
| `desktop` | `standard` + pywebview | `omicscout app`: the interface in its own window instead of the browser |

**Desktop app (easiest):** download `OmicScout-windows-x64.zip` (or the macOS version) from the repository's **Releases** page, unzip it and double-click `OmicScout.exe` (`OmicScout.app` on a Mac). It opens in its own window; nothing else to install. The app is not code-signed, so Windows may say "Windows protected your PC": click **More info → Run anyway** (macOS: right-click the app → **Open**). Closing the window stops OmicScout.

**From source on Windows, no terminal:** double-click `start-windows.bat` once. It sets everything up and adds an **OmicScout** shortcut to your Desktop and Start menu; from then on open OmicScout from that shortcut (you can pin it to the taskbar). The first run creates a private environment, installs everything and opens the browser interface. **macOS/Linux:** run `./start-mac-linux.sh`.

## Use

### Desktop window or browser

```bash
omicscout app              # its own window (needs the desktop extra; otherwise opens the browser)
omicscout serve            # in the browser at http://127.0.0.1:8765
```

Type a request, pick repositories, click a result to see its files and the reasons for its rank, check the size, then click **Download & analyze**. The **Inspect a local folder** tab works on any data you already have, such as files downloaded from a vendor portal.

### Command line

```bash
omicscout search "MERSCOPE mouse brain"                       # find
omicscout search "CosMx ovarian cancer" --sources geo,zenodo  # pick repositories
omicscout search "Xenium" --json > results.json               # machine-readable
omicscout search "annotated breast cancer Xenium" --report results.md

omicscout show GEO:GSE250346                                  # details + file list
omicscout download GEO:GSE250346 --exclude "*transcripts*" "*.tif" --max-gb 20 --analyze
omicscout inspect E:/data/my_xenium_run --convert --figures --cluster
omicscout run "human lung cancer Xenium with at least 1000 genes"   # search, pick, download, analyze
omicscout catalog                                             # what you've collected
```

Downloads go to `~/.omicscout/data` by default. Change it with `--dest`, or move everything with `--home` / the `OMICSCOUT_HOME` environment variable (for example `OMICSCOUT_HOME=E:\SpatialData`).

### Optional: LLM help with requests

The rule-based parser handles most requests. To let a language model interpret free-form requests as well, set one of:

```bash
ANTHROPIC_API_KEY=...                         # Anthropic API
OPENAI_API_KEY=...                            # OpenAI or any compatible API
OMICSCOUT_LLM_BASE_URL=http://localhost:11434/v1    # free local model through Ollama
OMICSCOUT_LLM_MODEL=...                             # optional model name
```

The model only interprets the request. Its answer is checked against the controlled vocabularies, and searching, downloading and analysis stay deterministic, so results are reproducible. Add `--no-llm` to switch it off.

### Being polite to NCBI

Set `OMICSCOUT_EMAIL=you@university.edu` (NCBI and OpenAlex ask for a contact address, and Unpaywall requires one for PDF lookups) and optionally `NCBI_API_KEY` for higher rate limits. The agent already throttles requests to NCBI's limits.

## Supported file layouts

| Platform | Files recognized |
|---|---|
| Xenium | `cell_feature_matrix.h5` or `cell_feature_matrix/` (MTX), `cells.parquet`/`cells.csv.gz`, `experiment.xenium` |
| Visium | `filtered_feature_bc_matrix.h5`, `spatial/tissue_positions(_list).csv` |
| Visium HD | `binned_outputs/square_XXXum/filtered_feature_bc_matrix.h5`, `spatial/tissue_positions.parquet` |
| MERSCOPE | `cell_by_gene.csv`, `cell_metadata.csv` |
| CosMx | `*exprMat_file.csv`, `*metadata_file.csv` |
| AnnData | `*.h5ad` (uses `layers["counts"]` or `raw` when present; gene symbols from `var["feature_name"]`) |
| 10x Chromium | `filtered_feature_bc_matrix.h5` with no `spatial/` folder |
| GeoMx DSP | `*.dcc` files (one per AOI) + `*.pkc` probe file, or a processed target count matrix (`*TargetCountMatrix*`, `*Q3*`, `*_raw_counts*`); an annotation/segment sheet (`.xlsx`/`.csv`) is joined for segment labels and ROI coordinates |
| 10x MTX | `matrix.mtx`, `features.tsv`/`genes.tsv`, `barcodes.tsv` |

Any of these may carry GEO sample prefixes (`GSM123_sample_cells.csv.gz`) or be gzipped; gzip is detected from the file's contents, not its name. Annotation tables next to the data (`*cell_type*.csv`, `*annotation*.csv`) are picked up automatically.

## Limits (read these)

- Search quality depends on repository metadata, which is often thin. Treat ○ inferred values as hints until files are inspected.
- The Vizgen and Bruker portals are not scraped; the agent links to them.
- Controlled-access data (dbGaP, EGA) is out of scope.
- Very large datasets (hundreds of GB) are supported by the downloader, but inspection loads the expression matrix into memory. Use `--include` to fetch only the cell-level outputs (e.g. `"*cell_feature_matrix*" "*cells*" "*experiment.xenium"`) and skip transcripts and images.
- Large single-cell atlases (millions of cells) are listed and downloaded fine, but inspecting them needs a lot of memory. Pick a tissue-specific dataset for references where you can.
- Connectors were tested against recorded API responses. Zenodo was also tested live, including a real download and inspection. GEO, Figshare, BioStudies and Dryad answered `pytest -m live` on Windows. CELLxGENE, the ST Atlas and paper search also passed live on Windows; 10x Genomics refused automated search from the Windows test machine, so there the agent falls back to a link: run `pytest -m live` to check them. If a service changes its API, that one connector fails and the others carry on.

## Building the desktop app

`packaging/omicscout.spec` is a PyInstaller recipe; GitHub Actions (`.github/workflows/release.yml`) builds the Windows and macOS apps on every push and publishes them when a version tag such as `v0.3.0` is pushed. To build locally: `pip install ".[desktop]" pyinstaller` then `pyinstaller packaging/omicscout.spec --noconfirm`. `OmicScout --smoke-test [folder]` checks a build without opening a window.

## Development

```bash
pip install -e ".[dev]"
pytest                 # offline tests: synthetic vendor outputs, recorded API replies, local HTTP server
pytest -m live         # optional tests that call real repositories
```

Adding a repository means subclassing `sources.base.Source` (`search` and `list_files`) and registering it in `sources/__init__.py`. Adding a file layout means adding a pattern to `inspector.ROLES` and a reader. See `CONTRIBUTING.md`.

## License

MIT. See `LICENSE`.
