"""跑一遍 20 题评测集，打印指标并把完整结果写成 JSON。

用法：

.. code-block:: text

    uv run python evals/run_eval.py            # 跑全部 20 题
    uv run python evals/run_eval.py --limit 5  # 先跑 5 题冒烟

结果写在 ``evals/results/eval-<时间>.json``，评测看板读最新的一份。
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path

from app.db.session import SessionLocal
from app.services.evals import run_suite

ROOT = Path(__file__).resolve().parent


def load_questions() -> list[dict]:
    """读评测集。"""
    payload = json.loads((ROOT / "questions.json").read_text(encoding="utf-8"))
    return payload["questions"]


async def main() -> None:
    parser = argparse.ArgumentParser(description="跑评测集")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 题（0 = 全部）")
    args = parser.parse_args()

    questions = load_questions()
    if args.limit:
        questions = questions[: args.limit]

    print(f"评测集：{len(questions)} 题")
    result = await run_suite(SessionLocal, questions)

    print(f"\n{'题号':<5}{'类别':<9}{'状态':<18}{'引用':>4}{'来源':>5}{'证据':>5}{'可核查':>8}{'耗时':>8}")
    for row in result["rows"]:
        print(
            f"{row['id']:<5}{row['cat']:<9}{row['status']:<18}"
            f"{row['citations']:>4}{row['sources']:>5}{row['evidence']:>5}"
            f"{row['verified_ratio']:>8.2f}{row['elapsed_ms']:>7}ms"
        )

    summary = result["summary"]
    sandbox = result["sandbox"]
    print("\n—— 汇总 ——")
    done, total = summary["completed"], summary["total"]
    print(f"完成率          {summary['completion_rate']:.0%}  ({done}/{total})")
    print(f"可核查率均值    {summary['verified_ratio_mean']:.2%}")
    print(f"引用数均值      {summary['citations_mean']}")
    print(f"达到预期比例    {summary['expectation_rate']:.0%}  （引用数 ≥ 人工及格线）")
    print(f"单次成本均值    {summary['cost_cents_mean']} 分")
    print(f"token 均值      {summary['tokens_mean']}")
    print(f"耗时 P50 / P95  {summary['latency_p50_ms']}ms / {summary['latency_p95_ms']}ms")
    print(f"沙箱 调用/拦截/跳过  {sandbox['calls']} / {sandbox['blocked']} / {sandbox['skipped']}")
    print("分类：")
    for cat, bucket in summary["by_category"].items():
        print(
            f"  {cat:<9} 完成 {bucket['completed']}/{bucket['total']}，"
            f"引用 {bucket['citations']}"
        )

    out_dir = ROOT / "results"
    out_dir.mkdir(exist_ok=True)
    path = out_dir / f"eval-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(
        json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"), **result},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n结果已写入 {path.relative_to(ROOT.parent)}")


if __name__ == "__main__":
    asyncio.run(main())