"""多题多次基准：判断某项改动是否有正面效果。

用法::

    uv run python scripts/bench.py --tag baseline            # 记录基线
    uv run python scripts/bench.py --tag gap-judged-only     # 改完再跑同名题
    uv run python scripts/bench.py --diff baseline gap-judged-only

为什么要有它：同一题单次运行的证据数波动可达 ±50%，只看一次会把噪声当回归。
这里每题跑 ``--rounds`` 次，报告**中位数与区间**，并要求两次 tag 用同一批题。

指标（每题聚合）：
- evidence：证据条数中位数（信息量）
- covered：覆盖问题数中位数 / 问题总数
- citations：引用条数中位数
- verified：可核查率中位数（引用是否真的落在原文）
- search_s：检索节点耗时中位数
- dropped：准入丢弃率中位数（查检索策略是否被改坏）
- supplement：补搜次数中位数与新增证据中位数（看补搜触发率与收益）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_e2e import run_one  # noqa: E402

OUT_DIR = Path(__file__).resolve().parent.parent / "evals" / "bench"

#: 基准题：覆盖三类不同题材（学科盘点 / 学术争议 / 历史机构），避免只对某一类有效。
TOPICS = [
    "近两年数学领域的重要进展与开放问题",
    "睡眠不足对认知功能的实验证据与争议",
    "欧洲中世纪城堡的防御结构与生活条件",
]


def _median(values: list[float]) -> float:
    return round(statistics.median(values), 2) if values else 0.0


async def _one(topic: str) -> dict[str, Any]:
    row = await run_one(topic)
    return {
        "topic": topic,
        "status": row["status"],
        "evidence": row["evidence"],
        "covered": row["covered_questions"],
        "questions": row["questions"],
        "citations": row["citations"],
        "verified": row["verified_ratio"],
        "search_s": round((row.get("search_ms") or 0) / 1000, 1),
        "dropped": row.get("dropped_rate", 0.0),
        "supplemented": row.get("supplemented", 0),
        "supplement_evidence": row.get("supplement_evidence", 0),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description="多题多次基准")
    parser.add_argument("--tag", help="这次记录的名字（如 baseline / change-1）")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--topics", default="", help="题号，逗号分隔；默认全部")
    parser.add_argument("--diff", nargs=2, metavar=("A", "B"), help="对比两次记录")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if args.diff:
        _render_diff(*args.diff)
        return

    topics = (
        [TOPICS[int(index)] for index in args.topics.split(",")]
        if args.topics
        else TOPICS
    )
    records = []
    for topic in topics:
        for round_index in range(1, args.rounds + 1):
            print(f"\n[{topic[:18]} | 第 {round_index}/{args.rounds} 次]")
            try:
                item = await _one(topic)
            except Exception as exc:  # noqa: BLE001 - 单次失败不该废掉整轮
                print(f"  失败：{type(exc).__name__}: {exc}")
                item = {"topic": topic, "status": "error"}
            records.append(item)
            print(
                f"  状态 {item.get('status')} | 证据 {item.get('evidence')} | "
                f"覆盖 {item.get('covered')}/{item.get('questions')} | "
                f"引用 {item.get('citations')} | 可核查 {item.get('verified')} | "
                f"检索 {item.get('search_s')}s | 丢弃率 {item.get('dropped')} | "
                f"补搜 {item.get('supplemented')} 次 +{item.get('supplement_evidence')}"
            )

    payload = {"tag": args.tag, "rounds": args.rounds, "records": records}
    path = OUT_DIR / f"{args.tag}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写入 {path}")
    _render_summary(payload)


def _aggregate(payload: dict[str, Any]) -> dict[str, dict[str, float]]:
    by_topic: dict[str, list[dict[str, Any]]] = {}
    for item in payload["records"]:
        by_topic.setdefault(item["topic"], []).append(item)
    result: dict[str, dict[str, float]] = {}
    for topic, items in by_topic.items():
        ok = [item for item in items if item.get("status") == "completed"]
        if not ok:
            result[topic] = {"error": 1}
            continue
        result[topic] = {
            "evidence": _median([item["evidence"] for item in ok]),
            "covered": _median([item["covered"] for item in ok]),
            "questions": _median([item["questions"] for item in ok]),
            "citations": _median([item["citations"] for item in ok]),
            "verified": _median([item["verified"] for item in ok]),
            "search_s": _median([item["search_s"] for item in ok]),
            "dropped": _median([item["dropped"] for item in ok]),
            "supplemented": _median([item["supplemented"] for item in ok]),
            "supplement_evidence": _median(
                [item["supplement_evidence"] for item in ok]
            ),
        }
    return result


def _render_summary(payload: dict[str, Any]) -> None:
    print("\n=== 中位数汇总")
    for topic, stats in _aggregate(payload).items():
        if "error" in stats:
            print(f"  {topic[:18]}: 全部失败")
            continue
        print(
            f"  {topic[:18]}: 证据 {stats['evidence']} | 覆盖 "
            f"{stats['covered']}/{stats['questions']} | 引用 {stats['citations']} | "
            f"可核查 {stats['verified']} | 检索 {stats['search_s']}s | "
            f"丢弃率 {stats['dropped']} | 补搜 {stats['supplemented']} 次 "
            f"+{stats['supplement_evidence']}"
        )


def _load(tag: str) -> dict[str, Any]:
    return json.loads((OUT_DIR / f"{tag}.json").read_text(encoding="utf-8"))


def _render_diff(tag_a: str, tag_b: str) -> None:
    left = _aggregate(_load(tag_a))
    right = _aggregate(_load(tag_b))
    keys = [
        ("evidence", "证据", True),
        ("covered", "覆盖", True),
        ("citations", "引用", True),
        ("verified", "可核查", True),
        ("search_s", "检索s", False),
        ("dropped", "丢弃率", False),
        ("supplemented", "补搜次", False),
        ("supplement_evidence", "补进", True),
    ]
    print(f"\n=== {tag_a} → {tag_b}")
    header = "题".ljust(20) + "".join(name.ljust(12) for name, _, _ in
                                      [(k, label, up) for k, label, up in keys])
    print(header)
    for topic in left:
        if topic not in right:
            continue
        cells = [topic[:18].ljust(20)]
        for key, _label, _up in keys:
            before = left[topic].get(key, 0)
            after = right[topic].get(key, 0)
            cells.append(f"{before}→{after}".ljust(12))
        print("".join(cells))


if __name__ == "__main__":
    asyncio.run(main())