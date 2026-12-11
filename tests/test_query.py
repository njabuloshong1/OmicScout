from spatial_data_agent.query import parse_query


def test_full_request():
    q = parse_query("Find human lung cancer Xenium datasets with at least 1,000 genes")
    assert q.platforms == ["Xenium"]
    assert q.species == "Homo sapiens"
    assert q.tissues == ["lung"]
    assert q.diseases == ["cancer"]
    assert q.min_genes == 1000
    assert q.keywords == []


def test_single_word_platforms():
    assert parse_query("Xenium").platforms == ["Xenium"]
    assert parse_query("Merscope").platforms == ["MERSCOPE"]
    assert parse_query("MERFISH mouse brain").platforms == ["MERSCOPE"]
    assert parse_query("CosMx").platforms == ["CosMx"]


def test_unknown_platform_kept_as_keyword():
    q = parse_query("Atera")
    assert q.platforms == []
    assert q.keywords == ["Atera"]
    assert "Atera" in q.search_text()


def test_visium_hd_not_double_counted():
    assert parse_query("Visium HD colorectal").platforms == ["Visium HD"]
    assert set(parse_query("Visium and Visium HD").platforms) == {"Visium HD", "Visium"}


def test_numbers_and_flags():
    q = parse_query("ovarian cancer spatial transcriptomics with at least 500 genes, existing cell-type "
                    "annotations and a corresponding scRNA-seq reference")
    assert q.tissues == ["ovary"] and q.min_genes == 500
    assert q.require_annotations and q.require_reference
    assert parse_query("CosMx 6k genes or more").min_genes == 6000
    assert parse_query("Xenium Prime 5K breast").min_genes == 5000
    assert parse_query("MERSCOPE >= 100,000 cells").min_cells == 100000


def test_ffpe_and_describe():
    q = parse_query("FFPE human breast Xenium")
    assert q.preservation == "FFPE"
    assert "Xenium" in q.describe() and "FFPE" in q.describe()
