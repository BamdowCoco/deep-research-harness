"""深页跟进与定向评测仓：把「首页营销页」换成能回答问题的页面。"""

from app.tools.benchmarks import curated_hits
from app.tools.crawl import deep_links

PAGE = """
<html><body>
<a href="/docs/">文档</a>
<a href="/pricing">定价</a>
<a href="/docs/benchmarks">基准测试</a>
<a href="/login">登录</a>
<a href="https://other.example.com/pricing">外部定价</a>
<a href="/blog/why-we-built">博客</a>
</body></html>
"""


def test_deep_links_prefers_pricing_and_benchmark() -> None:
    links = deep_links("https://qdrant.tech/", PAGE, limit=3)

    assert "https://qdrant.tech/pricing" in links
    assert "https://qdrant.tech/docs/benchmarks" in links
    # 登录页、博客、外站都不该被跟
    assert all("login" not in link and "blog" not in link for link in links)
    assert all("other.example.com" not in link for link in links)


def test_deep_links_returns_empty_without_links() -> None:
    assert deep_links("https://qdrant.tech/", "<html></html>") == []


def test_curated_hits_only_for_benchmark_questions() -> None:
    hits = curated_hits("Qdrant 与 Milvus 的查询延迟、吞吐量和召回率对比基准")

    assert any("VectorDBBench" in hit.url for hit in hits)
    assert any("ann-benchmarks" in hit.url for hit in hits)


def test_curated_hits_ignores_non_benchmark_question() -> None:
    assert curated_hits("RAG 的基本原理是什么") == []


def test_curated_hits_unrelated_domain_empty() -> None:
    assert curated_hits("C++ 内存序基准测试") == []