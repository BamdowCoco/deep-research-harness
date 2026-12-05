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
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass(slots=True)
class SearchHit:
    title: str
    url: str
    snippet: str
    #: 检索服务自带的排序分（0–3，越高越优质）；``None`` 表示该服务不提供。
    #: 它综合了相关性、权威性、时效性，比我们自己按字面重合算的分可靠得多。
    score: float | None = None
    #: 检索服务直接回传的正文（如 DeepSeek 的 ``need_content``）；有它就免去自己抓取。
    content: str = ""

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


class TavilySearch:
    """Tavily 托管搜索：一次调用返回清洗过的正文，支持域名过滤。

    为什么要它：直连搜索引擎解析 HTML，只能拿到前几条标题与摘要，而且各站点
    差异极大（同一问题，DeepSeek 的定价页能返回，OpenAI 的不返回）。托管 API 把
    「找页 + 取正文 + 域名过滤」一次做完，正是这套流水线缺的能力。

    :param api_key: Tavily 的 API key（``tvly-`` 开头）。
    :param base_url: 接口地址，默认官方 endpoint。
    :param include_domains: 只在这些域名里找；为空表示不限。
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.tavily.com/search",
        include_domains: list[str] | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url
        self.include_domains = include_domains or []

    async def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        """调 Tavily 取结果。

        :param query: 检索词。
        :param limit: 最多返回条数。
        :return: 命中列表；未配置 key 或调用失败时返回空列表（由上层如实反映无结果）。
        """
        if not self.api_key:
            return []
        payload: dict[str, object] = {
            "api_key": self.api_key,
            "query": query,
            "max_results": max(1, min(limit, 20)),
            "search_depth": "basic",
        }
        if self.include_domains:
            payload["include_domains"] = self.include_domains
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(self.base_url, json=payload)
                response.raise_for_status()
                data = response.json()
        except Exception as exc:  # noqa: BLE001 - 外部接口失败不该中断运行
            logger.info("search.tavily_failed", extra={"error": str(exc)})
            return []

        hits: list[SearchHit] = []
        for item in data.get("results") or []:
            url = str(item.get("url") or "")
            if not url:
                continue
            hits.append(
                SearchHit(
                    title=str(item.get("title") or url),
                    url=url,
                    # Tavily 的 content 是清洗后的正文，直接当摘要用，比 SERP 片段信息量大
                    snippet=str(item.get("content") or "")[:800],
                )
            )
        return hits[:limit]


class DeepSeekSearch:
    """DeepSeek 官方搜索：自研搜索引擎，支持 site: 语法，可一次返回正文。

    为什么优先用它：这是国内可用、且与我们已经配置的 DeepSeek key 共用一套鉴权的
    搜索服务。相比解析搜索引擎 HTML，它直接给出 ``summary``（600–800 字）、可选的
    ``content``（网页正文）与 ``rerank_score``（0–3，≥1.5 为优质），
    还支持 ``site:`` / ``-site:`` 语法——这些正是之前拿不到的东西。

    :param api_key: DeepSeek API key（与对话接口同一把）。
    :param base_url: 接口地址。
    :param need_content: 是否让接口直接回传网页正文（更贵但更省事）。
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.deepseek.com/v1/tools/search",
        need_content: bool = False,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url
        # 默认不取正文：need_content=True 会让每次检索都在服务端抓一遍网页，
        # 20 条查询就是几百秒，直接超过租约（实测 120s / 191s 两次被回收）。
        # 检索只要标题 + 长摘要（600–800 字）就够判断相关性，正文交给抓取环节，
        # 或按需调用 DeepSeek 的 Fetch 接口单页取。
        self.need_content = need_content

    async def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        """调 DeepSeek 搜索接口。

        :param query: 检索词（支持 ``site:`` 语法）。
        :param limit: 最多返回条数。
        :return: 命中列表；无 key 或调用失败时返回空列表。
        """
        if not self.api_key:
            return []
        payload: dict[str, object] = {
            "query": query[:128],
            "count": max(1, min(limit, 50)),
            "need_content": self.need_content,
        }
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    self.base_url,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=payload,
                )
                response.raise_for_status()
                data = response.json()
        except Exception as exc:  # noqa: BLE001 - 外部接口失败不该中断运行
            logger.info("search.deepseek_failed", extra={"error": str(exc)})
            return []

        hits: list[SearchHit] = []
        for item in data.get("results") or []:
            url = str(item.get("url") or "")
            if not url:
                continue
            # 正文优先（需要时），其次长摘要；snippet 只有 100–200 字，信息量最弱
            body = str(item.get("content") or "") or str(item.get("summary") or "")
            raw_score = item.get("rerank_score")
            hits.append(
                SearchHit(
                    title=str(item.get("title") or url),
                    url=url,
                    snippet=(body or str(item.get("snippet") or ""))[:800],
                    score=float(raw_score) if raw_score is not None else None,
                    content=str(item.get("content") or ""),
                )
            )
        return hits[:limit]


def get_search_provider(provider: str | None = None, api_key: str | None = None) -> SearchProvider:
    """按名字选搜索实现：``searxng`` / ``bing`` / ``tavily`` / ``deepseek``，其余一律 mock。

    :param provider: 检索源名；为 ``None`` 时退回配置。
        设置页改的检索源存在数据库里，调用方要把值传进来——否则改了也不生效。
    :param api_key: 需要鉴权的检索源用的 key；不传时退回环境变量。
        模型 key 存在数据库里，调用方从 ``app_settings`` 取出来传进来才生效。
    :return: 满足 ``SearchProvider`` 协议的实例。
    """
    settings = get_settings()
    name = (provider or settings.search_provider or "mock").lower()
    if name == "searxng":
        return SearxngSearch(settings.searxng_base_url)
    if name == "bing":
        return BingSearch()
    if name == "tavily":
        return TavilySearch(api_key or settings.tavily_api_key)
    if name == "deepseek":
        return DeepSeekSearch(api_key or settings.llm_api_key)
    return MockSearch()
