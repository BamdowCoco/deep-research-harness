"""已知基准仓：把「基准 / 召回 / 延迟」类问题直接接到公认的评测仓库。

为什么需要
    通用搜索对「A 与 B 谁的 QPS 更高」只会给首页和营销页；真正的对比数字长在
    ``VectorDBBench``、``ANN-Benchmarks`` 这类开源评测仓里，它们的结果表可以直接
    抓成正文当证据。与其指望搜索引擎召回，不如维护一份很小的定向表。

为什么用「关键词 → 仓库」而不是写死某个课题
    表里是「领域词 → 该领域的公认评测仓」，换到 NLP、推荐系统同样成立；
    新增领域只需要加一行，不绑定具体厂商。

边界
    只给「入口 URL」，内容仍走既有的抓取与证据链路；表里没有的领域返回空，
    不猜、不拼 URL。
"""

from __future__ import annotations

from app.tools.search import SearchHit

#: 领域关键词 → 该领域的公认评测仓（GitHub owner/repo）。
_REGISTRY: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        (
            "vector database",
            "向量数据库",
            "qdrant",
            "milvus",
            "pinecone",
            "weaviate",
            "hnsw",
            "ivf",
        ),
        ("zilliztech/VectorDBBench", "erikbern/ann-benchmarks"),
    ),
    (
        ("rag", "retrieval augmented", "检索增强"),
        ("explodinggradients/ragas",),
    ),
    (
        ("llm inference", "latency", "throughput", "推理延迟"),
        ("vllm-project/vllm",),
    ),
)

#: 只有问题在问「对比 / 基准 / 数字」时才把仓库塞进来，否则会把实现仓当评测仓。
_BENCH_WORDS = (
    "benchmark", "bench", "recall", "latency", "throughput", "qps",
    "基准", "召回", "延迟", "吞吐",
)


def curated_hits(query: str) -> list[SearchHit]:
    """按问题关键词返回该领域公认的评测仓。

    :param query: 检索词或问题原句。
    :return: 命中列表（可能为空）；URL 指向仓库主页，正文由抓取阶段取 README。
    """
    lowered = (query or "").lower()
    if not any(word in lowered for word in _BENCH_WORDS):
        return []

    hits: list[SearchHit] = []
    for hints, repos in _REGISTRY:
        if not any(hint in lowered for hint in hints):
            continue
        for repo in repos:
            hits.append(
                SearchHit(
                    title=f"{repo}（公认评测仓）",
                    url=f"https://github.com/{repo}",
                    snippet="该领域的公开基准实现，README 通常附结果表与复现命令",
                )
            )
    return hits