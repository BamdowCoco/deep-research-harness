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


def test_bing_parse_extracts_title_url_and_snippet() -> None:
    from app.tools.search import BingSearch

    page = """
    <ol id="b_results">
      <li class="b_algo"><h2><a href="https://qdrant.tech/">Qdrant - Vector Search</a></h2>
        <p>Qdrant is an open-source vector search engine.</p></li>
      <li class="b_algo"><h2><a href="https://milvus.io/docs">Milvus Docs &amp; Guide</a></h2>
        <p>Milvus documentation.</p></li>
    </ol>
    """

    hits = BingSearch.parse(page, limit=5)

    assert [hit.url for hit in hits] == ["https://qdrant.tech/", "https://milvus.io/docs"]
    assert hits[0].title.startswith("Qdrant")
    assert "vector search" in hits[0].snippet
    assert hits[1].title == "Milvus Docs & Guide"


def test_bing_parse_respects_limit_and_skips_relative_urls() -> None:
    from app.tools.search import BingSearch

    page = """
    <li class="b_algo"><h2><a href="/relative">相对链接</a></h2><p>x</p></li>
    <li class="b_algo"><h2><a href="https://a.example/1">A</a></h2><p>a</p></li>
    <li class="b_algo"><h2><a href="https://b.example/2">B</a></h2><p>b</p></li>
    """

    hits = BingSearch.parse(page, limit=1)

    assert len(hits) == 1
    assert hits[0].url == "https://a.example/1"
