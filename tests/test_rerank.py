"""来源重排的解析与表格占位行清洗（纯函数）。"""

from app.graph.rerank import parse_keep
from app.graph.writer import strip_placeholder_rows


def test_parse_keep_normalises_and_bounds() -> None:
    payload = '```json\n{"keep": [3, "1", 9, 2, 2]}\n```'

    assert parse_keep(payload, total=3) == [1, 2, 3]


def test_parse_keep_rejects_bad_payload() -> None:
    assert parse_keep("no json here", total=3) == []
    assert parse_keep('{"keep": "1,2"}', total=3) == []
    assert parse_keep('{"keep": []}', total=3) == []


def test_strip_placeholder_rows_removes_only_data_rows() -> None:
    markdown = """| 对比项 | Qdrant | Milvus |
|---|---|---|
| 架构 | 轻量单节点 | 存算分离 |
| 最低配置 | 资料未说明 | 资料未说明 |
| 定价 | 未覆盖 | ¥1.25/CU·h |
"""

    cleaned = strip_placeholder_rows(markdown)

    assert "资料未说明" not in cleaned
    assert "未覆盖" not in cleaned
    assert "轻量单节点" in cleaned
    # 一侧缺数据时保留这一行，缺的那格变成破折号
    assert "¥1.25/CU·h" in cleaned
    assert "| 定价 | — | ¥1.25/CU·h |" in cleaned
    # 表头与分隔行必须留着，否则表格结构坏掉
    assert cleaned.count("| 对比项 |") == 1
    assert "|---|" in cleaned


def test_strip_placeholder_rows_keeps_plain_paragraphs() -> None:
    markdown = "正文里提到「资料未说明」是允许的，它不是表格行。"

    assert strip_placeholder_rows(markdown) == markdown
