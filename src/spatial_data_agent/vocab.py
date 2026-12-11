"""Controlled vocabularies used to parse queries and to infer metadata from text.

Each entry maps a canonical value to the phrases that indicate it. Matching is
case-insensitive and on word boundaries. Order matters for platforms: more
specific names (e.g. "Visium HD") are listed before the general ones they
contain ("Visium").
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

PLATFORMS: Dict[str, List[str]] = {
    "Xenium": ["xenium prime", "xenium 5k", "xenium"],
    "Visium HD": ["visium hd", "visiumhd", "visium-hd"],
    "Visium": ["visium", "10x spatial gene expression"],
    "MERSCOPE": ["merscope", "merfish", "vizgen"],
    "CosMx": ["cosmx", "cosmx smi", "nanostring smi", "spatial molecular imager"],
    "Stereo-seq": ["stereo-seq", "stereoseq", "stomics"],
    "Slide-seq": ["slide-seqv2", "slide-seq", "slideseq"],
    "seqFISH": ["seqfish+", "seqfish"],
    "STARmap": ["starmap"],
    "CODEX/PhenoCycler": ["phenocycler", "codex"],
    "GeoMx": ["geomx", "digital spatial profiler"],
    "Molecular Cartography": ["molecular cartography", "resolve biosciences"],
    # single-cell (dissociated) platforms
    "10x Chromium": ["10x chromium", "chromium", "10x genomics chromium", "10x single cell",
                     "10x 3'", "10x 5'", "10x 3’", "10x 5’", "10x flex", "gem-x"],
    "Smart-seq": ["smart-seq3", "smart-seq2", "smart-seq", "smartseq2", "smartseq"],
    "Drop-seq": ["drop-seq", "dropseq", "indrop", "indrops"],
    "Parse/SPLiT-seq": ["split-seq", "parse biosciences", "evercode"],
    "BD Rhapsody": ["bd rhapsody", "rhapsody"],
    "Seq-Well": ["seq-well", "seqwell"],
}

SINGLE_CELL_PLATFORMS = {"10x Chromium", "Smart-seq", "Drop-seq", "Parse/SPLiT-seq", "BD Rhapsody", "Seq-Well"}
SPATIAL_PLATFORMS = set(PLATFORMS) - SINGLE_CELL_PLATFORMS

SINGLE_CELL_PHRASES = [
    "single-cell", "single cell", "scrna-seq", "scrnaseq", "scrna", "snrna-seq", "snrnaseq", "snrna",
    "single-nucleus", "single nucleus", "sc-rna-seq", "single-cell rna-seq", "dissociated",
]
SPATIAL_PHRASES = ["spatial", "spatially", "in situ", "spatial transcriptomics", "spatially resolved"]

# Bulk tumor genomics (TCGA-style data): expression, mutations, copy number, clinical, cell lines.
GENOMICS_DATA_TYPES: Dict[str, List[str]] = {
    "expression": ["bulk rna-seq", "bulk rnaseq", "rna-seq", "rnaseq", "gene expression", "expression", "transcriptome",
                   "expression profiling", "mrna"],
    "mutation": ["mutation", "mutations", "somatic", "maf", "snv", "snvs", "variants", "whole exome", "wes",
                 "whole genome", "wgs", "dna sequencing"],
    "copy_number": ["copy number", "copy-number", "cnv", "cnvs", "cna", "cnas", "gistic"],
    "clinical": ["clinical", "survival", "outcome", "prognosis", "treatment response"],
    "methylation": ["methylation"],
    "cell_line": ["cell line", "cell lines", "ccle", "depmap", "cancer cell line"],
}
GENOMICS_PHRASES = sorted({p for v in GENOMICS_DATA_TYPES.values() for p in v} |
                          {"tcga", "gdc", "cbioportal", "cptac", "icgc", "genomic", "genomics", "dna", "rna",
                           "pan-cancer", "pancancer", "bulk"})

# Search terms to send to repositories for each platform (broader than the
# phrases above, so we don't miss records that only name the vendor).
PLATFORM_SEARCH_TERMS: Dict[str, List[str]] = {
    "Xenium": ["Xenium"],
    "Visium HD": ["Visium HD"],
    "Visium": ["Visium"],
    "MERSCOPE": ["MERSCOPE", "MERFISH"],
    "CosMx": ["CosMx"],
    "Stereo-seq": ["Stereo-seq"],
    "Slide-seq": ["Slide-seq"],
    "seqFISH": ["seqFISH"],
    "STARmap": ["STARmap"],
    "CODEX/PhenoCycler": ["CODEX", "PhenoCycler"],
    "GeoMx": ["GeoMx"],
    "Molecular Cartography": ["Molecular Cartography"],
    "10x Chromium": ["10x Chromium"],
    "Smart-seq": ["Smart-seq2", "Smart-seq3"],
    "Drop-seq": ["Drop-seq"],
    "Parse/SPLiT-seq": ["SPLiT-seq", "Parse Biosciences"],
    "BD Rhapsody": ["BD Rhapsody"],
    "Seq-Well": ["Seq-Well"],
}

SPECIES: Dict[str, List[str]] = {
    "Homo sapiens": ["homo sapiens", "human", "humans", "patient", "patients"],
    "Mus musculus": ["mus musculus", "mouse", "mice", "murine"],
    "Rattus norvegicus": ["rattus norvegicus", "rat", "rats"],
    "Danio rerio": ["danio rerio", "zebrafish"],
    "Macaca mulatta": ["macaca mulatta", "macaque", "rhesus"],
    "Drosophila melanogaster": ["drosophila"],
}

TISSUES: Dict[str, List[str]] = {
    "lung": ["lung", "lungs", "pulmonary", "nsclc", "luad", "lusc"],
    "breast": ["breast", "mammary"],
    "liver": ["liver", "hepatic", "hepatocellular", "hcc"],
    "ovary": ["ovary", "ovarian"],
    "colon": ["colon", "colorectal", "crc", "colonic", "rectal"],
    "intestine": ["intestine", "intestinal", "ileum", "duodenum", "jejunum"],
    "stomach": ["stomach", "gastric"],
    "pancreas": ["pancreas", "pancreatic", "pdac"],
    "prostate": ["prostate"],
    "kidney": ["kidney", "renal"],
    "brain": ["brain", "cortex", "hippocampus", "cerebellum", "glioma", "glioblastoma"],
    "skin": ["skin", "melanoma", "dermal", "epidermis"],
    "lymph node": ["lymph node", "lymph nodes"],
    "tonsil": ["tonsil", "tonsils"],
    "spleen": ["spleen", "splenic"],
    "heart": ["heart", "cardiac", "myocardium"],
    "bone marrow": ["bone marrow"],
    "uterus": ["uterus", "uterine", "endometrium", "endometrial"],
    "cervix": ["cervix", "cervical"],
    "bladder": ["bladder", "urothelial"],
    "thyroid": ["thyroid"],
    "head and neck": ["head and neck", "hnscc", "oral"],
    "placenta": ["placenta", "placental"],
    "embryo": ["embryo", "embryonic"],
    "synovium": ["synovium", "synovial"],
}

DISEASES: Dict[str, List[str]] = {
    "cancer": [
        "cancer", "cancers", "tumor", "tumors", "tumour", "tumours", "carcinoma",
        "adenocarcinoma", "neoplasm", "malignant", "nsclc", "luad", "lusc", "hcc",
        "pdac", "crc", "melanoma", "glioblastoma", "glioma", "lymphoma", "sarcoma",
        "hnscc", "oncology",
    ],
    "healthy": ["healthy", "normal tissue", "non-diseased", "control tissue"],
    "fibrosis": ["fibrosis", "fibrotic", "ipf"],
    "inflammation": ["inflammation", "inflammatory", "colitis", "arthritis", "ibd"],
    "neurodegeneration": ["alzheimer", "alzheimer's", "parkinson", "neurodegeneration", "als"],
    "infection": ["covid", "covid-19", "sars-cov-2", "infection", "tuberculosis"],
}

ANNOTATION_PHRASES = [
    "annotated", "annotation", "annotations", "cell type", "cell types",
    "cell-type", "celltype", "labels", "labelled", "labeled",
]
REFERENCE_PHRASES = [
    "scrna-seq reference", "scrna reference", "single-cell reference",
    "single cell reference", "scrna-seq", "snrna-seq", "paired single-cell",
    "matched single-cell",
]
PRESERVATION = {"FFPE": ["ffpe", "formalin-fixed"], "fresh frozen": ["fresh frozen", "fresh-frozen", "oct"]}


def _pattern(phrase: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(phrase.lower()) + r"(?![a-z0-9])")


_CACHE: Dict[str, re.Pattern] = {}


def has_phrase(text: str, phrase: str) -> bool:
    pat = _CACHE.get(phrase)
    if pat is None:
        pat = _CACHE[phrase] = _pattern(phrase)
    return bool(pat.search(text))


def find_all(text: str, vocab: Dict[str, List[str]]) -> List[str]:
    """Return every canonical value whose phrases occur in text (in vocab order)."""
    low = text.lower()
    found = []
    for canonical, phrases in vocab.items():
        if any(has_phrase(low, p) for p in phrases):
            found.append(canonical)
    return found


def find_first(text: str, vocab: Dict[str, List[str]]) -> Optional[str]:
    hits = find_all(text, vocab)
    return hits[0] if hits else None


def modalities(text: str) -> List[str]:
    """Which data types a piece of text talks about: "spatial", "single-cell" or both."""
    low = text.lower()
    found = []
    platforms = find_platforms(low)
    if any(p in SPATIAL_PLATFORMS for p in platforms) or any(has_phrase(low, p) for p in SPATIAL_PHRASES):
        found.append("spatial")
    if any(p in SINGLE_CELL_PLATFORMS for p in platforms) or any(has_phrase(low, p) for p in SINGLE_CELL_PHRASES):
        found.append("single-cell")
    if any(has_phrase(low, p) for p in GENOMICS_PHRASES):
        found.append("cancer-genomics")
    return found


def find_platforms(text: str) -> List[str]:
    """Platforms named in text; "Visium" is dropped when only "Visium HD" is meant."""
    low = text.lower()
    hits = find_all(low, PLATFORMS)
    if "Visium HD" in hits and "Visium" in hits:
        stripped = low
        for p in PLATFORMS["Visium HD"]:
            stripped = _pattern(p).sub(" ", stripped)
        if not any(has_phrase(stripped, p) for p in PLATFORMS["Visium"]):
            hits.remove("Visium")
    return hits
