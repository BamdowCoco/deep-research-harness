"""研究画像：先判断「这是哪类课题」，再决定怎么拆、找什么资料、怎么写。

为什么要有这一步
    之前的流水线只有一个隐含画像——「选型比价」。于是「AI 对互联网行业的影响」
    被拆成 API 定价题，「中国网络用语盘点」找不到任何盘点类资料。问题不在模型，
    在于提示词里写死的资料类型与报告形态只覆盖这一族课题。

怎么做
    - 预设画像按关键词命中（覆盖常见类型），作为示例与兜底；命中带两道防线
      （领域门槛 + 弱词最低分），防止「影响」这类泛化词把民生课题误分类；
    - 画像描述五件事：要覆盖的维度、该找的资料类型、问题问法、报告形态、验收标准；
    - 下游只读画像：planner 按维度出题、search 按资料类型分配名额、writer 按形态组织。

边界
    这里只产出「描述」，不直接拼提示词；且 source_types 必须能映射到真实通道
    （网页 / arxiv / GitHub / 官方文档），否则忽略——防止画像写出搜不到的资料。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: 画像可用的资料通道；不在这个集合里的资料类型一律忽略。
CHANNELS = {
    "官方文档",
    "定价页",
    "论文",
    "代码仓",
    "行业报告",
    "新闻媒体",
    "社区讨论",
    "榜单盘点",
    "学术综述",
    "博物馆/档案",
    "法规原文",
}


@dataclass(frozen=True)
class ResearchProfile:
    """一类课题的研究画像。"""

    archetype: str
    #: 必须覆盖的维度（3–6 条），planner 按它出题。
    dimensions: tuple[str, ...]
    #: 该找的资料类型，须落在 :data:`CHANNELS` 里。
    source_types: tuple[str, ...]
    #: 直接拼进检索词的限定词（如「盘点」「榜单」）。
    search_qualifiers: tuple[str, ...]
    #: 问题的问法。
    question_style: str
    #: 报告的形态。
    report_shape: str
    #: 验收标准：什么样的报告算合格。
    acceptance: str
    #: 命中关键词（用于规则分类）。
    hints: tuple[str, ...] = field(default_factory=tuple)
    #: 领域门槛词：非空时课题至少含其一，该预设才参与打分。
    #: 针对「hint 本身太泛」的预设——如「行业影响」靠一个「影响」就能命中，
    #: 实测把地铁通勤课题分成了 AI 行业口径；没有行业语境就不该用它。
    requires: tuple[str, ...] = field(default_factory=tuple)
    #: 课题出现这些词时该预设不适用（如「历史演进」不接「概念/术语」类课题）。
    excludes: tuple[str, ...] = field(default_factory=tuple)


#: 预设画像。命中 hints 时直接采用；未命中时由模型现场生成（见 profile_agent）。
PRESETS: tuple[ResearchProfile, ...] = (
    ResearchProfile(
        archetype="选型比价",
        dimensions=("对象能力", "成本与计费", "适用边界"),
        source_types=("官方文档", "定价页", "论文"),
        search_qualifiers=("official documentation", "pricing", "benchmark"),
        question_style="问对象之间的可核对比差异，不问同口径实测数字",
        report_shape="结论给「什么条件下选谁」+ 场景/推荐/依据表",
        acceptance="每个推荐都有官方出处；不得用同一口径外的数字对比",
        hints=("对比", "选型", "vs", "哪个好", "取舍", "比较"),
    ),
    ResearchProfile(
        archetype="规范梳理",
        dimensions=("协议结构", "版本演进", "实现与生态"),
        source_types=("官方文档", "代码仓", "论文"),
        search_qualifiers=("specification", "official docs", "version"),
        question_style="问规范怎么定义、各版本差异在哪",
        report_shape="结论 + 结构说明 + 版本对照表",
        acceptance="每条定义能指到规范章节或官方仓库",
        hints=("协议", "规范", "标准", "工作原理", "是什么"),
    ),
    ResearchProfile(
        archetype="行业影响",
        dimensions=("应用形态", "商业模式", "就业与劳动", "监管与合规"),
        source_types=("行业报告", "新闻媒体", "学术综述"),
        search_qualifiers=("行业报告", "市场数据", "news", "analyst"),
        question_style="问「因此行业会怎样变化」，不问文档怎么规定",
        report_shape="结论写变化与传导机制 + 变化/证据/影响表",
        acceptance="每个维度至少一节；成本与参数词占比 < 20%",
        hints=("影响", "冲击", "变革", "行业", "格局"),
        requires=("行业", "产业", "市场", "竞争", "商业"),
    ),
    ResearchProfile(
        archetype="趋势预测",
        dimensions=("现状基线", "驱动因素", "已出现的信号", "不确定性与分歧"),
        source_types=("行业报告", "新闻媒体", "论文"),
        search_qualifiers=("趋势", "预测", "forecast", "roadmap"),
        question_style="问已经发生什么、哪些信号指向下一步",
        report_shape="结论分开「已发生 / 可能发生 / 不确定」三档",
        acceptance="预测必须标注依据与置信度；不得把愿望写成趋势",
        hints=("趋势", "未来", "前景", "展望"),
    ),
    ResearchProfile(
        archetype="政策解读",
        dimensions=("条文要点", "适用范围与时点", "合规要求", "争议与执行难点"),
        source_types=("法规原文", "官方文档", "新闻媒体"),
        search_qualifiers=("法规", "regulations", "official text", "生效"),
        question_style="问条文怎么规定、对谁生效、何时生效",
        report_shape="结论 + 条文要点表 + 合规清单",
        acceptance="关键结论必须引原文条款号；不得用二手解读替代原文",
        hints=("政策", "法规", "监管", "合规", "法案"),
    ),
    ResearchProfile(
        archetype="评测综述",
        # 实体第一（D37 体检）：「公开结果」先于「评测口径」，先给读者结果再谈方法论
        dimensions=("公开结果", "评测口径", "可复现性", "结论边界"),
        source_types=("论文", "代码仓", "官方文档"),
        search_qualifiers=("benchmark", "evaluation", "paper", "results"),
        question_style="问用什么口径测、结果在哪、能否复现",
        report_shape="结论 + 口径对照表 + 结果摘录",
        acceptance="每个数字须标明数据集与配置；跨口径数字不得直接比较",
        hints=("评测", "基准", "benchmark", "打分", "榜单"),
    ),
    ResearchProfile(
        archetype="盘点清单",
        # 维度必须实体第一（D37）：实测「覆盖范围」排头时拆题 3/4 是元问题
        # （口径/分类/发布时间），流行语盘点报告一个词条都没列全。
        dimensions=("代表性条目与出处", "词条含义与用法", "分类与共性", "榜单口径与覆盖范围"),
        source_types=("榜单盘点", "新闻媒体", "社区讨论"),
        search_qualifiers=("盘点", "榜单", "年度", "top"),
        question_style="问有哪些、各自怎么用、从哪来",
        report_shape="结论 + 分类清单表 + 每条一个出处",
        acceptance="每条入选都要有可核对的出处；时间敏感条目必须标年份",
        hints=("盘点", "排行", "榜单", "十大", "热门"),
    ),
    ResearchProfile(
        archetype="历史演进",
        dimensions=("时间分期", "关键转折", "地域与群体差异", "遗留影响"),
        source_types=("学术综述", "博物馆/档案", "新闻媒体"),
        search_qualifiers=("历史", "演变", "起源", "history", "timeline"),
        question_style="问何时、为何发生转折，以及它留下了什么",
        report_shape="结论 + 时间线表 + 分期叙述",
        acceptance="每个分期要有断代依据；不得把不同地域的事混成一条线",
        hints=("历史", "演变", "更迭", "起源", "发展史", "进化史", "断代"),
        # 「历史演进」只接有断代/分期可依据的课题：必须出现时间锚点，
        # 且谈的是概念/术语/定义时直接出局（那类要找教材、综述与学术争论，
        # 不是朝代与考古——实测「过拟合概念的起源与演变」被这条预设接走后覆盖 1/5）。
        requires=("史", "朝", "代", "时期", "世纪", "古代", "近代", "年代", "考古", "断代"),
        excludes=("概念", "术语", "定义", "理论", "思想", "学派", "含义"),
    ),
    ResearchProfile(
        archetype="影响分析",
        dimensions=("作用机制", "受影响方", "正负效应", "长期后果与争议"),
        source_types=("论文", "行业报告", "新闻媒体"),
        search_qualifiers=("影响", "impact", "study", "review"),
        question_style="问通过什么机制、影响了谁、程度如何",
        report_shape="结论 + 影响链表 + 正反证据对照",
        acceptance="正反两面都要有证据；单一来源不得支撑整体结论",
        hints=("影响", "作用", "利弊", "后果"),
    ),
    ResearchProfile(
        archetype="观念史",
        dimensions=("问题的提出", "主要观点谱系", "关键分歧", "当代意义"),
        source_types=("学术综述", "论文", "新闻媒体"),
        search_qualifiers=("philosophy", "history of ideas", "论争", "debate"),
        question_style="问不同立场怎么论证、分歧的根源在哪",
        report_shape="结论 + 观点谱系表 + 争议焦点",
        acceptance="须呈现至少两种对立立场及其代表文献；不得只写一方",
        hints=("人与自然", "关系", "观念", "哲学", "伦理", "探讨", "理解", "认识"),
    ),
)


#: 泛化弱提示词：在课题句里太常见，单独命中不足以判定课题类型。
#: 实测「城市地铁…对房价的影响」靠一个「影响」命中「行业影响」预设，
#: 拿到 AI 行业口径的维度，报告整体跑偏。弱词可以参与计分，
#: 但「只靠弱词命中且总分不够」的预设不算胜出——宁可返回 None 交给模型现场生成。
WEAK_HINTS = frozenset({"影响", "作用", "变革", "关系", "探讨", "理解", "认识", "标准", "是什么"})
#: 只靠弱词命中时的最低总分：低于它就当作「没看出课题类型」。
_MIN_WEAK_ONLY_SCORE = 2


def classify(topic: str) -> ResearchProfile | None:
    """按关键词判断课题属于哪类画像（三道防线）。

    防线一（必须包含）：预设声明了 ``requires`` 时，课题至少含一个门槛词才参与打分。
    防线二（不得包含）：预设声明了 ``excludes`` 时，课题命中任一排除词就直接出局——
    「概念/术语/定义」这类课题谈的是含义演变，不该被「历史演进」（断代、朝代）接走。
    防线三（弱词最低分）：命中词全部落在 :data:`WEAK_HINTS` 且总分不足
    ``_MIN_WEAK_ONLY_SCORE`` 时不算胜出。

    三道防线都拦下时返回 ``None``，由模型现场生成专属画像。
    并列时保留 PRESETS 里靠前的预设（与原行为一致）。

    :param topic: 研究课题。
    :return: 命中的预设画像；都不命中返回 ``None``（交给模型现场生成）。
    """
    lowered = (topic or "").lower()
    best: tuple[int, ResearchProfile] | None = None
    for profile in PRESETS:
        if profile.requires and not any(word.lower() in lowered for word in profile.requires):
            continue
        if profile.excludes and any(word.lower() in lowered for word in profile.excludes):
            continue
        hits = [hint for hint in profile.hints if hint.lower() in lowered]
        score = len(hits)
        if not score:
            continue
        if score < _MIN_WEAK_ONLY_SCORE and all(hint.lower() in WEAK_HINTS for hint in hits):
            continue
        if best is None or score > best[0]:
            best = (score, profile)
    return best[1] if best else None


def brief(profile: ResearchProfile) -> str:
    """把画像渲染成一段给模型看的中文说明。

    :param profile: 研究画像。
    :return: 用于拼接进拆题/写作提示词的文本。
    """
    dims = "、".join(profile.dimensions)
    sources = "、".join(profile.source_types)
    quals = "、".join(profile.search_qualifiers)
    return (
        f"课题类型：{profile.archetype}。\n"
        f"必须覆盖的维度：{dims}。\n"
        f"该找的资料类型：{sources}（检索词请带这些限定词：{quals}）。\n"
        f"问题问法：{profile.question_style}。\n"
        f"报告形态：{profile.report_shape}。\n"
        f"验收标准：{profile.acceptance}。"
    )


def sanitize(profile: ResearchProfile) -> ResearchProfile:
    """把画像里不可用的资料类型去掉，避免写出搜不到的要求。

    :param profile: 原始画像。
    :return: 过滤后的画像；资料类型被清空时补一个「新闻媒体」兜底。
    """
    allowed = tuple(item for item in profile.source_types if item in CHANNELS)
    if not allowed:
        allowed = ("新闻媒体",)
    dims = tuple(profile.dimensions[:6])
    return ResearchProfile(
        archetype=profile.archetype,
        dimensions=dims or ("背景", "现状", "影响"),
        source_types=allowed,
        search_qualifiers=profile.search_qualifiers[:6],
        question_style=profile.question_style,
        report_shape=profile.report_shape,
        acceptance=profile.acceptance,
        hints=profile.hints,
        requires=profile.requires,
    )


def keyword_profile(topic: str) -> ResearchProfile:
    """不经过模型也能拿到的画像：命中预设就用预设，否则用通用画像。

    :param topic: 研究课题。
    :return: 画像（保证非空）。
    """
    hit = classify(topic)
    if hit is not None:
        return sanitize(hit)
    return sanitize(
        ResearchProfile(
            archetype="通用研究",
            dimensions=("背景与定义", "关键事实", "争议与限制", "结论"),
            source_types=("新闻媒体", "官方文档", "学术综述"),
            search_qualifiers=("盘点", "现状", "study"),
            question_style="问清楚是什么、为什么重要、有哪些公认事实",
            report_shape="结论 + 分节叙述 + 必要的小表",
            acceptance="每个结论都要有一手或权威二手出处",
            hints=(),
        )
    )


__all__ = [
    "CHANNELS",
    "PRESETS",
    "WEAK_HINTS",
    "ResearchProfile",
    "brief",
    "classify",
    "keyword_profile",
    "sanitize",
    "re",
]

def profile_from_output(output: dict, topic: str) -> ResearchProfile:
    """把 profile 节点写进 ``run_steps`` 的输出还原成画像。

    :param output: 步骤输出的字典（含 archetype / dimensions / source_types / brief）。
    :param topic: 研究课题，用于兜底。
    :return: 画像；字段缺失时退回关键词分类。
    """
    archetype = str(output.get("archetype") or "").strip()
    dimensions = tuple(str(item) for item in output.get("dimensions") or [])
    if not archetype or not dimensions:
        return keyword_profile(topic)
    return sanitize(
        ResearchProfile(
            archetype=archetype,
            dimensions=dimensions,
            source_types=tuple(str(item) for item in output.get("source_types") or []),
            search_qualifiers=(),
            question_style="",
            report_shape="",
            acceptance="",
            hints=(),
            requires=(),
        )
    )
