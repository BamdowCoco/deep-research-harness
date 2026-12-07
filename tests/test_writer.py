"""writer 纯函数测试：表格占位行清洗。

原与重排的 parse_keep 测试同放 test_rerank.py；LLM 重排撤销（决策记录 D29）后移到这里。
"""

from app.graph.writer import strip_empty_columns, strip_placeholder_rows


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

def test_strip_empty_columns_drops_all_placeholder_column() -> None:
    # 「年代」列五行全是「未载」时必须整列删掉：留着会让读者以为资料极差
    markdown = (
        "| 阶段 | 年代 | 定义 |\n"
        "| --- | --- | --- |\n"
        "| 曲线拟合 | 未载 | 区分训练/泛化误差 |\n"
        "| 偏差方差 | 未载 | 误差呈 U 型 |\n"
    )
    cleaned = strip_empty_columns(markdown)
    assert "年代" not in cleaned
    assert "曲线拟合" in cleaned and "偏差方差" in cleaned


def test_strip_empty_columns_keeps_partially_filled_column() -> None:
    markdown = (
        "| 方法 | 年份 | 说明 |\n"
        "| --- | --- | --- |\n"
        "| A | 1992 | 首次提出 |\n"
        "| B | 未载 | 后续改进 |\n"
    )
    cleaned = strip_empty_columns(markdown)
    assert "年份" in cleaned
