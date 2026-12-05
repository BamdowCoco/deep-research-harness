"""学术与代码通道：绕开「通用搜索给不出原文」的问题，直接问一手来源。

为什么单独做通道
    中文查询交给 Bing，返回的常常是同一批「RAG 是什么」泛文章；加 ``site:`` 限定
    在直连 Bing 的 HTML 版上不生效（实测仍返回词典卡片）。而 arxiv 与 GitHub 的
    公开接口在本机可达，返回的就是论文原文与代码仓——这类来源既贴合「可核查」，
    正文也抓得到，正好补上通用搜索的短板。

怎么路由
    检索词是纯拉丁文（``lost in the middle`` / ``LightRAG``）时走这条通道；
    含中文的检索词继续交给通用搜索。路由按书写体系自动判定，不靠调用方标注。

边界
    只负责「查 + 转成统一命中结构」，不做相关度判断——准入与打分仍在
    :mod:`app.graph.queries` 与 ``app.services.runs`` 里，保持一条规则一条链路。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import httpx

from app.tools.search import SearchHit

_ATOM = {"atom": "http://www.w3.org/2005/Atom"}
_TAGS = re.compile(r"<[^>]+>")


def is_english_query(query: str) -> bool:
    """检索词是否为纯拉丁文查询（据此决定走学术通道还是通用搜索）。

    :param query: 检索词。
    :return: 不含中日韩字符且含拉丁字母时返回 True。
    """
    if re.search(r"[\u4e00-\u9fff\u3040-\u30ff]", query or ""):
        return False
    return bool(re.search(r"[A-Za-z]{2,}", query or ""))


async def search_arxiv(query: str, limit: int = 3) -> list[SearchHit]:
    """查 arxiv：返回论文列表页（摘要页，可抓正文）。

    :param query: 英文检索词。
    :param limit: 最多返回条数。
    :return: 统一命中结构；接口异常时返回空列表。
    """
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            response = await client.get(
                "https://export.arxiv.org/api/query",
                params={"search_query": f"all:{query}", "max_results": limit},
            )
            response.raise_for_status()
            root = ET.fromstring(response.text)
    except Exception:  # noqa: BLE001 - 外部接口异常不该中断运行
        return []

    hits: list[SearchHit] = []
    for entry in root.findall("atom:entry", _ATOM):
        title = " ".join((entry.findtext("atom:title", "", _ATOM) or "").split())
        link = entry.findtext("atom:id", "", _ATOM) or ""
        summary = " ".join((entry.findtext("atom:summary", "", _ATOM) or "").split())
        if title and link:
            hits.append(SearchHit(title=title, url=link, snippet=summary[:400]))
    return hits


def repo_query(query: str, limit: int = 4) -> str:
    """把长检索词截成适合 GitHub 搜索的核心词。

    为什么必须截：GitHub 的仓库搜索是「全词匹配倾向」的，一句话式查询
    （``Qdrant Milvus benchmark QPS latency recall comparison``）常常一条都召不回，
    而 ``vector database benchmark`` 能召回多个。这里只保留前几个内容词。

    :param query: 原始英文检索词。
    :param limit: 保留多少个词。
    :return: 截短后的检索词。
    """
    words = [word for word in re.findall(r"[A-Za-z0-9+#.-]+", query or "") if len(word) > 1]
    return " ".join(words[:limit]) or (query or "").strip()


async def fetch_markdown(url: str, api_key: str, *, timeout: float = 30.0) -> str:
    """用 DeepSeek 的 Fetch 接口取单页正文（Markdown）。

    为什么需要：不少官方页面是 JS 渲染，自己的抓取只拿到几百字（实测
    ``platform.claude.com/pricing`` 只有 340 字），而服务端渲染的 Fetch 能拿全。
    它只在「自己抓到的正文过短」时兜底，不替代常规抓取。

    :param url: 目标地址。
    :param api_key: DeepSeek API key。
    :param timeout: 单请求超时。
    :return: Markdown 正文；未配置 key 或失败时返回空串。
    """
    if not api_key:
        return ""
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                "https://api.deepseek.com/v1/tools/fetch",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"url": url},
            )
            response.raise_for_status()
            payload = response.json()
    except Exception:  # noqa: BLE001 - 兜底失败就用原有结果
        return ""
    return str(payload.get("content") or payload.get("markdown") or "")


async def search_github(query: str, limit: int = 3) -> list[SearchHit]:
    """查 GitHub 仓库：返回仓库主页（可直接抓 README 正文）。

    :param query: 英文检索词（内部会先截成核心词，见 :func:`repo_query`）。
    :param limit: 最多返回条数。
    :return: 统一命中结构；接口异常时返回空列表。
    """
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            response = await client.get(
                "https://api.github.com/search/repositories",
                params={"q": repo_query(query), "per_page": limit, "sort": "stars"},
                headers={"Accept": "application/vnd.github+json"},
            )
            response.raise_for_status()
            payload = response.json()
    except Exception:  # noqa: BLE001 - 外部接口异常不该中断运行
        return []

    hits: list[SearchHit] = []
    for item in payload.get("items") or []:
        url = item.get("html_url") or ""
        if not url:
            continue
        description = item.get("description") or ""
        stars = item.get("stargazers_count") or 0
        hits.append(
            SearchHit(
                title=f"{item.get('full_name') or url}（{stars} stars）",
                url=url,
                snippet=description[:400],
            )
        )
    return hits