"""规划器：无 key 时规则拆题可复现。"""

from app.graph.planner import plan_questions, rule_plan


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
