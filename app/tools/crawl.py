"""深页跟进：从首页/导航页里挑出真正能回答问题的子页。

为什么需要
    搜索结果大量落在站点首页（``qdrant.tech/``、``milvus.io/``），首页上只有营销口号；
    能回答「架构 / 定价 / 基准 / 硬件要求」的是深页（``/docs/concepts``、
    ``/pricing``、``/docs/benchmarks``）。这些页面搜索引擎未必给，但首页上一定有链接。

怎么挑
    只跟同站链接，且路径或链接文字命中「资料类型」词（docs、pricing、benchmark、
    architecture、requirements…），按命中强度排序取前几条。宁少勿滥：多抓一页的
    代价是多一次请求与一次正文解析。

边界
    只做「从已经抓到的 HTML 里挑链接」，不递归爬站、不猜 URL；抓不到就返回空。
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

#: 命中这些词的链接更可能回答实质问题；权重高的排在前面。
_DEEP_HINTS: tuple[tuple[str, int], ...] = (
    ("pricing", 5),
    ("price", 4),
    ("benchmark", 5),
    ("performance", 3),
    ("architecture", 4),
    ("concept", 3),
    ("overview", 2),
    ("requirement", 4),
    ("hardware", 3),
    ("docs", 3),
    ("documentation", 3),
    ("guide", 2),
    ("quickstart", 1),
    ("faq", 1),
)

_ANCHOR = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_SKIP = re.compile(r"(login|signin|signup|cart|terms|privacy|careers|blog|community|events)", re.I)


def _hint_score(text: str) -> int:
    """链接的提示词得分。

    :param text: 链接地址 + 链接文字（小写）。
    :return: 命中词的权重之和。
    """
    return sum(weight for word, weight in _DEEP_HINTS if word in text)


def deep_links(base_url: str, html: str, *, limit: int = 3) -> list[str]:
    """从一页 HTML 里挑出同站的深页链接。

    :param base_url: 该页地址（用于把相对链接补全、判断同站）。
    :param html: 原始 HTML。
    :param limit: 最多返回几条。
    :return: 绝对 URL 列表，按相关度降序；没有合适链接时返回空列表。
    """
    host = (urlparse(base_url).netloc or "").lower()
    if not host or not html:
        return []

    scored: list[tuple[int, str]] = []
    seen: set[str] = set()
    for raw_href, raw_text in _ANCHOR.findall(html):
        href = raw_href.strip()
        if not href or href.startswith(("#", "mailto:", "javascript:")):
            continue
        absolute = urljoin(base_url, href)
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https") or parsed.netloc.lower() != host:
            continue
        clean = absolute.split("#")[0].rstrip("/")
        if clean in seen or clean == base_url.rstrip("/"):
            continue
        text = _TAG.sub("", raw_text).strip().lower()
        score = _hint_score(f"{parsed.path.lower()} {text}")
        if score <= 0 or _SKIP.search(parsed.path):
            continue
        seen.add(clean)
        scored.append((score, clean))

    scored.sort(key=lambda pair: -pair[0])
    return [url for _score, url in scored[:limit]]