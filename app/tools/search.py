"""搜索工具：统一返回结构，mock 与 SearXNG 两种实现。

为什么先做 mock：CI 与本地无外网时仍能跑通「课题 → 子问题 → 来源」链路；
SearXNG 只是把同一份结构换成 HTTP 调用，替换不影响图。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings


@dataclass(slots=True)
class SearchHit:
    title: str
    url: str
    snippet: str

    @property
    def domain(self) -> str:
        return urlparse(self.url).netloc


class SearchProvider(Protocol):
    async def search(self, query: str, limit: int = 5) -> list[SearchHit]: ...


class MockSearch:
    """确定性 mock：同一个 query 永远返回同一组结果，便于评测复现。"""

    async def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        """返回确定性的 mock 命中。

        URL 只用 ASCII 与 query 哈希，保证可以被 MySQL 索引、也能安全写日志。

        :param query: 检索词。
        :param limit: 最多返回条数，mock 内部截断到 3。
        :return: 稳定的 ``SearchHit`` 列表。
        """
        digest = hashlib.md5(query.encode("utf-8")).hexdigest()[:6]
        ascii_slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")[:20]
        slug = f"{ascii_slug}-{digest}" if ascii_slug else f"topic-{digest}"
        return [
            SearchHit(
                title=f"{query} — 概览 {i + 1}",
                url=f"https://example.com/{slug}/{i + 1}",
                snippet=f"关于「{query}」的第 {i + 1} 条摘要，用于本地链路验证。",
            )
            for i in range(min(limit, 3))
        ]


class SearxngSearch:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    async def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        """调用 SearXNG 的 JSON 接口。

        :param query: 检索词。
        :param limit: 最多返回条数。
        :return: 解析后的命中列表；缺 ``url`` 的条目直接丢弃。
        :raises httpx.HTTPError: 上游不可用时抛出，由调用方决定是否回退 mock。
        """
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(
                f"{self.base_url}/search",
                params={"q": query, "format": "json", "language": "zh-CN"},
            )
            response.raise_for_status()
            data = response.json()

        hits: list[SearchHit] = []
        for item in (data.get("results") or [])[:limit]:
            url = item.get("url")
            if not url:
                continue
            hits.append(
                SearchHit(
                    title=item.get("title") or url,
                    url=url,
                    snippet=item.get("content") or "",
                )
            )
        return hits


class BingSearch:
    """直连 cn.bing.com 的 HTML 结果页。

    为什么需要它：SearXNG 依赖的引擎在部分网络下全部不可达（或被限流），
    而 Bing 的结果页是本机可达的。解析 HTML 比调 API 脆，但作为兜底够用：
    一旦结构变了，``search()`` 返回空列表，上层会如实反映「没搜到」。

    :param base_url: 结果页地址，默认 cn.bing.com。
    """

    _ITEM = re.compile(r'<li class="b_algo".*?(?=<li class="b_algo"|</ol>)', re.S)
    _LINK = re.compile(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
    _SNIPPET = re.compile(r"<p[^>]*>(.*?)</p>", re.S)
    _TAG = re.compile(r"<[^>]+>")

    def __init__(self, base_url: str = "https://cn.bing.com/search") -> None:
        self.base_url = base_url

    async def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        """抓一页 Bing 结果并解析。

        :param query: 检索词。
        :param limit: 最多返回条数。
        :return: 命中列表；解析失败或页面结构变化时返回空列表。
        """
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            response = await client.get(
                self.base_url,
                # 一页多取些：不同查询之间要能去重出足够多的来源
                params={"q": query, "count": 20, "setlang": "zh-CN", "cc": "cn"},
                headers=headers,
            )
            response.raise_for_status()
            page = response.text

        return self.parse(page, limit=limit)

    @classmethod
    def parse(cls, page: str, *, limit: int = 5) -> list[SearchHit]:
        """从结果页 HTML 里解析命中。

        单独抽出来是为了能脱离网络测试：保住结构、换掉联网部分。

        :param page: Bing 结果页 HTML。
        :param limit: 最多返回条数。
        :return: 命中列表；结构变化时返回空列表（不抛异常）。
        """
        import html as html_module

        hits: list[SearchHit] = []
        for block in cls._ITEM.findall(page):
            link = cls._LINK.search(block)
            if not link:
                continue
            url = html_module.unescape(link.group(1))
            if not url.startswith("http"):
                continue
            title = html_module.unescape(cls._TAG.sub("", link.group(2))).strip()
            snippet_match = cls._SNIPPET.search(block)
            snippet = (
                html_module.unescape(cls._TAG.sub("", snippet_match.group(1))).strip()
                if snippet_match
                else ""
            )
            hits.append(SearchHit(title=title or url, url=url, snippet=snippet))
            if len(hits) >= limit:
                break
        return hits


def get_search_provider(provider: str | None = None) -> SearchProvider:
    """按名字选搜索实现：``searxng`` 走 HTTP，其余一律 mock。

    :param provider: ``mock`` / ``searxng``；为 ``None`` 时退回环境变量配置。
        设置页改的检索源存在数据库里，调用方要把值传进来——否则改了也不生效。
    :return: 满足 ``SearchProvider`` 协议的实例。
    """
    settings = get_settings()
    name = (provider or settings.search_provider or "mock").lower()
    if name == "searxng":
        return SearxngSearch(settings.searxng_base_url)
    if name == "bing":
        return BingSearch()
    return MockSearch()
