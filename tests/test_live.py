"""Optional live checks against real repositories: pytest -m live"""
import pytest

from spatial_data_agent.query import parse_query
from spatial_data_agent.sources import get_sources

pytestmark = pytest.mark.live


@pytest.mark.parametrize("name", ["zenodo", "geo", "figshare", "biostudies", "dryad"])
def test_repository_answers(name):
    [src] = get_sources([name])
    results = src.search(parse_query("Xenium"), limit=3)
    assert isinstance(results, list)
    if results:
        assert results[0].title and results[0].url.startswith("http")
