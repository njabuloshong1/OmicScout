"""Read NanoString/Bruker GeoMx DSP data.

GeoMx measures regions of tissue (ROIs, split into AOIs or segments), not
single cells. Supported inputs, in order of preference:

1. DCC files (one per AOI, raw probe counts) + a PKC file (maps probes to
   genes). Multi-probe targets are combined with the geometric mean, as
   GeomxTools does; single-probe targets keep their raw count.
2. DCC files without a PKC: probe-level counts are reported, genes cannot be
   named. Put the matching PKC (from Bruker's website) in the folder, or in
   ``SDA_PKC_DIR`` / ``~/.spatial-data-agent/pkc``.
3. A processed target count matrix (genes x AOIs) in .txt/.csv/.tsv/.xlsx.

An annotation / segment sheet next to the data (AOI metadata such as segment
labels, ROI type, nuclei counts, ROI coordinates) is joined automatically.
"""
from __future__ import annotations

import gzip
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DCC_RE = re.compile(r"\.dcc(\.gz)?$", re.IGNORECASE)
PKC_RE = re.compile(r"\.pkc(\.gz)?$", re.IGNORECASE)
TABLE_EXT = re.compile(r"\.(txt|tsv|csv)(\.gz)?$|\.xlsx$", re.IGNORECASE)
MATRIX_NAME = re.compile(r"(?:^|[_\-. ])(targetcountmatrix|target_?counts?|bioprobecountmatrix|q3(?:_?norm\w*)?|"
                         r"geomx|dsp|aoi|roi|wta|raw_?counts?|counts?_?matrix|normali[sz]ed)(?:[_\-. ]|$)",
                         re.IGNORECASE)
ANNOT_NAME = re.compile(r"(annotation|segment|sampleannot|labworksheet|metadata|aoi_?info|roi_?info|sample_?info)",
                        re.IGNORECASE)
COORD_X = ("roicoordinatex", "roi_coordinate_x", "roi_x", "x_coord", "roix", "xcoord", "x")
COORD_Y = ("roicoordinatey", "roi_coordinate_y", "roi_y", "y_coord", "roiy", "ycoord", "y")


def _open_text(path: Path):
    with open(path, "rb") as fh:
        magic = fh.read(2)
    return gzip.open(path, "rt", encoding="utf-8", errors="replace") if magic == b"\x1f\x8b" \
        else open(path, "r", encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- file parsers

def read_dcc(path: Path) -> Tuple[str, Dict[str, int], Dict[str, str]]:
    """(AOI id, {probe RTS id: count}, attributes) from one DCC file."""
    section, counts, attrs = None, {}, {}
    with _open_text(path) as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            m = re.fullmatch(r"<(/?)([A-Za-z_]+)>", line)
            if m:
                section = None if m.group(1) else m.group(2)
                continue
            parts = line.split(",")
            if section == "Code_Summary" and len(parts) >= 2:
                try:
                    counts[parts[0]] = int(float(parts[1]))
                except ValueError:
                    pass
            elif section and len(parts) >= 2:
                attrs[parts[0]] = parts[1]
    aoi = attrs.get("ID") or re.sub(r"\.dcc(\.gz)?$", "", path.name, flags=re.IGNORECASE)
    return aoi, counts, attrs


def read_pkc(path: Path) -> Tuple[Dict[str, Tuple[str, bool]], str]:
    """{probe RTS id: (gene, is_negative_control)} and the panel name from a PKC (JSON) file."""
    with _open_text(path) as fh:
        data = json.load(fh)
    mapping = {}
    for t in data.get("Targets", []):
        gene = t.get("DisplayName") or t.get("Name") or ""
        neg = str(t.get("CodeClass", "")).lower().startswith("neg") or gene.lower().startswith("negprobe")
        for p in t.get("Probes", []) or []:
            rts = p.get("RTS_ID") or p.get("ProbeID")
            if rts:
                mapping[rts] = (gene, neg)
    name = f"{data.get('Name', path.stem)} {data.get('Version', '')}".strip()
    return mapping, name


def pkc_search_dirs() -> List[Path]:
    from .catalog import default_home
    dirs = [Path(os.environ["SDA_PKC_DIR"])] if os.environ.get("SDA_PKC_DIR") else []
    return dirs + [default_home() / "pkc"]


def _read_any_table(path: Path):
    import pandas as pd
    if path.name.lower().endswith(".xlsx"):
        sheets = pd.read_excel(path, sheet_name=None)
        return max(sheets.values(), key=lambda df: df.shape[0] * max(df.shape[1], 1)) if sheets else pd.DataFrame()
    sep = "\t" if re.search(r"\.(txt|tsv)(\.gz)?$", path.name, re.I) else ","
    with open(path, "rb") as fh:
        comp = "gzip" if fh.read(2) == b"\x1f\x8b" else None
    df = pd.read_csv(path, sep=sep, compression=comp)
    if df.shape[1] == 1 and sep == "\t":  # a .txt that is actually comma separated
        df = pd.read_csv(path, sep=",", compression=comp)
    return df


def looks_like_matrix(df) -> bool:
    """Genes in rows, AOIs in columns: a text first column, many rows, numeric other columns."""
    import pandas as pd
    if df.shape[0] < 100 or df.shape[1] < 3:
        return False
    first = df.iloc[:, 0]
    if pd.api.types.is_numeric_dtype(first):
        return False
    numeric = sum(pd.api.types.is_numeric_dtype(df[c]) for c in df.columns[1:])
    return numeric >= 0.8 * (df.shape[1] - 1)


# ---------------------------------------------------------------- assembling

def assemble(dccs: List[Path], pkcs: List[Path], matrices: List[Path], annots: List[Path]):
    """Return (X csr AOIs x genes, genes, aoi_ids, controls, obs DataFrame or None, coords or None, info)."""
    import numpy as np
    import pandas as pd
    import scipy.sparse as sp

    info: Dict[str, Any] = {"unit": "AOIs (regions)"}
    controls: List[str] = []
    obs = None

    if dccs:
        parsed = [read_dcc(p) for p in sorted(dccs)]
        aois = [a for a, _, _ in parsed]
        probes = sorted({k for _, c, _ in parsed for k in c})
        pidx = {p: i for i, p in enumerate(probes)}
        rows, cols, vals = [], [], []
        for r, (_, counts, _) in enumerate(parsed):
            for k, v in counts.items():
                rows.append(r); cols.append(pidx[k]); vals.append(v)
        P = sp.csr_matrix((vals, (rows, cols)), shape=(len(aois), len(probes)), dtype="float32")
        attrs = pd.DataFrame([a for _, _, a in parsed], index=aois)
        keep = [c for c in attrs.columns if c in ("Raw", "Trimmed", "Stitched", "Aligned", "umiQ30", "rtsQ30",
                                                    "Plate_ID", "Well", "SeqSetId", "Tissue", "Segment")]
        obs = attrs[keep].copy() if keep else None
        info["source"] = f"{len(dccs)} DCC files"
        info["n_probes"] = len(probes)

        mapping: Dict[str, Tuple[str, bool]] = {}
        names = []
        candidates = list(pkcs)
        if not candidates:
            for d in pkc_search_dirs():
                if d.is_dir():
                    candidates += [p for p in d.iterdir() if PKC_RE.search(p.name)]
        for p in candidates:
            try:
                m, name = read_pkc(p)
            except Exception:
                continue
            if len(set(m) & set(probes)) >= 0.5 * len(probes) or p in pkcs:
                mapping.update(m)
                names.append(name)
        if mapping:
            info["pkc"] = names
            by_gene: Dict[str, List[int]] = {}
            neg_genes = set()
            for p, i in pidx.items():
                gene, neg = mapping.get(p, (p, False))
                by_gene.setdefault(gene, []).append(i)
                if neg:
                    neg_genes.add(gene)
            genes = sorted(by_gene)
            dense_cols = []
            Pc = P.tocsc()
            for g in genes:
                idx = by_gene[g]
                if len(idx) == 1:
                    dense_cols.append(Pc[:, idx[0]])
                else:  # geometric mean of probes (counts below 1 treated as 1), like GeomxTools
                    block = Pc[:, idx].toarray()
                    gm = np.exp(np.log(np.maximum(block, 1)).mean(axis=1))
                    dense_cols.append(sp.csc_matrix(gm.reshape(-1, 1).astype("float32")))
            X = sp.hstack(dense_cols).tocsr()
            controls = sorted(neg_genes)
            keep_idx = [i for i, g in enumerate(genes) if g not in neg_genes]
            X = X[:, keep_idx]
            genes = [genes[i] for i in keep_idx]
        else:
            info["warning"] = ("No PKC file found, so probes cannot be mapped to genes; counts are per probe "
                               "(RTS IDs). Download the matching PKC from Bruker (for example the Human Whole "
                               "Transcriptome Atlas PKC) and put it in this folder or in ~/.spatial-data-agent/pkc.")
            X, genes = P, probes
    elif matrices:
        def preference(p: Path) -> int:
            n = p.name.lower()
            return 0 if re.search(r"raw|count", n) and not re.search(r"norm|q3", n) else 1
        chosen = None
        for p in sorted(matrices, key=preference):
            try:
                df = _read_any_table(p)
            except Exception:
                continue
            if looks_like_matrix(df):
                chosen = (p, df)
                break
        if chosen is None:
            raise ValueError("No GeoMx count matrix could be read (expected genes in rows, AOIs in columns).")
        p, df = chosen
        df = df.set_index(df.columns[0])
        df = df.select_dtypes("number")
        df.index = df.index.astype(str)
        genes_all = df.index.tolist()
        neg = [g for g in genes_all if re.match(r"neg|negprobe", g, re.I)]
        controls = neg
        df = df.drop(index=neg)
        X = sp.csr_matrix(df.to_numpy(dtype="float32").T)
        genes = df.index.tolist()
        aois = [str(c) for c in df.columns]
        info["source"] = f"count matrix {p.name}"
        others = [m.name for m in matrices if m != p]
        if others:
            info["other_tables"] = others
    else:
        raise ValueError("GeoMx folder without DCC files or a count matrix")

    # ---- annotation sheet
    coords = None
    best = None
    aoi_set = set(aois)
    for p in annots:
        try:
            df = _read_any_table(p)
        except Exception:
            continue
        for col in df.columns:
            vals = df[col].astype(str).str.replace(r"\.dcc(\.gz)?$", "", regex=True)
            hit = len(set(vals) & aoi_set)
            if hit and (best is None or hit > best[0]):
                best = (hit, p, df.assign(_aoi=vals.values), col)
    if best:
        _, p, df, col = best
        ann = df.drop_duplicates("_aoi").set_index("_aoi")
        ann.index = ann.index.astype(str)
        obs = ann if obs is None else obs.join(ann, how="left")
        info["annotation_file"] = p.name
        low = {c.lower().replace(" ", ""): c for c in ann.columns}
        xc = next((low[c] for c in COORD_X if c in low), None)
        yc = next((low[c] for c in COORD_Y if c in low), None)
        if xc and yc:
            xy = ann[[xc, yc]].apply(pd.to_numeric, errors="coerce")
            if xy.notna().all(axis=1).sum() >= 0.5 * len(ann):
                coords = xy.rename(columns={xc: "x", yc: "y"})
    elif annots:
        info["annotation_warning"] = "Found an annotation sheet but could not match its rows to the AOIs."
    return X, genes, aois, controls, obs, coords, info


STRONG_NAME = re.compile(r"(geomx|dsp|aoi|roi|wta|q3|targetcountmatrix|bioprobecount)", re.IGNORECASE)


def classify(path: Path) -> Optional[str]:
    """Which GeoMx role a file plays: dcc, pkc, matrix or annotation."""
    name = path.name
    if DCC_RE.search(name):
        return "dcc"
    if PKC_RE.search(name):
        return "pkc"
    if TABLE_EXT.search(name):
        if ANNOT_NAME.search(name):
            return "annotation"
        if MATRIX_NAME.search(name):
            return "matrix"
    return None
