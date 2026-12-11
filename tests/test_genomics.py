"""Cancer genomics mode: GDC and cBioPortal (recorded responses), DepMap link."""
import json

from spatial_data_agent import http
from spatial_data_agent.query import parse_query
from spatial_data_agent.sources import get_sources
from spatial_data_agent.sources.cbioportal import CBioPortal
from spatial_data_agent.sources.gdc import GDC
from spatial_data_agent.sources.vendors import VendorPortals
from spatial_data_agent.rank import rank

PROJECTS = {"data": {"hits": [
    {"project_id": "TCGA-LUAD", "name": "Lung Adenocarcinoma", "primary_site": ["Bronchus and lung"],
     "disease_type": ["Adenomas and Adenocarcinomas"], "program": {"name": "TCGA"},
     "summary": {"case_count": 585, "data_categories": [
         {"data_category": "Transcriptome Profiling", "file_count": 2336},
         {"data_category": "Simple Nucleotide Variation", "file_count": 12207},
         {"data_category": "Clinical", "file_count": 1146}]}},
    {"project_id": "CPTAC-3", "name": "CPTAC-Brain, Head and Neck, Kidney, Lung, Pancreas", "primary_site": ["Bronchus and lung", "Pancreas"],
     "disease_type": ["Adenomas and Adenocarcinomas"], "program": {"name": "CPTAC"},
     "summary": {"case_count": 1300, "data_categories": [{"data_category": "Transcriptome Profiling", "file_count": 9}]}},
    {"project_id": "TCGA-BRCA", "name": "Breast Invasive Carcinoma", "primary_site": ["Breast"], "program": {"name": "TCGA"},
     "summary": {"case_count": 1098, "data_categories": [{"data_category": "Transcriptome Profiling", "file_count": 9}]}}]}}
FILES = {"data": {"pagination": {"total": 2}, "hits": [
    {"file_id": "abc", "file_name": "x.rna_seq.augmented_star_gene_counts.tsv", "file_size": 4_000_000, "md5sum": "ff"},
    {"file_id": "def", "file_name": "y.rna_seq.augmented_star_gene_counts.tsv", "file_size": 4_100_000, "md5sum": "ee"}]}}
STUDIES = [
    {"studyId": "luad_tcga_pan_can_atlas_2018", "name": "Lung Adenocarcinoma (TCGA, PanCancer Atlas)",
     "description": "Lung Adenocarcinoma TCGA PanCancer data.", "cancerTypeId": "luad", "publicStudy": True,
     "pmid": "29625048,29596782", "allSampleCount": 566, "importDate": "2026-12-07 19:27:34"},
    {"studyId": "luad_mskcc_2020", "name": "Lung adenocarcinoma (MSK, 2020)", "description": "targeted panel",
     "cancerTypeId": "luad", "publicStudy": True, "allSampleCount": 300},
    {"studyId": "ccle_broad_2019", "name": "Cancer Cell Line Encyclopedia (Broad, 2019)", "description": "CCLE",
     "cancerTypeId": "mixed", "publicStudy": True, "allSampleCount": 1739},
    {"studyId": "brca_tcga", "name": "Breast Invasive Carcinoma (TCGA, Firehose Legacy)", "description": "",
     "cancerTypeId": "brca", "publicStudy": True, "allSampleCount": 1108}]
PROFILES = {
    "luad_tcga_pan_can_atlas_2018": [{"molecularAlterationType": "MUTATION_EXTENDED", "name": "Mutations"},
                                     {"molecularAlterationType": "MRNA_EXPRESSION", "name": "mRNA"},
                                     {"molecularAlterationType": "COPY_NUMBER_ALTERATION", "name": "CNA"}],
    "luad_mskcc_2020": [{"molecularAlterationType": "MUTATION_EXTENDED", "name": "Mutations"}],
    "ccle_broad_2019": [{"molecularAlterationType": "MRNA_EXPRESSION", "name": "mRNA"}],
}


def fake(url, **kw):
    if url.endswith("/projects"):
        return PROJECTS
    if url.endswith("/files"):
        f = json.loads(kw["params"]["filters"])
        fields = {c["content"]["field"]: c["content"]["value"] for c in f["content"]}
        assert fields["access"] == ["open"] and fields["cases.project.project_id"] == ["TCGA-LUAD"]
        assert fields["data_type"] == ["Gene Expression Quantification"]
        return FILES
    if url.endswith("/api/studies"):
        return STUDIES
    if "/molecular-profiles" in url:
        return PROFILES.get(url.split("/studies/")[1].split("/")[0], [])
    raise AssertionError(url)


def test_mode():
    q = parse_query("TCGA lung adenocarcinoma mutations and survival")
    assert q.modality == "cancer-genomics" and q.data_types == ["mutation", "clinical"] and q.tissues == ["lung"]
    assert parse_query("breast cancer bulk RNA-seq").data_types == ["expression"]
    assert parse_query("Xenium lung gene expression").modality == "spatial"
    assert parse_query("lung cancer", modality="cancer-genomics").data_types == ["expression", "mutation", "copy_number", "clinical"]


def test_gdc(monkeypatch):
    monkeypatch.setattr(http, "get_json", fake)
    src = GDC()
    hits = src.search(parse_query("TCGA lung cancer RNA-seq"))
    assert [d.accession for d in hits] == ["TCGA-LUAD/expression"]  # TCGA only, lung only
    d = hits[0]
    assert d.get("n_cases") == 585 and d.get("tissue") == ["lung"] and d.url.endswith("/TCGA-LUAD")
    src.list_files(d)
    assert len(d.files) == 2 and d.files[0].url == "https://api.gdc.cancer.gov/data/abc" and d.files[0].checksum == "md5:ff"
    assert {x.accession for x in src.search(parse_query("lung cancer genomics"))} >= {"TCGA-LUAD/mutation", "CPTAC-3/expression"}
    assert src.search(parse_query("Xenium lung")) == []


def test_cbioportal(monkeypatch):
    monkeypatch.setattr(http, "get_json", fake)
    CBioPortal._cache = None
    src = CBioPortal()
    hits = src.search(parse_query("lung adenocarcinoma copy number"))
    assert [d.accession for d in hits] == ["luad_tcga_pan_can_atlas_2018"]  # the MSK study has no CNA profile
    d = hits[0]
    assert d.get("data_types") == ["clinical", "copy_number", "expression", "mutation"]
    assert d.files[0].url == "https://cbioportal-datahub.s3.amazonaws.com/luad_tcga_pan_can_atlas_2018.tar.gz"
    assert d.publications[0] == "PMID:29625048" and d.get("n_samples") == 566
    lines = src.search(parse_query("cancer cell line expression"))
    assert [x.accession for x in lines] == ["ccle_broad_2019"] and "cell_line" in lines[0].get("data_types")
    assert [x.accession for x in src.search(parse_query("TCGA lung mutations"))] == ["luad_tcga_pan_can_atlas_2018"]
    assert get_sources(["tcga"])[0].name == "GDC"


def test_depmap_link_and_ranking(monkeypatch):
    q = parse_query("cancer cell line expression")
    [link] = VendorPortals().search(q)
    assert link.download == "manual" and "depmap.org" in link.url
    monkeypatch.setattr(http, "get_json", fake)
    CBioPortal._cache = None
    qd = parse_query("lung adenocarcinoma mutations")
    ranked = rank(CBioPortal().search(qd), qd)
    assert any("has mutation" in r for r in ranked[0].reasons)
