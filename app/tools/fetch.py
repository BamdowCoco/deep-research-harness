"""抓取正文：检索只给摘要，报告要引用原文。

职责
    - 给定若干 URL，取回 HTML 并用 trafilatura 抽正文；
    - 失败、超时、抽不出来时返回空串，由调用方回退到摘要。

为什么必须抓全文
    SearXNG 返回的是几十字的 ``content``，只能当「这页讲什么」的线索。
    证据需要的是**原文里的完整句子**；只拿摘要时，抽出来的「证据」必然是碎片，
    报告最后只能拼出几句不相干的话——这是「答非所问」的第一层原因。

边界
    - 只做一次直连抓取，不处理 JS 渲染、不绕反爬；
    - 并发上限默认 6，单个超时 8 秒，避免拖垮一个节点；
    - 正文截断到 4000 字：够抽证据，又不至于把库和提示词撑爆。
"""

from __future__ import annotations

import asyncio

import httpx

from app.core.logging import get_logger

logger = get_logger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; deep-research-harness/0.1; "
        "+https://github.com/) AppleWebKit/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
_MAX_CHARS = 4000
#: 单请求超时。抓不到正文就退回摘要，所以宁可早点放弃：8 秒的设定会让慢站点
#: 把整个检索段拖长近一倍，而这类站点即使抓回来常常也只有反爬页。
_DEFAULT_TIMEOUT = 3.0


def _extract(html: str) -> str:
    """从 HTML 里抽正文，失败返回空串。"""
    try:
        import trafilatura

        text = trafilatura.extract(
            html,
            include_comments=False,
            include_tables=True,
            favor_recall=True,
        )
        return (text or "").strip()
    except Exception as exc:  # noqa: BLE001 - 抽不出来就当没有，不让整条链路失败
        logger.warning("fetch.extract_failed", extra={"error": str(exc)})
        return ""


async def fetch_one(client: httpx.AsyncClient, url: str) -> str:
    """抓一个 URL 的正文。

    :param client: 复用的异步 HTTP 客户端。
    :param url: 目标地址。
    :return: 正文；失败返回空串，不抛异常。
    """
    try:
        response = await client.get(url, headers=_HEADERS, follow_redirects=True)
        if response.status_code >= 400:
            logger.info("fetch.http_error", extra={"url": url, "status": response.status_code})
            return ""
        content_type = response.headers.get("content-type", "")
        if "html" not in content_type and "text" not in content_type:
            return ""
        return _extract(response.text)[:_MAX_CHARS]
    except Exception as exc:  # noqa: BLE001 - 单页失败不影响其它页
        logger.info("fetch.failed", extra={"url": url, "error": str(exc)})
        return ""


async def fetch_html(url: str, *, timeout: float = _DEFAULT_TIMEOUT) -> str:
    """抓一个 URL 的**原始 HTML**（用来找子页链接，不做正文抽取）。

    :param url: 目标地址。
    :param timeout: 单请求超时（秒）。
    :return: HTML 文本；失败返回空串，不抛异常。
    """
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url, headers=_HEADERS, follow_redirects=True)
            if response.status_code >= 400:
                return ""
            return response.text
    except Exception as exc:  # noqa: BLE001 - 拿不到链接就当这页没有子页
        logger.info("fetch.html_failed", extra={"url": url, "error": str(exc)})
        return ""


async def fetch_texts(
    urls: list[str],
    *,
    concurrency: int = 10,
    timeout: float = _DEFAULT_TIMEOUT,
    budget: float | None = None,
    host_timeout: float | None = None,
) -> dict[str, str]:
    """并发抓多页正文。

    ``host_timeout`` 是**单页总时长上限**：``timeout`` 只约束一次读，慢速分块响应的
    站点可以一直往外吐字节、永远不触发读超时（实测一个节点在抓取阶段跑了 808 秒、
    只抓到 5 页，并因此被租约回收重跑）。按页卡总时长，慢站只会自己缺席。

    ``budget`` 是整批墙钟上限：到点返回**已抓到的部分**，不让个别站点拖住整轮。

    :param urls: 目标地址列表（调用方负责去重与限量）。
    :param concurrency: 并发上限。
    :param timeout: 单请求读超时（秒）。
    :param budget: 整批墙钟上限（秒）；``None`` 表示不设。
    :param host_timeout: 单页总时长上限（秒）；``None`` 表示不设。
    :return: ``url -> 正文``；抓不到的条目值为空串。
    """
    if not urls:
        return {}

    semaphore = asyncio.Semaphore(concurrency)
    results: dict[str, str] = {}

    async with httpx.AsyncClient(timeout=timeout) as client:

        async def worker(url: str) -> None:
            async with semaphore:
                if host_timeout is None:
                    results[url] = await fetch_one(client, url)
                    return
                try:
                    results[url] = await asyncio.wait_for(
                        fetch_one(client, url), timeout=host_timeout
                    )
                except TimeoutError:
                    logger.info("fetch.host_timeout", extra={"url": url})
                    results[url] = ""

        tasks = [asyncio.create_task(worker(url)) for url in urls]
        if budget is None:
            await asyncio.gather(*tasks)
        else:
            _done, pending = await asyncio.wait(tasks, timeout=budget)
            for task in pending:
                task.cancel()
            if pending:
                logger.warning(
                    "fetch.budget_exceeded",
                    extra={"budget": budget, "pending": len(pending)},
                )

    return results
