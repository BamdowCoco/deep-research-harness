"""规划器：无 key 时规则拆题可复现；价格题过滤按画像 archetype 门控。"""

from app.graph.planner import plan_questions, rule_plan, trim_pricing_questions


def test_rule_plan_splits_by_separators() -> None:
    questions = rule_plan("Qdrant、Milvus、pgvector 的成本，召回，运维")

    assert len(questions) >= 3
    assert all(questions)


def test_rule_plan_falls_back_to_three_questions() -> None:
    questions = rule_plan("向量数据库选型")

    assert len(questions) == 3
    assert "核心结论" in questions[0]


async def test_plan_questions_without_key_uses_rules() -> None:
    plan, usage = await plan_questions("向量数据库选型")

    # 规则版没有检索词，question 与 query 相同
    assert [item["question"] for item in plan] == rule_plan("向量数据库选型")
    assert all(item["queries"] == [item["question"]] for item in plan)
    assert usage.total == 0  # 规则拆题不调模型，不花钱


def test_trim_pricing_keeps_one_for_industry_archetype() -> None:
    plan = [
        {"question": "各平台的商业模式发生了什么变化", "queries": ["a"]},
        {"question": "API 定价档位有哪些调整", "queries": ["b"]},
        {"question": "托管版的计费单位与成本差异", "queries": ["c"]},
        {"question": "就业与劳动结构受到什么影响", "queries": ["d"]},
    ]

    kept = trim_pricing_questions(plan, "行业影响")

    # 第二条价格题（计费/成本）被裁，其余保留
    assert [item["question"] for item in kept] == [
        "各平台的商业模式发生了什么变化",
        "API 定价档位有哪些调整",
        "就业与劳动结构受到什么影响",
    ]


def test_trim_pricing_skips_generated_archetypes() -> None:
    # 模型生成的画像（如地铁题的「交通影响评估」）不裁：成本题是合法维度（D32 回归）
    plan = [
        {"question": "通勤效率发生了什么变化", "queries": ["a"]},
        {"question": "票价补贴带来的财政成本有多大规模", "queries": ["b"]},
        {"question": "沿线居住成本与地价如何演变", "queries": ["c"]},
        {"question": "规划审批流程经历了哪些调整", "queries": ["d"]},
    ]

    assert trim_pricing_questions(plan, "交通影响评估") == plan


def test_trim_pricing_never_drops_below_three() -> None:
    plan = [
        {"question": "定价档位如何", "queries": ["a"]},
        {"question": "计费单位是什么", "queries": ["b"]},
        {"question": "成本差异多大", "queries": ["c"]},
    ]

    # 过滤后只剩 1 条——宁可整体不裁，也不把证据池砍到没法写报告
    assert trim_pricing_questions(plan, "行业影响") == plan
