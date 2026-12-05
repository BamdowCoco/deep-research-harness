# 质量检查：Qdrant 与 Milvus 的性能与成本对比

- 运行：`212b90ce-acde-411d-b1ab-aa1460d2b221`
- 状态：completed　步骤：5　token：14493（输入 3146 / 输出 11347，缓存 384）
- 费用：5 分

## 1. 子问题

- 数量：5（合规）
- 证据分布：最少 1 条 / 最多 12 条
- 零证据：0 个
- 证据偏薄（<2 条）：2 个
- 疑似重复：0 对

## 2. 证据

- 总条数：20
- 低分（<0.12）：3 条（15%）
- 一手域名占比：0%（0/20）
- 域名数：4，最大单域名占比 35%
- 分布：www.cnblogs.com 7、qdrant.org.cn 6、milvus.io 5、qdrant.tech 2

## 3. 报告

- 字数：1712
- 引用角标：16 处，覆盖 8 个来源
- 编号连续 1..k：是
- 缺口说明（资料未…）：3 处
- 未覆盖问题小节：有
- 检索过程元评论：0 处
- 表格占位行：0

## 4. 步骤耗时与检索统计

| 节点 | 状态 | 耗时 | token | 说明 |
|---|---|---|---|---|
| planner | ok | 5.1s | 1781 |  |
| search | ok | 16.3s | 2043 | 丢弃 {'off_topic': 22, 'dictionary': 1}；通道 {'web': 55, 'arxiv': 15, 'github': 0}；抓取 6 篇 |
| evidence_judge | ok | 29.1s | 0 | 证据 20，补搜 1 次 |
| writer | ok | 40.9s | 10669 | 引用 8 处 |
| verifier | ok | 11ms | 0 |  |

## 5. 值得处理的问题

- 一手来源偏少：结论容易依赖二手解读，建议加强论文/官方文档通道。

## 6. 模型评审

- 子问题 4/5　证据 1/5　报告 2/5
- 结论：报告诚实承认数据缺口，但证据几乎不支撑子问题，结论未回答性能成本对比且引用编号与证据不对应。

**问题**

- 证据列表大量与子问题无关：如“Qdrant 是一个 AI 原生…”、“加入 6,000+ 名活跃成员”、“dimension=5”、“let client = Qdrant::from_url…”等不能支撑延迟/吞吐/召回、定价、硬件配置或索引调优。
- 官方基准子问题缺少任何官方 benchmark 数据（数据集、QPS、P99、Recall），仅用 cnblogs 的 P99 评价和 Qdrant 量化宣称；来源不是一手且非对比。
- 云定价子问题没有任何 Qdrant Cloud/Zilliz Cloud 定价页的计费单位或单价，仅用二手博客“Open Core+托管”概括。
- 自托管最低配置子问题只有 Docker 端口和 Python 版本，未给 CPU/内存/磁盘最低配置或资源开销。
- 索引类型与调优、公开论文/开源基准成本效率两个子问题被完全放弃，未在正文给出任何证据或检索结论（只列未覆盖）。
- 报告正文多处出现“给定资料/给定摘录”等检索过程元评论。
- 引用编号 [1]-[8] 与证据列表顺序不对应（如 [1] 实际对应最后一条 Windows pip，[2] 对应 cnblogs P99），且报告无参考文献列表，读者无法核对。
- 结论表格推荐 Qdrant Edge、避开 Milvus Lite pip、选 Zilliz Cloud，均不是对“Qdrant vs Milvus 性能与成本”的回答；“需要全托管 Milvus 时选 Zilliz Cloud”近乎同义反复。
- 使用了“Zilliz Cloud 比 Milvus 快 10 倍”这类营销口径但未在正文审慎处理（或未用于比较），证据质量低。
- 未区分 Qdrant Edge / Qdrant Cloud / Qdrant 自托管与 Milvus Lite / Milvus 集群 / Zilliz Cloud，比较对象混乱。

**可执行的改动**

- 重新检索并补入两家官方 benchmark 报告/博客的原始数据表：数据集、向量维度、索引参数、QPS、P50/P99 延迟、Recall@k；若官方无对比基准，明确写“无官方对比基准”并降级为第三方基准。
- 直接抓取 Qdrant Cloud 与 Zilliz Cloud 定价页，摘录计费维度（CU/小时、集群规格、存储、向量量、请求数）和单价，做成同口径表；不要用二手博客概括代替。
- 抓取 Qdrant 与 Milvus 官方文档的 self-hosting 最低配置/资源建议（CPU、内存、磁盘、Docker 镜像大小），分别列 Qdrant 单机与 Milvus standalone/cluster。
- 补 Qdrant 与 Milvus 官方索引文档（HNSW、IVF、PQ/SQ、量化、过滤、分片、副本）和调优参数，按索引类型/参数/适用场景对比。
- 检索 arXiv、ANN-Benchmarks、VectorDBBench、开源基准仓库中同时包含 Qdrant 与 Milvus 的成本效率数据（QPS/$、Recall/QPS、实例规格），没有就写“未找到同口径数据”。
- 删除正文所有“给定资料/摘录”元评论，改为“现有公开资料未披露…”或直接陈述事实。
- 重建引用编号：按证据列表顺序编号，正文引用与证据逐条对应，并在文末列参考文献 URL。
- 重写结论：只回答性能与成本对比；若数据不足，结论应为“公开资料不足以支持同口径性能/成本对比”，并列出已确认的部署差异，不要推荐 Qdrant Edge 或 Zilliz Cloud。
- 统一比较对象：Qdrant 自托管 vs Milvus standalone/cluster；Qdrant Cloud vs Zilliz Cloud；不要把 Qdrant Edge 与 Milvus 混入主比较。
