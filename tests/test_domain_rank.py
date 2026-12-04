"""域名启发式：不绑定厂商，换领域也能用。"""

from dataclasses import dataclass

from app.services.runs import _authority_score, _domain_of


@dataclass
class _Hit:
    url: str
    title: str = ""


def _hits(*urls: str) -> list[_Hit]:
    return [_Hit(url=url) for url in urls]


def _title_hit(url: str, title: str) -> _Hit:
    return _Hit(url=url, title=title)


def test_authority_uses_title_keywords() -> None:
    official = _title_hit("https://cppreference.com/w/cpp/atomic", "C++ 官方参考文档 atomic")
    blog = _title_hit("https://blog.csdn.net/x", "一篇转载：atomic 笔记")

    assert _authority_score(official) > _authority_score(blog)


def test_domain_of_strips_www_and_port() -> None:
    assert _domain_of("https://www.qdrant.tech/docs/") == "qdrant.tech"
    assert _domain_of("http://127.0.0.1:8090/x") == "127.0.0.1:8090"
    assert _domain_of("not a url") == ""


def test_authority_prefers_docs_and_pricing_pages() -> None:
    docs = _authority_score(_Hit(url="https://example.com/docs/install"))
    pricing = _authority_score(_Hit(url="https://example.com/pricing"))
    blog = _authority_score(_Hit(url="https://example.com/p/12345"))

    assert docs > blog
    assert pricing > blog


def test_authority_prefers_academic_and_government_tlds() -> None:
    assert _authority_score(_Hit(url="https://arxiv.org/abs/2401.00001")) > _authority_score(
        _Hit(url="https://blog.example.com/post")
    )
    assert _authority_score(_Hit(url="https://www.nasa.gov/report")) > _authority_score(
        _Hit(url="https://blog.example.com/post")
    )
