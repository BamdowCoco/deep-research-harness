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


def test_requires_gates_are_declared_explicitly() -> None:
    # 声明了 requires 的预设必须逐个点名：新增门槛时要有意识地更新本测试，
    # 免得哪天悄悄给某个预设加门槛，把合法课题挡在门外。
    gated = sorted(p.archetype for p in PRESETS if p.requires)
    assert gated == sorted(["行业影响", "历史演进"])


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

def test_concept_history_is_not_history_evolution() -> None:
    # 「过拟合概念的起源与定义演变」被「历史演进」接走后覆盖只有 1/5：
    # 概念史要找教材、综述与学术争论，不是朝代与考古。excludes 里含「概念/定义」即出局。
    assert classify("“过拟合”概念的起源、定义演变与不同场景下的内涵区别") is None


def test_history_preset_requires_time_anchor() -> None:
    # 必须有时间锚点（史/朝/代/世纪…）才走「历史演进」；
    # 「蒙太奇剪辑手法的起源与演变」没有锚点，交给模型现场生成更合适。
    assert classify("蒙太奇剪辑手法的起源、分类与电影应用演变") is None
    assert classify("中国服装更迭史：分期、转折与地域差异") is not None
    assert classify("中国服装更迭史：分期、转折与地域差异").archetype == "历史演进"


def test_history_preset_declares_excludes() -> None:
    by_name = {p.archetype: p for p in PRESETS}
    assert by_name["历史演进"].excludes, "历史演进必须声明排除词，否则概念史会被接走"
