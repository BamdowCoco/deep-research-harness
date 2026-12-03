"""搜索 provider：mock 的确定性与去重。"""

import pytest

from app.tools.search import MockSearch, SearchHit


@pytest.mark.asyncio
async def test_mock_search_is_deterministic() -> None:
    provider = MockSearch()
    first = await provider.search("向量数据库选型")
    second = await provider.search("向量数据库选型")

    assert [h.url for h in first] == [h.url for h in second]
    assert all(h.url.startswith("https://example.com/") for h in first)


@pytest.mark.asyncio
async def test_mock_search_respects_limit() -> None:
    hits = await MockSearch().search("任意课题", limit=1)

    assert len(hits) == 1


def test_domain_is_derived_from_url() -> None:
    assert (
        SearchHit(title="t", url="https://a.example.com/x", snippet="s").domain == "a.example.com"
    )
