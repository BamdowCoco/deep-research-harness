"""预算与取消守卫：在节点边界判断「还能不能往下走」。

职责
    - 把一次运行的已用花费（步数 / token / 金额）与上限对比，超限抛
      :class:`BudgetExceeded`；
    - 每一步从数据库回读 ``cancel_requested``，让 API 进程能叫停 worker 里正在跑的
      那次运行；
    - 提供 token 估算与单价换算，避免每个节点各算一套。

为什么在节点边界检查
    一次运行只有 6–8 个节点，一次边界检查的代价是一条 SELECT；换来的是「不会在
    一个节点跑到一半才发现超支」。节点内部的循环（逐子问题检索）量很小，不做
    细粒度计费。

为什么单独查一次库，而不是复用 ORM 对象
    ``session.get`` 命中身份映射缓存，另一个进程改的 ``cancel_requested`` 不会
    反映到它上面；必须显式 SELECT 才看得到「别人喊停」。这也是取消能跨进程生效
    的原因。

边界
    这里只做判断并抛异常，不改运行状态：终态由
    :func:`app.services.runs.execute_run` 统一落库，保证「为什么停」只有一个出口。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Run


class BudgetExceeded(Exception):
    """某项预算用尽。

    :param limit: 触发的项名（``steps`` / ``tokens`` / ``cost_cents``），前端按它区分文案。
    :param used: 已用量（步数项包含「下一个节点」的预占）。
    :param cap: 该项上限。
    """

    def __init__(self, limit: str, used: int, cap: int) -> None:
        super().__init__(f"预算用尽：{limit} {used}/{cap}")
        self.limit = limit
        self.used = used
        self.cap = cap

    def as_dict(self) -> dict[str, Any]:
        """转成可落 ``run_steps.output`` 的结构。"""
        return {"limit": self.limit, "used": self.used, "max": self.cap}


class RunCancelled(Exception):
    """运行被人工取消（API 置位 ``cancel_requested``），属于正常终态。"""


@dataclass(frozen=True)
class LlmUsage:
    """一次模型调用的 token 用量。

    输入/输出/缓存命中分开记：官方对这三类收不同价，混在一起算出来的钱对不上账单。
    """

    prompt: int = 0
    completion: int = 0
    #: 输入中命中上下文缓存的部分（``prompt_cache_hit_tokens``）。
    cache_hit: int = 0

    @property
    def total(self) -> int:
        """总 token 数。"""
        return self.prompt + self.completion

    def __add__(self, other: LlmUsage) -> LlmUsage:
        return LlmUsage(
            self.prompt + other.prompt,
            self.completion + other.completion,
            self.cache_hit + other.cache_hit,
        )

    def __radd__(self, other: object) -> LlmUsage:
        # 支持 sum() 的 0 + LlmUsage
        return self if other == 0 else NotImplemented

    def cost_cents(self, *, peak: bool | None = None) -> int:
        """按输入/输出/缓存分档折算金额（分）。"""
        return llm_cost_cents(
            self.prompt, self.completion, peak=peak, cache_hit_tokens=self.cache_hit
        )


def usage_from_payload(payload: dict[str, Any]) -> LlmUsage:
    """从模型响应的 ``usage`` 字段取用量；缺失时返回零。

    除输入/输出，还读 ``prompt_cache_hit_tokens``：命中缓存的输入单价只有未命中的
    1/4，不单独记账会系统性多算钱。

    :param payload: 完整的 ``/chat/completions`` 响应体。
    :return: :class:`LlmUsage`。
    """
    usage = payload.get("usage") or {}
    prompt = int(usage.get("prompt_tokens") or 0)
    cache_hit = int(usage.get("prompt_cache_hit_tokens") or 0)
    return LlmUsage(
        prompt=prompt,
        completion=int(usage.get("completion_tokens") or 0),
        cache_hit=min(cache_hit, prompt),
    )


@dataclass(frozen=True)
class Usage:
    """一次预算判断需要的全部数字，纯数据便于单测。"""

    steps: int
    tokens: int
    cost_cents: int
    max_steps: int
    max_tokens: int
    max_cost_cents: int
    cancel_requested: bool


_CJK = re.compile(r"[\u4e00-\u9fff]")


def estimate_tokens(*texts: str) -> int:
    """粗估文本占用的 token 数。

    中文按「1 字 1 token」、其余按「4 字符 1 token」折算（含提示词与输出）。
    不追求精确：有模型响应里的 ``usage`` 时以它为准，这里只用于兜底与预算判断。

    :param texts: 参与估算的若干段文本。
    :return: 估算出的 token 数，恒为非负。
    """
    total = 0
    for text in texts:
        cjk = len(_CJK.findall(text))
        total += cjk + (len(text) - cjk) // 4
    return total


#: DeepSeek 的高峰时段（北京时间，周一到周五）：9–12 点、14–18 点，其余为空闲时段。
_PEAK_HOURS = ((9, 12), (14, 18))


def is_peak_hour(moment: datetime | None = None) -> bool:
    """当前是否处于模型计费的高峰时段。

    :param moment: 参考时间，默认本地时间。
    :return: 高峰返回 True；周末与节假日按空闲处理（节假日无法判断，按周末规则近似）。
    """
    current = moment or datetime.now()
    if current.weekday() >= 5:
        return False
    return any(start <= current.hour < end for start, end in _PEAK_HOURS)


def llm_cost_cents(
    prompt_tokens: int,
    completion_tokens: int,
    *,
    peak: bool | None = None,
    cache_hit_tokens: int = 0,
) -> int:
    """按输入/输出/缓存命中分别计价，返回「分」。

    单价来自 DeepSeek 官方价（deepseek-flash）：高峰输入 ¥2/百万、输出 ¥8/百万、
    命中缓存的输入 ¥0.5/百万；空闲时段一律减半。向上取整，避免小额调用算成 0。

    金额由**响应里的 usage** 驱动，不做「按提示词长度估算」的近似——响应返回多少
    token 就算多少，这样账单才能和厂商对得上。

    :param prompt_tokens: 输入 token 数。
    :param completion_tokens: 输出 token 数。
    :param peak: 是否高峰；``None`` 时按当前北京时间判断。
    :param cache_hit_tokens: 输入中命中缓存的部分（不传则按未命中计）。
    :return: 金额（分）。
    """
    from app.core.config import get_settings

    settings = get_settings()
    factor = 0.5 if not (is_peak_hour() if peak is None else peak) else 1.0
    hit = max(0, min(cache_hit_tokens, prompt_tokens))
    miss = prompt_tokens - hit
    cost = (
        miss / 1000 * settings.llm_input_cents_per_1k
        + hit / 1000 * settings.llm_cache_hit_cents_per_1k
        + completion_tokens / 1000 * settings.llm_output_cents_per_1k
    ) * factor
    return math.ceil(cost) if cost > 0 else 0


def tokens_to_cents(tokens: int, *, cents_per_1k: float) -> int:
    """把 token 数换算成「分」。

    向上取整：宁可多算一分，也不要让小数被截成 0 而失去成本感。

    :param tokens: token 数。
    :param cents_per_1k: 每千 token 的价格（分）。
    :return: 金额（分）。
    """
    return math.ceil(tokens * cents_per_1k / 1000)


def evaluate(usage: Usage, *, next_step_cost: int = 1) -> None:
    """判断是否还能执行下一个节点。

    :param usage: 预算快照。
    :param next_step_cost: 下一个节点预计占用的步数，默认 1。
    :raises RunCancelled: 已请求取消（优先级最高：取消不该被预算文案盖住）。
    :raises BudgetExceeded: 任一项预算不足。
    """
    if usage.cancel_requested:
        raise RunCancelled("运行已被取消")
    if usage.steps + next_step_cost > usage.max_steps:
        raise BudgetExceeded("steps", usage.steps + next_step_cost, usage.max_steps)
    if usage.tokens >= usage.max_tokens:
        raise BudgetExceeded("tokens", usage.tokens, usage.max_tokens)
    if usage.cost_cents >= usage.max_cost_cents:
        raise BudgetExceeded("cost_cents", usage.cost_cents, usage.max_cost_cents)


async def snapshot(session: AsyncSession, run: Run) -> Usage:
    """从数据库读一份最新的预算快照。

    :param session: 数据库会话。
    :param run: 当前运行（只用它的 id，其余字段以库里的为准）。
    :return: :class:`Usage`。
    """
    row = (
        await session.execute(
            select(
                Run.used_steps,
                Run.used_tokens,
                Run.used_cost_cents,
                Run.budget_max_steps,
                Run.budget_max_tokens,
                Run.budget_max_cost_cents,
                Run.cancel_requested,
            ).where(Run.id == run.id)
        )
    ).one()
    return Usage(*row)


async def check_cancelled(session: AsyncSession, run: Run) -> None:
    """节点内部的取消检查：只看取消位，不评估预算。

    为什么需要它：``check`` 只在节点边界跑，而 search 单次要几十秒、
    evidence_judge 可能上百秒——用户点了取消，得等整个节点跑完才生效（实测要几分钟）。
    长循环里每轮调一次这个轻量检查，就能在一两秒内停下。

    :param session: 数据库会话。
    :param run: 当前运行。
    :raises RunCancelled: 已请求取消。
    """
    flag = (
        await session.execute(select(Run.cancel_requested).where(Run.id == run.id))
    ).scalar_one_or_none()
    if flag:
        raise RunCancelled("用户取消")


async def check(session: AsyncSession, run: Run) -> None:
    """节点边界守卫：能继续就静默返回，否则抛异常。

    :param session: 数据库会话。
    :param run: 当前运行。
    :raises RunCancelled: 已请求取消。
    :raises BudgetExceeded: 预算不足。
    """
    evaluate(await snapshot(session, run))