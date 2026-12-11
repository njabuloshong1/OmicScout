"""Find research articles, download open-access PDFs, and link papers and datasets.

Sources (all free, no key):

* Europe PMC  - PubMed abstracts + open-access full text; also text-mined accession
                numbers (GSE..., E-MTAB-...) so a paper can be linked to its data.
* OpenAlex    - broad scholarly index with citation counts and open-access locations.
* Crossref    - every paper with a DOI, listed as soon as it is published; best
                for engineering and computer-science venues (IEEE, ACM, Springer...).
* Unpaywall   - finds a legal open-access PDF for a DOI (needs ``SDA_EMAIL``).

Only legally open-access PDFs are downloaded. Paywalled papers are listed with
a link so you can open them through your library.
"""
from __future__ import annotations

import re
import os
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from . import http
from .models import Dataset

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
EPMC_ANNOT = "https://www.ebi.ac.uk/europepmc/annotations_api/annotationsByArticleIds"
OPENALEX = "https://api.openalex.org/works"
UNPAYWALL = "https://api.unpaywall.org/v2/"
CROSSREF = "https://api.crossref.org/works"

ACCESSION_PATTERNS = {
    "GEO": r"\bGSE\d{3,7}\b",
    "ArrayExpress/BioStudies": r"\bE-[A-Z]{4}-\d{1,7}\b",
    "SRA": r"\b(?:SRP|PRJNA)\d{4,9}\b",
    "Zenodo": r"\b10\.5281/zenodo\.\d+\b",
    "Figshare": r"\b10\.6084/m9\.figshare\.\d+\b",
    "Dryad": r"\b10\.5061/dryad\.[a-z0-9]+\b",
    "CELLxGENE": r"cellxgene\.cziscience\.com/collections/[0-9a-f\-]{36}",
}
_FILLER = {"find", "search", "papers", "paper", "articles", "article", "about", "on", "for", "me", "the", "of",
           "research", "publications", "publication", "studies", "study", "show", "get", "download", "please",
           "recent", "latest", "a", "an", "and", "in", "with", "that", "use", "using"}


@dataclass
class Paper:
    title: str
    year: Optional[int] = None
    authors: List[str] = field(default_factory=list)
    journal: str = ""
    doi: Optional[str] = None
    pmid: Optional[str] = None
    pmcid: Optional[str] = None
    abstract: str = ""
    url: str = ""
    open_access: bool = False
    pdf_urls: List[str] = field(default_factory=list)
    cited_by: Optional[int] = None
    found_in: List[str] = field(default_factory=list)
    accessions: Dict[str, List[str]] = field(default_factory=dict)
    pdf_path: Optional[str] = None

    @property
    def key(self) -> str:
        if self.doi:
            return f"doi:{self.doi.lower()}"
        if self.pmid:
            return f"pmid:{self.pmid}"
        return "title:" + re.sub(r"\W+", "-", self.title.lower())[:60]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["key"] = self.key
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Paper":
        d = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**d)

    def merge(self, other: "Paper") -> None:
        for name in ("year", "journal", "doi", "pmid", "pmcid", "abstract", "url", "cited_by"):
            if not getattr(self, name) and getattr(other, name):
                setattr(self, name, getattr(other, name))
        if not self.authors:
            self.authors = other.authors
        self.open_access = self.open_access or other.open_access
        self.pdf_urls += [u for u in other.pdf_urls if u not in self.pdf_urls]
        self.found_in += [s for s in other.found_in if s not in self.found_in]

    def citation(self) -> str:
        auth = surname(self.authors[0]) + (" et al." if len(self.authors) > 1 else "") if self.authors else ""
        return f"{auth} ({self.year or 'n.d.'}). {self.title}. {self.journal}".strip(". ") + "."


def surname(author: str) -> str:
    """'Shongwe N' (PubMed style) and 'N. Shongwe' (display style) both give 'Shongwe'."""
    parts = author.replace(",", " ").split()
    if not parts:
        return "Unknown"
    if len(parts) > 1 and parts[-1].replace(".", "").isupper() and len(parts[-1].replace(".", "")) <= 3:
        return " ".join(parts[:-1])
    return parts[-1]


def clean_query(text: str) -> str:
    words = [w for w in re.findall(r"[\w\-\+\.']+", text) if w.lower() not in _FILLER]
    return " ".join(words) or text


def find_accessions(text: str) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for name, pat in ACCESSION_PATTERNS.items():
        hits = sorted(set(re.findall(pat, text or "", flags=re.IGNORECASE)))
        if hits:
            out[name] = hits
    return out


# ---------------------------------------------------------------- Europe PMC

def _epmc_paper(r: dict) -> Paper:
    pdfs, oa = [], r.get("isOpenAccess") == "Y"
    for u in (r.get("fullTextUrlList") or {}).get("fullTextUrl", []) or []:
        if u.get("documentStyle") == "pdf" and u.get("availabilityCode") in ("OA", "F") and u.get("url"):
            pdfs.append(u["url"])
    if r.get("pmcid") and (oa or r.get("inPMC") == "Y"):
        pdfs.append(f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={r['pmcid']}&blobtype=pdf")
    authors = [a.strip() for a in (r.get("authorString") or "").rstrip(".").split(",") if a.strip()]
    try:
        year = int(r.get("pubYear")) if r.get("pubYear") else None
    except ValueError:
        year = None
    pmid = r.get("pmid")
    url = (f"https://europepmc.org/article/MED/{pmid}" if pmid else
           f"https://europepmc.org/article/{r.get('source', 'MED')}/{r.get('id', '')}")
    p = Paper(title=(r.get("title") or "").rstrip("."), year=year, authors=authors,
              journal=r.get("journalTitle") or (r.get("bookOrReportDetails") or {}).get("publisher", ""),
              doi=(r.get("doi") or "").lower() or None, pmid=pmid, pmcid=r.get("pmcid"),
              abstract=re.sub(r"<[^>]+>", "", r.get("abstractText") or ""), url=url, open_access=oa,
              pdf_urls=pdfs, cited_by=r.get("citedByCount"), found_in=["Europe PMC"])
    p.accessions = find_accessions(p.abstract)
    return p


def search_europepmc(query: str, limit: int = 25, oa_only: bool = False,
                     author: Optional[str] = None) -> List[Paper]:
    parts = [query] if query else []
    if author:
        parts.append(f'AUTH:"{surname(author) if " " in author.strip() else author}"')
    if oa_only:
        parts.append("OPEN_ACCESS:y")
    q = " AND ".join(f"({x})" if " " in x and not x.startswith("AUTH") else x for x in parts)
    data = http.get_json(EPMC, params={"query": q, "format": "json", "resultType": "core", "pageSize": limit})
    return [_epmc_paper(r) for r in data.get("resultList", {}).get("result", [])]


def accessions_in_fulltext(paper: Paper) -> Dict[str, List[str]]:
    """Data accessions Europe PMC text-mined from an open-access paper's full text."""
    if paper.pmcid:
        ids = f"PMC:{paper.pmcid}"
    elif paper.pmid:
        ids = f"MED:{paper.pmid}"
    else:
        return {}
    data = http.get_json(EPMC_ANNOT, params={"articleIds": ids, "type": "Accession Numbers", "format": "JSON"})
    texts = []
    for art in data if isinstance(data, list) else [data]:
        for ann in (art or {}).get("annotations", []) or []:
            texts.append(str(ann.get("exact", "")))
            texts += [str(t.get("name", "")) for t in ann.get("tags", []) or []]
    return find_accessions(" ".join(texts))


def papers_citing_accession(accession: str, limit: int = 10) -> List[Paper]:
    data = http.get_json(EPMC, params={"query": f'ACCESSION_ID:"{accession}" OR "{accession}"',
                                       "format": "json", "resultType": "core", "pageSize": limit})
    return [_epmc_paper(r) for r in data.get("resultList", {}).get("result", [])]


def lookup(identifier: str) -> Optional[Paper]:
    """One paper by DOI or PMID."""
    ident = identifier.strip()
    ident = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", ident, flags=re.IGNORECASE)
    if re.fullmatch(r"(pmid:)?\d{5,9}", ident, flags=re.IGNORECASE):
        q = f"EXT_ID:{ident.split(':')[-1]} AND SRC:MED"
    elif ident.lower().startswith("pmc"):
        q = f"PMCID:{ident.upper()}"
    else:
        q = f'DOI:"{ident}"'
    data = http.get_json(EPMC, params={"query": q, "format": "json", "resultType": "core", "pageSize": 1})
    res = data.get("resultList", {}).get("result", [])
    return _epmc_paper(res[0]) if res else None


# ---------------------------------------------------------------- OpenAlex

def _abstract_from_index(inv: Optional[dict]) -> str:
    if not inv:
        return ""
    pos = {}
    for word, places in inv.items():
        for p in places:
            pos[p] = word
    return " ".join(pos[i] for i in sorted(pos))


def _openalex_paper(w: dict) -> Paper:
    doi = (w.get("doi") or "").replace("https://doi.org/", "").lower() or None
    ids = w.get("ids") or {}
    pmid = (ids.get("pmid") or "").rsplit("/", 1)[-1] or None
    pmcid = (ids.get("pmcid") or "").rsplit("/", 1)[-1] or None
    oa = w.get("open_access") or {}
    pdfs = []
    for loc in [w.get("best_oa_location")] + list(w.get("locations") or []):
        if loc and loc.get("pdf_url") and loc["pdf_url"] not in pdfs:
            pdfs.append(loc["pdf_url"])
    prim = w.get("primary_location") or {}
    src = prim.get("source") or {}
    p = Paper(title=w.get("title") or w.get("display_name") or "", year=w.get("publication_year"),
              authors=[(a.get("author") or {}).get("display_name", "") for a in w.get("authorships") or []],
              journal=src.get("display_name") or "", doi=doi, pmid=pmid, pmcid=pmcid,
              abstract=_abstract_from_index(w.get("abstract_inverted_index")),
              url=prim.get("landing_page_url") or (f"https://doi.org/{doi}" if doi else w.get("id", "")),
              open_access=bool(oa.get("is_oa")), pdf_urls=pdfs, cited_by=w.get("cited_by_count"),
              found_in=["OpenAlex"])
    p.accessions = find_accessions(p.abstract)
    return p


def search_openalex(query: str, limit: int = 25, oa_only: bool = False,
                    author: Optional[str] = None) -> List[Paper]:
    params = {"per-page": min(limit, 200), "mailto": os.environ.get("SDA_EMAIL")}
    if query:
        params["search"] = query  # matches titles, abstracts and full text, but not author names
    filters = []
    if author:
        filters.append(f"raw_author_name.search:{author}")
    if oa_only:
        filters.append("is_oa:true")
    if filters:
        params["filter"] = ",".join(filters)
    data = http.get_json(OPENALEX, params=params)
    return [_openalex_paper(w) for w in data.get("results", [])]


# ---------------------------------------------------------------- Crossref

def _crossref_paper(it: dict) -> Paper:
    doi = (it.get("DOI") or "").lower() or None
    year = None
    for key in ("published", "published-print", "published-online", "issued", "created"):
        parts = ((it.get(key) or {}).get("date-parts") or [[None]])[0]
        if parts and parts[0]:
            year = int(parts[0])
            break
    authors = []
    for a in it.get("author") or []:
        name = " ".join(x for x in (a.get("given"), a.get("family")) if x) or a.get("name", "")
        if name:
            authors.append(name)
    pdfs = [l["URL"] for l in it.get("link") or [] if l.get("content-type") == "application/pdf" and l.get("URL")]
    title = (it.get("title") or [""])[0]
    p = Paper(title=re.sub(r"<[^>]+>", "", title), year=year, authors=authors,
              journal=(it.get("container-title") or [""])[0], doi=doi,
              abstract=re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", it.get("abstract") or "")).strip(),
              url=it.get("URL") or (f"https://doi.org/{doi}" if doi else ""),
              pdf_urls=pdfs, cited_by=it.get("is-referenced-by-count"), found_in=["Crossref"])
    p.accessions = find_accessions(p.abstract)
    return p


def search_crossref(query: str, limit: int = 25, oa_only: bool = False,
                    author: Optional[str] = None) -> List[Paper]:
    params = {"rows": min(limit, 100), "mailto": os.environ.get("SDA_EMAIL"),
              "select": "DOI,title,author,container-title,published,published-print,published-online,issued,"
                        "created,abstract,URL,link,is-referenced-by-count,type"}
    if query:
        params["query.bibliographic"] = query
    if author:
        params["query.author"] = author
    data = http.get_json(CROSSREF, params=params)
    items = (data.get("message") or {}).get("items", [])
    return [_crossref_paper(it) for it in items if it.get("type") not in ("component", "peer-review", "dataset")]


def lookup_any(identifier: str) -> Optional[Paper]:
    """A paper by DOI, PMID or PMCID: Europe PMC first, then OpenAlex, then Crossref."""
    ident = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", identifier.strip(), flags=re.IGNORECASE)
    try:
        p = lookup(ident)
        if p:
            return p
    except http.HttpError:
        pass
    if not ident.startswith("10."):
        return None
    try:
        return _openalex_paper(http.get_json(f"{OPENALEX}/doi:{ident}", params={"mailto": os.environ.get("SDA_EMAIL")}))
    except http.HttpError:
        pass
    try:
        return _crossref_paper(http.get_json(f"{CROSSREF}/{urllib.parse.quote(ident)}").get("message", {}))
    except http.HttpError:
        return None


def _fold(text: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower()


def split_author(text: str) -> Tuple[str, Optional[str]]:
    """'data hiding by Shongwe' -> ('data hiding', 'Shongwe')."""
    m = re.search(r"\b(?:by|author:?)\s+([A-Z][\w'\-\.]+(?:\s+[A-Z][\w'\-\.]*){0,3})\s*$", text.strip())
    if not m:
        return text, None
    return text[: m.start()].strip(), m.group(1).strip()


def unpaywall_pdf(doi: str) -> Optional[str]:
    email = os.environ.get("SDA_EMAIL")
    if not doi or not email:
        return None
    try:
        data = http.get_json(UNPAYWALL + urllib.parse.quote(doi), params={"email": email}, retries=1)
    except http.HttpError:
        return None
    loc = data.get("best_oa_location") or {}
    return loc.get("url_for_pdf")


# ---------------------------------------------------------------- search + download

@dataclass
class PaperSearch:
    query: str
    papers: List[Paper]
    errors: Dict[str, str] = field(default_factory=dict)


DEFAULT_PAPER_SOURCES = ("europepmc", "openalex", "crossref")


def search(text: str, limit: int = 25, oa_only: bool = False, sources=DEFAULT_PAPER_SOURCES,
           sort: str = "relevance", author: Optional[str] = None) -> PaperSearch:
    """Search papers. ``author`` (or "... by Surname" at the end of the text) filters by author."""
    stripped = text.strip()
    if re.match(r"^(https?://(dx\.)?doi\.org/|doi:)?10\.\d{4,9}/\S+$", stripped, flags=re.IGNORECASE) or \
            re.fullmatch(r"(pmid:)?\d{6,9}|pmc\d+", stripped, flags=re.IGNORECASE):
        p = lookup_any(stripped)
        return PaperSearch(query=stripped, papers=[p] if p else [],
                           errors={} if p else {"lookup": "No paper found for this identifier."})
    if author is None:
        stripped, author = split_author(stripped)
    query = clean_query(stripped) if stripped else ""
    funcs = {"europepmc": search_europepmc, "openalex": search_openalex, "crossref": search_crossref}
    label = query + (f" (author: {author})" if author else "")
    res = PaperSearch(query=label, papers=[])
    by_source: Dict[str, List[Paper]] = {}
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        futs = {pool.submit(funcs[s], query, limit, oa_only, author): s for s in sources}
        for f in as_completed(futs):
            try:
                by_source[futs[f]] = f.result()
            except Exception as exc:
                res.errors[futs[f]] = str(exc)[:200]
    # Interleave results so each source's best hits come first, merging duplicates by DOI/PMID.
    papers: List[Paper] = []
    index: Dict[str, Paper] = {}
    lists = [by_source.get(s, []) for s in sources]
    for i in range(max((len(x) for x in lists), default=0)):
        for lst in lists:
            if i >= len(lst):
                continue
            p = lst[i]
            ids = [k for k in (f"doi:{p.doi}" if p.doi else None, f"pmid:{p.pmid}" if p.pmid else None) if k]
            existing = next((index[k] for k in ids if k in index), None)
            if existing:
                existing.merge(p)
                target = existing
            else:
                papers.append(p)
                target = p
            for k in ids or [p.key]:
                index[k] = target
    if author:
        # Relevance-ranked sources (Crossref) also return near matches: keep only real author hits.
        want = _fold(surname(author) if " " in author.strip() else author)
        papers = [p for p in papers if any(want in _fold(a) for a in p.authors)]
    if oa_only:
        papers = [p for p in papers if p.open_access or p.pdf_urls]
    if sort == "cited":
        papers.sort(key=lambda p: p.cited_by or 0, reverse=True)
    elif sort == "recent":
        papers.sort(key=lambda p: p.year or 0, reverse=True)
    res.papers = papers[:limit]
    return res


def pdf_filename(p: Paper) -> str:
    first = surname(p.authors[0]) if p.authors and p.authors[0] else "Unknown"
    words = re.findall(r"[A-Za-z0-9]+", p.title)[:8]
    name = f"{p.year or 'nd'}_{first}_{'_'.join(words)}"
    return re.sub(r"[^A-Za-z0-9_\-]", "", name)[:120] + ".pdf"


def download_pdf(p: Paper, folder: Path, log: Callable[[str], None] = print) -> Optional[Path]:
    """Try each legal open-access PDF location; keep the first real PDF."""
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / pdf_filename(p)
    if dest.exists() and dest.stat().st_size > 1000:
        p.pdf_path = str(dest)
        return dest
    candidates = list(p.pdf_urls)
    extra = unpaywall_pdf(p.doi) if p.doi else None
    if extra and extra not in candidates:
        candidates.append(extra)
    for url in candidates:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": http.USER_AGENT, "Accept": "application/pdf"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
        except Exception as exc:
            log(f"    {urllib.parse.urlparse(url).netloc}: {str(exc)[:80]}")
            continue
        if not data.startswith(b"%PDF"):
            log(f"    {urllib.parse.urlparse(url).netloc}: not a PDF (probably a web page), skipped")
            continue
        dest.write_bytes(data)
        p.pdf_path = str(dest)
        return dest
    return None


def bibtex(p: Paper) -> str:
    first = (surname(p.authors[0]) if p.authors and p.authors[0] else "anon").lower()
    word = (re.findall(r"[A-Za-z]{4,}", p.title) or ["paper"])[0].lower()
    key = re.sub(r"\W", "", f"{first}{p.year or ''}{word}")
    fields = {"title": "{" + p.title + "}", "author": " and ".join(a for a in p.authors if a),
              "journal": p.journal, "year": str(p.year or ""), "doi": p.doi or "",
              "pmid": p.pmid or "", "url": p.url}
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields.items() if v)
    return f"@article{{{key},\n{body}\n}}\n"


def ris(p: Paper) -> str:
    lines = ["TY  - JOUR", f"TI  - {p.title}"] + [f"AU  - {a}" for a in p.authors if a]
    for tag, val in (("JO", p.journal), ("PY", p.year), ("DO", p.doi), ("UR", p.url), ("AB", p.abstract)):
        if val:
            lines.append(f"{tag}  - {val}")
    return "\n".join(lines + ["ER  - ", ""])


# ---------------------------------------------------------------- links

def papers_for_dataset(ds: Dataset, limit: int = 10) -> List[Paper]:
    """Papers describing or using a dataset: its own publication links first, then papers citing it."""
    out: Dict[str, Paper] = {}
    for ident in ds.publications:
        try:
            p = lookup_any(ident.replace("PMID:", ""))
        except http.HttpError:
            p = None
        if p:
            p.found_in.append("linked from the dataset record")
            out[p.key] = p
    accession = ds.doi if ds.source in ("Zenodo", "Figshare", "Dryad") and ds.doi else ds.accession
    if ds.source in ("GEO", "BioStudies", "Zenodo", "Figshare", "Dryad"):
        try:
            for p in papers_citing_accession(accession, limit=limit):
                if p.key not in out:
                    p.found_in.append(f"mentions {accession}")
                    out[p.key] = p
        except http.HttpError:
            pass
    return list(out.values())[:limit]


def datasets_for_paper(p: Paper) -> Dict[str, List[str]]:
    found = dict(p.accessions)
    try:
        for k, v in accessions_in_fulltext(p).items():
            found[k] = sorted(set(found.get(k, []) + v))
    except http.HttpError:
        pass
    p.accessions = found
    return found
