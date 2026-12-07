"""检索阶段的按题统计：契约是「(hit, query) 配对」，不是纯 hit 列表。

回归背景：`_per_question_stats` 曾按 `for hit, query in pending` 解包，
但调用点传进去的 `pending` 已被转成纯 ``SearchHit`` 列表，四个课题连着
failed：``cannot unpack non-iterable SearchHit object``。这条用例锁住契约。
"""

from app.services.runs import _per_question_stats


class _Hit:
    def __init__(self, url: str) -> None:
        self.url = url


def test_per_question_stats_maps_hits_targets_body() -> None:
    plan = [
        {"question": "问题一", "queries": ["q1", "q2"]},
        {"question": "问题二", "queries": ["q3"]},
    ]
    pending = [
        (_Hit("https://a.example/1"), "q1"),
        (_Hit("https://a.example/2"), "q2"),
        (_Hit("https://b.example/1"), "q3"),
        (_Hit("https://c.example/1"), "q3"),
    ]
    targets = ["https://a.example/1", "https://b.example/1"]
    fetched = {"https://a.example/1": "正文", "https://b.example/1": ""}

    stats = _per_question_stats(plan, pending, targets, fetched)

    assert stats[0]["hits"] == 2
    assert stats[0]["targets"] == 1
    assert stats[0]["body"] == 1
    assert stats[1]["hits"] == 2
    assert stats[1]["targets"] == 1
    assert stats[1]["body"] == 0


def test_per_question_stats_ignores_unknown_query() -> None:
    plan = [{"question": "只有一题", "queries": ["q1"]}]

    stats = _per_question_stats(plan, [(_Hit("https://x/1"), "别的词")], [], {})

    assert stats[0]["hits"] == 0