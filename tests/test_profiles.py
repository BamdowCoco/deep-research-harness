"""研究画像规则分类：领域门槛 + 弱 hint 最低分的双防线（纯函数）。

回归背景：实测「城市地铁建设对通勤时间与沿线房价的影响」仅凭「影响」二字
命中「行业影响」预设，地铁题被拆成 AI 行业口径（应用形态/商业模式/就业与劳动），
报告整体跑偏。双防线的目标是：这类课题返回 None，交给模型现场生成专属画像。
"""

from app.graph.profiles import PRESETS, classify, keyword_profile


def test_industry_impact_requires_domain_word() -> None:
    # 只有「影响」不再命中「行业影响」：地铁题不该拿 AI 行业口径
    assert classify("城市地铁建设对通勤时间与沿线房价的影响") is None
    # 有行业语境（门槛词命中 + 影响/行业两分）时照常命中
    hit = classify("大模型对互联网行业的影响")
    assert hit is not None and hit.archetype == "行业影响"


def test_weak_hint_alone_does_not_win() -> None:
    # 「影响分析」预设只靠弱词「影响」得 1 分，不足以判定课题类型
    assert classify("地铁票价调整对低收入通勤者的影响") is None
    # 弱词 + 强词组合（总分 ≥2 且含强词）照常命中
    hit = classify("网课对课堂教学的利弊与影响")
    assert hit is not None and hit.archetype == "影响分析"


def test_single_strong_hint_still_wins() -> None:
    # 单个强词精准命中预设的原设计场景，不能被防线误伤
    hit = classify("盘点近三年的中国网络用语")
    assert hit is not None and hit.archetype == "盘点清单"


def test_only_industry_impact_has_domain_gate() -> None:
    # 目前只有「行业影响」声明了领域门槛；新增门槛预设时请有意识地更新本断言
    gated = [p.archetype for p in PRESETS if p.requires]
    assert gated == ["行业影响"]


def test_keyword_profile_falls_back_to_generic() -> None:
    # 都不命中时退回「通用研究」——这是 _stage_profile 触发模型现场生成的信号
    profile = keyword_profile("城市地铁建设对通勤时间与沿线房价的影响")
    assert profile.archetype == "通用研究"


def test_listing_and_review_presets_lead_with_entities() -> None:
    # 实体维度必须排头（D37）：元信息排头时拆题第一问会变成「如何界定口径」，
    # 盘点报告就一个条目都列不全
    by_name = {p.archetype: p for p in PRESETS}
    assert by_name["盘点清单"].dimensions[0] == "代表性条目与出处"
    assert by_name["评测综述"].dimensions[0] == "公开结果"
