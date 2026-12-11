"""Data for the browser's tissue viewer.

Shows cells at their measured positions, colored by:

* total counts per cell            (measured)
* expression of any gene           (measured: log1p counts)
* labels already in the dataset    ("authors' labels", not ground truth)
* k-means clusters                 (groups of similar cells, NOT cell types)

Large datasets are drawn from a fixed random subsample (default 60,000 cells),
so the picture is representative and the browser stays fast. Datasets without
coordinates (single-cell) are drawn on their first two principal components,
clearly marked as not being a tissue map.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import inspector

MAX_CELLS = 60000
N_CLUSTERS = 12


class SampleView:
    def __init__(self, sample: inspector.Sample, max_cells: int = MAX_CELLS):
        import numpy as np
        ld = inspector.load(sample)
        self.sample = sample
        n = len(ld.cells)
        self.n_total = n
        rng = np.random.default_rng(0)
        idx = np.sort(rng.choice(n, size=max_cells, replace=False)) if n > max_cells else np.arange(n)
        self.X = ld.X[idx].tocsr()
        self.cells = [ld.cells[i] for i in idx]
        self.genes = list(ld.genes)
        self.gene_index = {g: i for i, g in enumerate(self.genes)}
        self.gene_index_lower = {g.lower(): i for i, g in enumerate(self.genes)}
        self.counts = np.asarray(self.X.sum(axis=1)).ravel()
        self.labels: Dict[str, List[str]] = {}
        if ld.obs is not None:
            obs = ld.obs.copy()
            obs.index = obs.index.astype(str)
            obs = obs[~obs.index.duplicated()].reindex(self.cells)
            for a in inspector._annotations(ld, sample):
                col = a["column"]
                if a["source"] == "cell metadata" and col in obs.columns:
                    self.labels[col] = ["(none)" if v != v else str(v) for v in obs[col].tolist()]
        self.xy = None
        if ld.coords is not None:
            c = ld.coords.copy()
            c.index = c.index.astype(str)
            c = c[~c.index.duplicated()].reindex(self.cells)
            if c["x"].notna().any():
                self.xy = c[["x", "y"]].to_numpy(dtype="float64")
        self._pcs = None
        self._clusters = None

    # ---- embeddings
    def _pca(self):
        import numpy as np
        from scipy.sparse import diags
        from scipy.sparse.linalg import svds
        if self._pcs is None:
            sizes = np.maximum(self.counts, 1)
            Xn = diags(1e4 / sizes) @ self.X
            Xn = Xn.tocsr().astype("float32")
            Xn.data = np.log1p(Xn.data)
            k = max(2, min(15, min(Xn.shape) - 1))
            u, s, _ = svds(Xn, k=k, random_state=0)
            order = np.argsort(s)[::-1]
            self._pcs = (u[:, order] * s[order]).astype("float64")
        return self._pcs

    def clusters(self):
        import numpy as np
        if self._clusters is None:
            pcs = self._pca()
            k = min(N_CLUSTERS, max(2, len(pcs) // 50))
            rng = np.random.default_rng(0)
            centers = pcs[rng.choice(len(pcs), size=k, replace=False)]
            for _ in range(25):
                d = ((pcs[:, None, :] - centers[None, :, :]) ** 2).sum(-1) if len(pcs) * k < 2e7 else \
                    np.stack([((pcs - c) ** 2).sum(1) for c in centers], 1)
                lab = d.argmin(1)
                new = np.stack([pcs[lab == j].mean(0) if (lab == j).any() else centers[j] for j in range(k)])
                if np.allclose(new, centers):
                    break
                centers = new
            # Number clusters by size, biggest first, so colors are stable across runs.
            sizes = np.bincount(lab, minlength=k)
            rank = {old: new for new, old in enumerate(np.argsort(-sizes))}
            self._clusters = [f"cluster {rank[int(v)] + 1}" for v in lab]
        return self._clusters

    def positions(self):
        if self.xy is not None:
            return self.xy, "tissue"
        return self._pca()[:, :2], "pca"

    # ---- API payloads
    def summary(self) -> Dict[str, Any]:
        s = self.sample
        import numpy as np
        top = np.argsort(np.asarray(self.X.sum(axis=0)).ravel())[::-1][:12]
        return {"label": s.label, "platform": s.platform, "n_cells": self.n_total, "n_shown": len(self.cells),
                "unit": "AOIs" if s.platform == "GeoMx" else "cells",
                "n_genes": len(self.genes), "has_coordinates": self.xy is not None,
                "label_columns": list(self.labels), "top_genes": [self.genes[i] for i in top],
                "genes": self.genes if len(self.genes) <= 20000 else self.genes[:20000]}

    def payload(self, color: str) -> Dict[str, Any]:
        import numpy as np
        pos, kind = self.positions()
        out: Dict[str, Any] = {"x": np.round(pos[:, 0], 2).tolist(), "y": np.round(pos[:, 1], 2).tolist(),
                               "space": kind, "n_total": self.n_total, "n_shown": len(self.cells)}
        if color.startswith("gene:"):
            name = color[5:]
            j = self.gene_index.get(name, self.gene_index_lower.get(name.lower()))
            if j is None:
                raise KeyError(f"Gene '{name}' is not in this dataset")
            vals = np.log1p(self.X[:, j].toarray().ravel())
            out.update(kind="continuous", values=np.round(vals, 3).tolist(),
                       title=f"{self.genes[j]} (log1p counts)", note="Measured expression.",
                       detected=int((vals > 0).sum()))
        elif color.startswith("label:"):
            col = color[6:]
            if col not in self.labels:
                raise KeyError(f"No label column '{col}'")
            out.update(self._categorical(self.labels[col], f"{col} (authors' labels)",
                                         "Labels provided with the dataset, not ground truth."))
        elif color == "cluster":
            out.update(self._categorical(self.clusters(), "k-means clusters",
                                         "Groups of cells with similar expression. These are NOT cell types."))
        else:
            vals = np.log1p(self.counts)
            out.update(kind="continuous", values=np.round(vals, 3).tolist(),
                       title="Total counts per cell (log1p)", note="Measured transcripts per cell.")
        if kind == "pca":
            out["note"] = out.get("note", "") + " No spatial coordinates: cells are placed by expression " \
                                                "similarity (PCA), not by position in tissue."
        return out

    @staticmethod
    def _categorical(values: List[str], title: str, note: str) -> Dict[str, Any]:
        from collections import Counter
        counts = Counter(values)
        cats = [c for c, _ in counts.most_common()]
        code = {c: i for i, c in enumerate(cats)}
        return {"kind": "categorical", "codes": [code[v] for v in values], "categories": cats,
                "category_counts": [counts[c] for c in cats], "title": title, "note": note}


class ViewCache:
    """Keep the last couple of loaded samples in memory (loading a large run takes seconds)."""

    def __init__(self, size: int = 2):
        self.size = size
        self._items: "OrderedDict[tuple, SampleView]" = OrderedDict()
        self._lock = threading.Lock()

    def samples(self, path: str) -> List[inspector.Sample]:
        return inspector.discover(Path(path))

    def get(self, path: str, index: int) -> SampleView:
        key = (str(Path(path).resolve()), int(index))
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
        samples = self.samples(path)
        if not 0 <= index < len(samples):
            raise KeyError(f"No sample {index} in {path}")
        view = SampleView(samples[index])
        with self._lock:
            self._items[key] = view
            while len(self._items) > self.size:
                self._items.popitem(last=False)
        return view
