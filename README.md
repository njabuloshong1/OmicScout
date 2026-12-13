# OmicScout

Describe the data or papers you need in plain language: spatial transcriptomics, single-cell references, GeoMx, cancer genomics or research articles. OmicScout searches public repositories, ranks what it finds and explains why, downloads what you choose, and reports what is actually inside the files.

Runs on Windows, macOS and Linux, as a desktop app or from the command line. No API key or GPU needed.

## Install

**Desktop app (no Python needed):** from the **Releases** page, download

- **Windows:** `OmicScout-Setup.exe`, run it, and open OmicScout from the Start menu or Desktop. It installs for your user account only (no administrator rights needed) and can be removed in *Settings → Apps*. Prefer no installer? `OmicScout-windows-x64.zip` runs straight from the unzipped folder.
- **macOS (Apple silicon):** `OmicScout-macos-arm64.zip`, unzip it and open `OmicScout.app`.

The app is not code-signed yet, so Windows may say "Windows protected your PC": click **More info → Run anyway** (macOS: right-click the app → **Open**). Closing the window stops OmicScout.

**With pip (app and command line), Python 3.10 or newer:**

```bash
pip install "omicscout[desktop] @ git+https://github.com/njabuloshong1/OmicScout"
```

Use `--upgrade` with the same command to update.

**From a downloaded copy of the repository:** on Windows, double-click `start-windows.bat` once. It sets up a private environment, adds an **OmicScout** shortcut to your Desktop and Start menu, and opens the app; afterwards use the shortcut. On macOS or Linux, run `./start-mac-linux.sh`. Or install it yourself with `pip install -e ".[desktop]"`.

| Extra | Adds | Needed for |
|---|---|---|
| *(none)* | nothing; standard library only | searching and downloading |
| `analysis` | numpy, pandas, scipy, h5py, pyarrow, anndata, openpyxl | checking files, `.h5ad` conversion |
| `standard` | `analysis` + matplotlib | the above plus QC figures |
| `desktop` | `standard` + pywebview | the app window (recommended) |
| `plots` | `standard` + scanpy, igraph, leidenalg | `--cluster` (PCA, Leiden, UMAP) |

## Two ways to use it

| | App | Command line |
|---|---|---|
| Start | shortcut, `OmicScout.exe`, or `omicscout app` | `omicscout <command>` |
| Find data | **Find data** tab | `omicscout search "…"` |
| Download | **Download & analyze** | `omicscout download <id>` |
| Check files | **Inspect a local folder** | `omicscout inspect <folder>` |
| Look at tissue | **View tissue** | `omicscout inspect <folder> --figures` |
| Papers | **Papers** tab | `omicscout papers "…"` |
| Key points / AI summary | buttons on each paper | `omicscout keypoints <doi>` / `omicscout summarize <doi>` |
| Read a paper (aloud), mark it, take notes | **Reader** tab, or 📖 Read on any paper | – |
| Reading list and citations | **My papers** tab, and To read / Read / To cite on every paper | `omicscout mark`, `omicscout mylist`, `omicscout cite` |
| Similar papers | **Related papers** tab | `omicscout related <doi>` |
| AI model (optional) | **Settings** | `omicscout llm` |
| What you have | **My catalog** | `omicscout catalog` |

Both use the same catalog and download folder, so you can switch between them at any time. `omicscout serve` opens the same interface in a web browser instead of its own window.

```bash
omicscout search "human lung cancer Xenium with at least 1,000 genes"
omicscout search "human lung scRNA-seq reference with at least 50,000 cells"
omicscout search "TCGA lung adenocarcinoma mutations and survival"
omicscout search GSE295927                                      # exact records by accession or link
omicscout search "CosMx ovarian cancer" --sources geo,zenodo --json > results.json

omicscout show GEO:GSE250346                                    # details and file list
omicscout download GEO:GSE250346 --exclude "*transcripts*" "*.tif" --max-gb 20 --analyze
omicscout inspect E:/data/my_xenium_run --convert --figures
omicscout run "human lung cancer Xenium"                        # search, pick, download, check

omicscout papers "cell type annotation spatial transcriptomics" --sort cited --download --bib refs.bib
omicscout paper 10.1038/s41467-024-xxxx --datasets              # data a paper deposited or used
omicscout links GEO:GSE250346                                   # papers about a dataset
omicscout related 10.1038/s41467-023-43458-x                    # similar papers, prior and derivative works
omicscout keypoints 10.1038/s41467-023-43458-x                  # key points, no AI
omicscout mark 10.1038/s41467-023-43458-x --cite --project Thesis  # add to your references
omicscout cite --style apa                                      # reference list of everything marked to cite
omicscout cite --format bib -o thesis.bib --project Thesis      # BibTeX for Zotero/LaTeX
omicscout qc E:/data/xenium_lung                                # QC, filtered .h5ad, HTML report
omicscout reference E:/data/xenium_lung --disease cancer        # matching single-cell references
omicscout llm --provider groq --key -                           # set up a free AI model (key typed hidden)
omicscout summarize 10.1038/s41467-023-43458-x                  # AI summary
```

Run `omicscout <command> --help` for every option. Downloads go to `~/.omicscout/data` and PDFs to `~/.omicscout/papers` unless you choose other folders, for example on an external drive: in the app under **Settings → Where files are saved**, or with `omicscout folders --data E:/omics/data --papers E:/omics/papers`. `--dest` overrides it for one download, and `--home` or `OMICSCOUT_HOME` moves everything, catalog included.

## What it searches

| Data | Sources |
|---|---|
| Spatial (Xenium, Visium, Visium HD, MERSCOPE, CosMx, GeoMx, others) | GEO, Zenodo, Figshare, BioStudies/ArrayExpress, Dryad, the [Spatial Transcriptomics Data Atlas](https://spatial.kilianmaire.com/), 10x Genomics |
| Single-cell references | CELLxGENE Discover, GEO and the general repositories |
| Cancer genomics (expression, mutations, copy number, clinical, cell lines) | NCI Genomic Data Commons (TCGA, CPTAC, TARGET…), cBioPortal, GEO |
| Papers | Europe PMC, OpenAlex, Crossref; open-access PDFs via Unpaywall; related papers from OpenAlex citations |

The data type is read from the request (or chosen in the Data type menu, `--mode`). Sites that can't be searched automatically appear in an **Also check by hand** box with a direct link: the Vizgen and Bruker portals (including Bruker's GeoMx Spatial Organ Atlas), DepMap, and 10x Genomics whenever it refuses automated searches (it often does, and OmicScout does not disguise itself as a browser).

## What it does with the results

- **Explains every rank** ("+ platform Xenium", "- only 377 genes < 1,000", "? species not stated"), merges duplicates that share a DOI, folds atlas details into the GEO or Zenodo record they describe, and warns when a title disagrees with the files. Weak matches from loosely searched repositories are hidden unless they mention the requested platform or data type (`--all` shows them).
- **Labels the evidence for every fact:** ✔ verified from the files, ● reported in repository metadata, ○ inferred from text. Verified values are never overwritten by guesses, so a request for "at least 1,000 genes" is settled once the files are checked.
- **Downloads safely:** checks total size against your limit and free disk space, filters by pattern, resumes interrupted downloads, verifies checksums, extracts archives safely and never downloads a file twice.
- **Checks the files:** cells (or GeoMx AOIs), genes with control probes counted separately, the gene panel, transcripts and genes per cell, sparsity, raw versus normalized values, coordinates, and existing cell-type labels with their composition.
- **Prepares them for analysis:** `.h5ad` files (counts in `X`, coordinates in `obsm["spatial"]`, labels in `obs`), QC figures, optional Leiden/UMAP clustering, and a Markdown + JSON report.
- **Shows the tissue:** cells at their measured positions colored by counts, any gene, the authors' labels (not ground truth) or k-means clusters (not cell types). Large datasets show a fixed random sample of 60,000 cells; single-cell data without coordinates is drawn by expression similarity (PCA) and labeled as such.
- **Runs quality control in one click:** for every sample in a folder, per-cell metrics (transcripts, genes, negative-control probe %, mitochondrial %, cell size), standard filters with platform-appropriate defaults (editable), flags for likely merged cells, a filtered `.h5ad` ready for Scanpy or Seurat, and one HTML report with figures and a ready-made paragraph for your methods section. `omicscout qc <folder>`.
- **Finds a matching single-cell reference for annotation:** from a spatial folder (species and tissue read from the data) or a dataset in the catalog, it ranks CELLxGENE datasets, all with curated cell-type labels, by tissue, disease, number of cells and cell types, cells vs nuclei, adult vs fetal tissue and download size, with the reasons shown. `omicscout reference <folder> --disease cancer`.
- **Finds related papers like Connected Papers:** from one paper, a graph of the most similar papers, where two papers are close when other papers cite them together (co-citation) or when they cite the same earlier work (bibliographic coupling). It also lists *prior works* (older papers the field keeps citing) and *derivative works* (newer papers citing much of the graph). Citation data comes from OpenAlex; no AI is involved and a graph takes seconds.
- **Gives the key points of a paper:** without AI, the authors' own sentences picked by rules (the Results and Conclusions of a structured abstract, or the most finding-like sentences), plus the platforms, tissues, diseases and accessions mentioned. With an AI model set up, a summary with key points, methods, data and limitations, read from the open-access full text when there is one; it is labeled as AI-written.
- **Reads papers with you:** the **Reader** opens any open-access paper (full text from Europe PMC, with its sections and figure captions) or any PDF on your computer (line numbers, page headers and the reference list removed). It can read aloud with your computer's own voices, highlighting each sentence and scrolling along; click a sentence to start there. Reading yourself, it highlights the line you're on. Select text, or a whole section, to mark it *Important*, *Method*, *Result*, *To cite* or *Question* with a comment; the marks become notes, grouped by label, exported as Markdown or Word with the paper's citation on top.
- **Keeps a reading list and writes your references:** mark papers as *To read*, *Read* or *To cite*, with notes and a project (e.g. Thesis). The papers to cite become a reference list in APA 7th, Vancouver, IEEE, Nature or Harvard style, with volume, issue and pages completed from Crossref, ready to paste into Word (italics kept) or exported as BibTeX or RIS for Zotero, EndNote, Mendeley and LaTeX.
- **Links papers and data both ways:** finds GEO, ArrayExpress, SRA, Zenodo, Figshare, Dryad and CELLxGENE accessions in abstracts and open-access full text, and finds the papers that describe or cite a dataset. Only legal open-access PDFs are downloaded; paywalled papers get a link for your library. Use "by Surname" or `--author` to find a person's papers.

## Supported file layouts

| Platform | Files recognized |
|---|---|
| Xenium | `cell_feature_matrix.h5` or `cell_feature_matrix/` (MTX), `cells.parquet`/`cells.csv.gz`, `experiment.xenium` |
| Visium | `filtered_feature_bc_matrix.h5`, `spatial/tissue_positions(_list).csv` |
| Visium HD | `binned_outputs/square_XXXum/filtered_feature_bc_matrix.h5`, `spatial/tissue_positions.parquet` |
| MERSCOPE | `cell_by_gene.csv`, `cell_metadata.csv` |
| CosMx | `*exprMat_file.csv`, `*metadata_file.csv` |
| GeoMx DSP | `*.dcc` + `*.pkc`, or a target count matrix (`*TargetCountMatrix*`, `*Q3*`, `*_raw_counts*`); an annotation sheet adds segment labels and ROI coordinates |
| AnnData | `*.h5ad` (uses `layers["counts"]` or `raw` when present; gene symbols from `var["feature_name"]`) |
| 10x Chromium | `filtered_feature_bc_matrix.h5` with no `spatial/` folder |
| 10x MTX | `matrix.mtx`, `features.tsv`/`genes.tsv`, `barcodes.tsv` |

Files may carry GEO sample prefixes (`GSM123_sample_cells.csv.gz`) or be gzipped (detected from the contents, not the name). Label tables next to the data (`*cell_type*.csv`, `*annotation*.csv`) are picked up automatically.

**GeoMx:** raw DCC files need the matching PKC probe file to name genes; GEO deposits often leave it out, and counts are then reported per probe with a warning. Download the PKC once from Bruker and put it in the dataset folder or in `~/.omicscout/pkc`, and it is used automatically from then on.

## Settings

| Variable | Purpose |
|---|---|
| `OMICSCOUT_EMAIL` | contact address for NCBI and OpenAlex; needed for Unpaywall PDF lookups |
| `NCBI_API_KEY` | higher NCBI rate limits (requests are throttled to NCBI's limits either way) |
| `OMICSCOUT_HOME`, `OMICSCOUT_DATA_DIR`, `OMICSCOUT_PAPERS_DIR`, `OMICSCOUT_PKC_DIR` | where the catalog, downloads, PDFs and PKC files live |
| `OMICSCOUT_LLM_PROVIDER`, `OMICSCOUT_LLM_MODEL`, `OMICSCOUT_LLM_API_KEY`, `OMICSCOUT_LLM_BASE_URL` | optional AI model, overriding the choice saved in Settings |

Settings from the tool's earlier name (`SDA_…`) still work.

### AI model (optional)

OmicScout never needs AI. An AI model adds paper summaries and helps read unusual search requests. Choose one in **Settings** or with `omicscout llm`:

| Provider | Cost | What you need |
|---|---|---|
| Groq, Google Gemini, OpenRouter | free tiers | a free API key from the provider (OpenRouter: models ending in `:free`). Groq is the easiest start. |
| Ollama | free | the free [Ollama](https://ollama.com/download) program installed; Settings detects it and downloads a model for you (2 to 5 GB), no terminal needed. Runs on your own computer, nothing leaves it. On Windows, Settings can also move Ollama's models to another drive |
| OpenAI, Anthropic | paid | your own API key; usage is billed to your account |
| Other | depends | any OpenAI-compatible server: its address, model and key |

Free tiers have daily limits that providers change from time to time. The key is saved only on your computer (`~/.omicscout/settings.json`) and sent only to the provider you chose. For searches the model only interprets the request; its answer is checked against the controlled vocabularies, and searching, downloading and analysis stay deterministic (`--no-llm` switches it off).

## Limits

- Search quality depends on repository metadata, which is often thin: treat ○ inferred values as hints until the files are checked.
- Controlled-access data (dbGaP, EGA, raw TCGA reads) is out of scope.
- Checking a dataset loads its expression matrix into memory. For very large runs, download only the cell-level files (for Xenium: `--include "*cell_feature_matrix*" "*cells*" "*experiment.xenium"`), and prefer tissue-specific single-cell references over whole atlases.
- Cancer genomics downloads (GDC, cBioPortal) are saved and cataloged but not yet checked file by file.
- Each connector is tested against recorded responses offline and against the live service with `pytest -m live`. If a service changes its API, only that connector fails.

## Development

```bash
pip install -e ".[dev]"
pytest              # offline tests: synthetic vendor outputs, recorded API replies, local HTTP servers
pytest -m live      # optional tests against the real services
```

GitHub Actions runs the tests on Windows, macOS and Linux for every push, and builds the desktop apps (`packaging/omicscout.spec`, PyInstaller) and the Windows installer (`packaging/omicscout.iss`, Inno Setup) for every push and every published release; release builds are attached to the release. To build locally: `pip install ".[desktop]" pyinstaller`, then `pyinstaller packaging/omicscout.spec --noconfirm`. `OmicScout --smoke-test [folder]` checks a build without opening a window. To teach OmicScout a new data source (another database to search, like GEO or Zenodo) or a new file format, see `CONTRIBUTING.md`.

## License

MIT. See `LICENSE`.
