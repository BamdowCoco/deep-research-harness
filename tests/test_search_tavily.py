"""托管搜索 provider：Tavily 的结果要能映射成统一的命中结构。"""

import httpx
import pytest

from app.tools.search import TavilySearch


class _Response:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


@pytest.mark.asyncio
async def test_tavily_maps_results(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_post(self, url, json):  # noqa: ANN001 - 替身
        assert json["api_key"] == "tvly-test"
        return _Response(
            {
                "results": [
                    {
                        "url": "https://openai.com/api/pricing",
                        "title": "Pricing",
                        "content": "API 定价按输入/输出分别计费。",
                    }
                ]
            }
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    provider = TavilySearch("tvly-test")

    hits = await provider.search("OpenAI API pricing", limit=3)

    assert len(hits) == 1
    assert hits[0].url == "https://openai.com/api/pricing"
    assert "定价" in hits[0].snippet


@pytest.mark.asyncio
async def test_tavily_without_key_returns_empty() -> None:
    assert await TavilySearch("").search("anything") == []


@pytest.mark.asyncio
async def test_tavily_failure_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(self, url, json):  # noqa: ANN001 - 替身
        raise httpx.ConnectError("blocked")

    monkeypatch.setattr(httpx.AsyncClient, "post", boom)

    assert await TavilySearch("tvly-test").search("anything") == []