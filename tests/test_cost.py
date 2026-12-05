"""计费：金额由响应里的 usage 决定，缓存命中单独打折。"""

from app.graph.budget import LlmUsage, llm_cost_cents, usage_from_payload


def test_usage_reads_cache_hit_tokens() -> None:
    payload = {
        "usage": {
            "prompt_tokens": 2000,
            "completion_tokens": 1000,
            "prompt_cache_hit_tokens": 1500,
        }
    }
    usage = usage_from_payload(payload)

    assert usage.prompt == 2000
    assert usage.completion == 1000
    assert usage.cache_hit == 1500
    assert usage.total == 3000


def test_usage_without_cache_field_means_all_miss() -> None:
    usage = usage_from_payload({"usage": {"prompt_tokens": 500, "completion_tokens": 100}})

    assert usage.cache_hit == 0


def test_cache_hit_is_cheaper_than_miss() -> None:
    # 同样 1 万输入 token：全部命中缓存应明显比全部未命中便宜（取整前差 4 倍）
    hit = llm_cost_cents(10_000, 0, peak=True, cache_hit_tokens=10_000)
    miss = llm_cost_cents(10_000, 0, peak=True, cache_hit_tokens=0)

    assert hit == 1  # 0.05 分/千 × 10 = 0.5 → 1 分
    assert miss == 2  # 0.2 分/千 × 10 = 2 分


def test_peak_is_double_off_peak() -> None:
    off = llm_cost_cents(100_000, 10_000, peak=False)
    peak = llm_cost_cents(100_000, 10_000, peak=True)

    assert peak == off * 2


def test_usage_cost_cents_uses_its_own_cache_split() -> None:
    usage = LlmUsage(prompt=4000, completion=0, cache_hit=4000)

    assert usage.cost_cents(peak=True) == 1