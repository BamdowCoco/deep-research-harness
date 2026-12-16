# deep-research-harness

> 给一个课题，自动拆子问题、检索取证、判定证据、写出带编号引用的报告；
> 每一步可回放、有三重预算、能断点续跑，代码执行跑在隔离沙箱里。

通用 Agent 能把报告写得很长，但有四件事它通常给不了：**结论可溯源、成本有上限、过程可回放、执行有闸门**。
这个项目把四件事做成流水线上的硬约束，而不是提示词里的期望。

## 和通用 Agent 的差别

| 常见问题 | 这里的做法 |
|---|---|
| 报告里有结论，看不出结论来自哪一段原文 | 证据绑定原句，`verifier` 逐条机械核对「引用句是否真的出现在来源正文里」，产出可核查率 |
| 跑多久、花多少没有上限 | 步数 / token / 金额三重预算，节点边界检查；超限停在原处，已产出的报告保留并标 `degraded` |
| 中途崩了只能从头再来 | 每步写一行 `run_steps`；worker 崩溃后租约过期被回收，按步骤跳过已完成的节点继续跑 |
| 代码执行是黑盒 | 先过 AST 白名单，再进无网络、只读根、非 root、限额的容器；敏感场景可加人工审批（LangGraph `interrupt`） |
| 离了外网和模型 key 就跑不动 | 默认 mock 检索 + 规则规划，无 key、无外网也能把全链路跑通 |

## 快速开始

前置：Python 3.12+、[uv](https://docs.astral.sh/uv/)、Node 18+、Docker Desktop（只需要它跑 MySQL）。
下面命令以 Windows 为主；macOS / Linux 只差 `cp` 与路径写法。

### 1. 装依赖

```bash
uv sync                  # 后端依赖（含 dev: pytest / ruff / mypy）
npm --prefix web install # 前端依赖
```

### 2. 准备配置

```text
# Windows（cmd / PowerShell）
copy .env.example .env

# Git Bash / WSL / macOS
cp .env.example .env
```

默认值即可跑通：`SEARCH_PROVIDER=mock`、`LLM_API_KEY` 留空时走规则版规划，不花一分钱。
代价是 mock 的命中固定为 `example.com` 上的占位摘要——它能验证链路、跑评测脚本，但**不能当真实资料**。
要拿真实证据，把 `SEARCH_PROVIDER` 换成 `searxng` / `tavily` / `deepseek`，并在设置页填好对应 key。

### 3. 起数据库并建表

```bash
docker compose up -d mysql      # MySQL 8.4，宿主机端口 3320
uv run alembic upgrade head
```

### 4. 起服务

```powershell
# Windows PowerShell（5.1 与 7 均可）；装了 PowerShell 7 也可以用 pwsh
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev.ps1 start
```

一条命令起三个进程：API（`127.0.0.1:8200`）、worker、前端（`127.0.0.1:5173`）。
PID 与日志落在 `.dev/`，端口已被占用时会跳过而不是重复起一份。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev.ps1 status   # 端口 / PID / 存活
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev.ps1 logs api # 实时跟某个服务的输出
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev.ps1 stop
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev.ps1 start -WithDb  # 顺带起 MySQL
```

`status` 的示例输出（PID 每次不同）：

```text
服务      端口      PID     状态
api      8200     8744    运行中
worker   -        19028   运行中
web      5173     20864   运行中
mysql    3320     -       运行中
```

### 5. 建一个运行

```bash
curl -X POST http://127.0.0.1:8200/api/v1/runs \
  -H "Content-Type: application/json" \
  -d '{"topic":"MCP 协议如何被 Agent 用作工具调用","max_steps":8,"allow_code":false}'
```

返回 `201` 与一条 `queued` 记录：

```json
{"id":"6fb4997f-...","topic":"MCP 协议如何被 Agent 用作工具调用","status":"queued",
 "steps":0,"max_steps":8,"allow_code":false,"tokens":0,"cost_cents":0,
 "max_tokens":200000,"max_cost_cents":500,"cancel_requested":false,"error":null,
 "created_at":"2026-12-16T17:12:36","updated_at":"2026-12-16T17:12:36"}
```

也可以直接开 <http://127.0.0.1:5173> 工作台：新建任务、看轨迹、翻证据板、读报告、跑评测、改设置。

### 6. 看过程

```bash
curl http://127.0.0.1:8200/api/v1/runs/<run_id>            # 状态与用量
curl http://127.0.0.1:8200/api/v1/runs/<run_id>/events     # SSE，逐节点推送
curl http://127.0.0.1:8200/api/v1/runs/<run_id>/evidence   # 证据列表
curl http://127.0.0.1:8200/api/v1/runs/<run_id>/report     # 报告 Markdown（跑完才有）
```

### 7. 跑测试

```bash
uv run pytest -q        # 91 passed
uv run ruff check .     # All checks passed!
```

单测不依赖 MySQL，mock 检索让用例可复现。

### 8. 跑评测（可选）

```bash
uv run python evals/run_eval.py --limit 5   # 先冒烟 5 题
uv run python evals/run_eval.py             # 全部 20 题
```

结果写到 `evals/results/eval-<时间>.json`，评测看板读最新的一份。评测需要数据库已建表、worker 不必须。

## 本地部署

![本地部署拓扑：宿主机上由 scripts/dev.ps1 起 uvicorn(8200)、worker、Vite(5173)；Docker 里跑 mysql(3320)，可选 searxng(8888) 与沙箱镜像](assets/diagrams/03-deployment.png)

三个进程在宿主机上（各自独立、由脚本按 PID 起停），容器只负责 MySQL 与可选的自托管检索；
MySQL 数据在命名卷 `mysql_data` 里，映射到宿主机 3320，避免和本机已有的 3306 撞端口。
沙箱镜像默认不常驻，`SANDBOX_MODE=docker` 时按需 `docker run`，用完即弃。

## 整体架构

![整体架构：浏览器工作台经 FastAPI 建任务，worker 用 SKIP LOCKED 认领后跑主链路（profile → planner → search → evidence → writer → verifier），主链路调用模型/搜索/抓取/沙箱，运行状态与证据落 MySQL，审批子图的状态落 SQLite 检查点](assets/diagrams/01-architecture.png)

| 层 | 组件 | 职责 |
|---|---|---|
| 客户端 | Vue 3 工作台（`:5173`） | 新建任务、轨迹、证据板、报告、评测看板、设置 |
| 服务 | FastAPI（`:8200`，前缀 `/api/v1`） | 只负责读写数据库与入口校验；重活交给 worker |
| 执行 | worker 进程 | `SKIP LOCKED` 认领任务、租约续期、跑主链路、崩溃回收 |
| 执行 | 审批子图（LangGraph） | `interrupt` 挂起等人工，`approve` / `reject` 恢复，批准后才进沙箱 |
| 外部 | 模型 / 搜索 / 抓取 / 沙箱 | 模型走 OpenAI 兼容协议；搜索可换 provider；抓取用 trafilatura；沙箱 local 或 docker |
| 存储 | MySQL 8.4（`:3320`） | `runs`、`run_steps`、`sources`、`evidence`、`reports`、`app_settings` |
| 存储 | SQLite | 审批子图的检查点 `data/checkpoints.db` |

主链路的六个节点：

| 节点 | 做什么 |
|---|---|
| `profile` | 判课题类型。10 类预设按关键词命中（选型比价 / 规范梳理 / 行业影响 / 趋势预测 / 政策解读 / 评测综述 / 盘点清单 / 历史演进 / 影响分析 / 观念史），命中不了交模型现场生成 |
| `planner` | 拆 3–5 个子问题。有模型 key 走模型，无 key 走规则，同一输入可复现 |
| `search` | 逐子问题检索，按 URL 去重落 `sources`；拉丁实体词走论文 / 代码仓通道 |
| `evidence` | 把来源正文切句、按相关度打分抽候选句，再判「能否回答该问题」 |
| `writer` | 按画像取证据、排序，组织成带 `[n]` 角标的 Markdown |
| `verifier` | 逐条核对引用句是否真的在来源原文里，产出可核查率 |

## 主流程

![主流程：建任务入队、worker 认领、profile 判类型、planner 拆子问题、search 检索、evidence 抽句判定、不足时补检索、writer 组织报告、verifier 核对引用，旁注预算闸门、取消、run_steps 与断点续跑](assets/diagrams/02-pipeline.png)

每一步都落在同一套约束上：

- **预算**：节点开跑前读一次用量快照，超过步数 / token / 金额任一上限就抛 `BudgetExceeded`，终态 `budget_exhausted`，已经写出的报告保留并标 `degraded`；
- **取消**：`POST /runs/{id}/cancel` 置标记，检索的并发监听每秒查一次、取证每题查一次，秒级停下；
- **可回放**：每步写 `run_steps`（输入、输出、耗时、token、成本），SSE 与轨迹页都读这张表；
- **续跑**：`run_steps` 就是断点，重跑时跳过已完成节点。

## 接口一览

所有接口都在 `/api/v1` 下。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查 |
| POST | `/runs` | 建运行，返回 `201`；请求体 `topic`、`max_steps`、`max_tokens`、`max_cost_cents`、`allow_code`、`auto_title` |
| GET | `/runs` | 列表，`limit`（1–100，默认 20）与 `offset` |
| GET | `/runs/{id}` | 状态、步数、token、成本 |
| DELETE | `/runs/{id}` | 删除，返回 `204` |
| POST | `/runs/{id}/cancel` | 请求取消 |
| GET | `/runs/{id}/events` | SSE 事件流：先回放已落库步骤，再轮询新步骤，终态发 `done` |
| GET | `/runs/{id}/evidence` | 证据列表 |
| GET | `/runs/{id}/report` | 报告 Markdown |
| POST | `/runs/titles/suggest` | 让模型起标题（没配 key 返回 `409`） |
| GET | `/approvals` | 待审批列表 |
| POST | `/approvals/{id}/approve` | 批准并继续 |
| POST | `/approvals/{id}/reject` | 拒绝，记 `skipped` |
| POST | `/sandbox/execute` | 直接跑一段代码（同样过 AST 白名单与沙箱） |
| GET | `/evals/latest` | 最近一次评测结果 |
| GET | `/evals/overview` | 评测总览 |
| GET / PUT | `/settings` | 读 / 存模型与搜索配置；接口只回脱敏后的 key |
| POST | `/settings/test` | 用当前配置探一次上游 |

## 设计取舍

**1. 引用是否成立必须机械校验，不能交给模型自评。**
`verifier` 只做一件事：核对引用句是否出现在来源正文里。同一个检查器既能给规则版打分，也能给模型版打分，两个版本才有可比性。它证明的是「引用找得到」，不是「结论对」。

**2. 预算按「每次运行」算，在节点边界检查。**
金额统一用「分」；LLM 按配置的输入 / 输出 / 缓存命中单价计费，空峰时段自动减半。检索与抓取按次计入，沙箱按实际耗时记录（单价未定，按 0 计但保留毫秒数）。工具调用的成本与 LLM 的成本分开累加，任何一处超限都停。

**3. `run_steps` 是断点，不是日志。**
worker 用 `SELECT ... FOR UPDATE SKIP LOCKED` 认领，租约 300 秒、按 1/3 间隔续租，所以慢任务不会被误回收。进程死后过期租约被另一个 worker 捡走，按已完成的步骤接着跑——这就是「杀进程不丢进度」的实现方式。

**4. 沙箱的安全来自容器参数，AST 白名单只是第一道门。**
`local` 模式直接跑 `sandbox/runner.py`，只保留 AST 白名单与超时，用于本地调试和单测；`docker` 模式才是无网络、只读根、非 root 的隔离。客户端不判断代码安不安全，越权判断只会让人误以为安全。

**5. LangGraph 只用在一处：需要「挂起再恢复」的审批。**
主链路是顺序节点，断点靠 `run_steps` 而不是图状态。这样引入图框架的理由是具体的，不是「用了图所以显得高级」。

**6. 工具调用走注册表 + 显式循环。**
`app/agent/tools.py` 定义工具（名称、描述、JSON Schema、处理函数、成本说明），`app/agent/loop.py` 是「决策 → 调用 → 观察」的循环。当前注册的有检索取正文（`fetch.pages`）、按需渲染（`fetch.render`）、沙箱执行（`sandbox.run`）、证据不足补检索（`evidence.gap_fill`），每次调用的取舍与耗时写进步骤输出，可回放。

## 技术栈

| 层 | 选型 |
|---|---|
| 语言 / 运行时 | Python 3.12+ |
| Web 框架 | FastAPI + uvicorn，pydantic v2 校验 |
| 数据层 | SQLAlchemy 2（async）+ aiomysql，Alembic 迁移，MySQL 8.4 |
| 编排 | LangGraph（仅审批子图）+ 自建顺序管线 |
| 模型 | 任何 OpenAI 兼容端点（默认 DeepSeek），无 key 降级到规则 |
| 检索 | mock / SearXNG（自托管）/ Tavily / DeepSeek 搜索，按配置切换 |
| 抓取 | httpx + trafilatura |
| 前端 | Vue 3 + Pinia + Vue Router + Vite + TypeScript |
| 运行 | Docker Compose（MySQL、可选 SearXNG）+ PowerShell 起停脚本 |

## 目录结构

```text
app/
  api/v1/endpoints/   runs · events(SSE) · approvals · sandbox · evals · settings · health
  services/           runs（主链路 + 续跑 + 取消）· approvals · evals · settings
  graph/              profile · planner · evidence · writer · report · approval · budget · checkpoint
  agent/              tools（工具注册表）· loop（决策循环）· cost（成本计量与熔断）· builtin
  tools/              search（多 provider）· fetch · scholar · benchmarks · sandbox
  worker/             main（轮询主循环）· lease（SKIP LOCKED 认领与过期回收）
  db/                 models · session · base
sandbox/              runner.py（AST 白名单 + 受限执行）· Dockerfile
evals/                questions.json（20 题）· run_eval.py · results/
web/                  Vue 3 工作台：任务 · 轨迹 · 证据板 · 报告 · 沙箱 · 评测 · 设置
tests/                91 个单测（不依赖数据库）
assets/diagrams/      README 里的架构图源文件与导出图片
scripts/              dev.ps1（起停）· bench.py · 各类 check_* 脚本
alembic/versions/     数据库迁移
```

## 配置

配置走 `.env`（pydantic-settings 读取），也可以在设置页改模型与搜索这几项（存 `app_settings`，接口只回脱敏值）。

| 变量 | 默认 | 说明 |
|---|---|---|
| `DATABASE_URL` | `mysql+aiomysql://research:research@127.0.0.1:3320/research` | 异步连接串 |
| `SEARCH_PROVIDER` | `mock` | `mock` / `searxng` / `tavily` / `deepseek` |
| `SEARXNG_BASE_URL` | `http://127.0.0.1:8888` | 自托管 SearXNG 地址 |
| `LLM_BASE_URL` / `LLM_MODEL` | DeepSeek 官方端点 / `deepseek-flash` | 任何 OpenAI 兼容端点都行 |
| `LLM_API_KEY` | 空 | 留空则规划与写作走规则版 |
| `BUDGET_MAX_STEPS` / `BUDGET_MAX_TOKENS` / `BUDGET_MAX_COST_CENTS` | 24 / 200000 / 500 | 单次运行的三重上限 |
| `SANDBOX_MODE` | `local` | `local`（调试）或 `docker`（隔离） |
| `SANDBOX_IMAGE` | `deep-research-sandbox:0.1` | `docker` 模式下用的镜像 |
| `CHECKPOINT_PATH` | `data/checkpoints.db` | 审批子图的检查点 |
| `WORKER_LEASE_SECONDS` | 300 | 租约时长，执行期间按 1/3 续租 |

跑自托管检索：

```bash
docker compose --profile search up -d searxng   # 8888
# 再把 .env 里的 SEARCH_PROVIDER 改成 searxng
```

## 已知限制

- **只有审批子图是 LangGraph**：主链路是顺序节点，断点靠 `run_steps`，不靠图状态；
- **可核查率不是正确率**：它只证明引用能在原文找到，不证明结论下得对；
- **覆盖度是代理指标**：用「引用数是否达到阈值」近似，没有逐子问题对齐；
- **不做冲突检测**：两份资料互相矛盾时，报告不会主动提示；
- **检索仍有噪声**：纯中文查询只能靠字符重合度过滤，可能漏进少量无关域名；
- **mock 只验证链路**：它的来源是固定的占位摘要，报告里的引用来自摘要而非真实网页，看结论请换真实 provider；
- **成本里的沙箱项只有耗时**：单秒单价未定，目前按 0 计入，金额口径因此偏低。

## 致谢与来源

`trafilatura`（正文抽取）、`LangGraph`（可恢复中断）、`FastAPI` / `SQLAlchemy` / `Vue` 生态。
检索 provider 的接口形态分别遵循各家公开文档。
