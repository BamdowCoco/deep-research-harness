# deep-research-harness

**受控的深度研究流水线**：给一个课题，自动拆子问题、检索取证、判定证据、写出带编号引用的报告——每一步可回放、有预算、可断点续跑，代码执行跑在隔离沙箱里。

> 不追求比通用 Agent 更聪明。Claude Code、ChatGPT Deep Research 作为产品更强；
> 本项目解决的是它们给不了的三件事：**结论可溯源、成本可控、数据不出内网**。

## 和通用 Agent 的差别

| | 通用 Agent | 本项目 |
|---|---|---|
| 结论 | 对不对靠人看 | 每条结论绑定原文引用，机械校验「引用句能否在来源里定位」 |
| 成本 | 跑多久、花多少没上限 | 步数 / token / 金额三重预算，节点边界检查，超限停在原处 |
| 过程 | 黑盒 | 节点级 `run_steps`：输入输出、耗时、token、成本均可回放 |
| 部署 | 数据要出内网 | 默认 mock 检索，可换自托管 SearXNG 与本地模型，离线可跑 |
| 执行 | 代码执行不透明 | 人工审批 + 沙箱容器：无网络、只读根、限额、超时、AST 白名单 |

## 架构

```
课题
 │
 ├─ profile        判课题类型（选型/盘点/历史/影响/观念史…），决定拆题维度与资料类型
 ├─ planner        拆 3–5 个子问题（有 key 走模型，无 key 走规则，可复现）
 ├─ search         逐子问题检索 → 按 URL 去重落 sources
 ├─ evidence_judge 抽候选句 → 模型判定"能否回答该问题" → 落 evidence
 ├─ writer         按相关度取证据，按画像组织报告，生成带 [n] 角标
 ├─ verifier       逐条核对引用句是否真的在来源原文里 → verified_ratio
 │
 └─ 可选：approval（LangGraph interrupt，挂起等人工） → sandbox（隔离执行）
        │
        └─ 拒绝 → 记 skipped，报告照常交付
```

**研究画像（profile）**：预设 10 类（选型比价 / 规范梳理 / 行业影响 / 趋势预测 /
政策解读 / 评测综述 / 盘点清单 / 历史演进 / 影响分析 / 观念史），按关键词命中；
命中不了时由模型现场生成。画像决定四件事：要覆盖哪些维度、该找哪类资料、
问题怎么问、报告长什么样——这是"同一套流水线跑多种课题"的关键。
详见 `docs/学习/10-研究画像与课题多样化.md`。

治理层贴着整条链路：

- **预算**：每个节点开跑前读一次快照，超限抛 `BudgetExceeded`，终态 `budget_exhausted`，已产出的报告保留（标 `degraded`）；
- **取消**：`POST /runs/{id}/cancel`。排队/待审批的直接落终态并作废审批；运行中置标记后，检索的并发监听每秒查一次、取证每题查一次，可在秒级停下；
- **续跑**：worker 被杀后租约过期回收，`execute_run` 按 `run_steps` 跳过已完成节点，从断点接着跑；
- **终态**：报告已生成但收尾（沙箱/审批）出错时记 `completed_with_errors`，页面提示"报告已生成，收尾环节出错"，不标成 `failed`；
- **沙箱**：先过 AST 白名单，再进容器（`--network none`、只读根、非 root、256m/0.5cpu/64pids）。

## 快速开始

```bash
# 一次性准备
uv sync
docker compose up -d mysql            # MySQL 8.4，映射到 3320
uv run alembic upgrade head
cd web && npm install && cd ..

# 一键起停（Windows：PowerShell 7 或 Windows PowerShell 均可）
pwsh scripts/dev.ps1 start            # API 8200 + worker + 前端 5173
pwsh scripts/dev.ps1 status           # 端口 / PID / 存活
pwsh scripts/dev.ps1 stop             # 停掉三个进程（按 PID + 端口兜底）
pwsh scripts/dev.ps1 logs api         # 实时跟某个服务的输出（Ctrl+C 退出，随时可再跟）
pwsh scripts/dev.ps1 logs api -Tail 0 # 只看从现在开始的新日志
pwsh scripts/dev.ps1 logs             # 打印三份日志的末尾
pwsh scripts/dev.ps1 start -WithDb    # 顺带 docker compose 起 MySQL

# 也可以手工起（三个进程，各自一个终端）
uv run uvicorn app.main:app --host 127.0.0.1 --port 8200
uv run python -m app.worker.main
cd web && npm run dev

# 评测（可选）
uv run python evals/run_eval.py        # 20 题跑批，结果写 evals/results/
```

三个服务的输出**不混在一起**：每个进程的 stdout / stderr 各写一个文件，在 `.dev/logs/` 下
（`api.out.log`、`api.err.log`、`worker.*`、`web.*`）；PID 记录在 `.dev/pids.json`，都已 gitignore。
`logs api` 会把该服务的 out 与 err 一起跟随，并在每行前自动加文件名，异常栈一眼能看出是哪个流。

`Ctrl+C` 只是结束「跟随」这个命令，服务本身不受影响，日志继续追加；再敲一次同样的命令就能接着看。
每次 `start` 会把上一次的日志挪成 `*.prev.log`（`Start-Process` 的重定向会截断文件，不轮转就丢现场），
需要翻旧记录就看 `.prev.log`。
双击 `scripts/dev.cmd start` 也行——它会自动挑 PowerShell 7 或系统自带的 PowerShell。

配置全在 `.env`（见 `.env.example`）：`database_url`、`search_provider`（`mock` / `searxng` / `bing`）、
`llm_api_key`（不配则拆题走规则版）、`sandbox_mode`（`local` / `docker`）、三个预算上限。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/runs` | 创建运行（课题、预算、是否允许代码执行） |
| GET | `/api/v1/runs` | 列表（状态、步数、预算消耗） |
| GET | `/api/v1/runs/{id}` | 详情：步骤轨迹 + 来源 |
| POST | `/api/v1/runs/{id}/cancel` | 取消（排队/待审批立即生效，运行中在节点边界停） |
| DELETE | `/api/v1/runs/{id}` | 删除运行及其步骤/来源/证据/报告/审批（进行中返回 409） |
| GET | `/api/v1/runs/{id}/events` | SSE：节点事件流 |
| GET | `/api/v1/runs/{id}/evidence` | 证据列表（引用句 + 相关度 + 来源） |
| GET | `/api/v1/runs/{id}/report` | 报告 markdown + 引用 + 可核查率 |
| GET | `/api/v1/approvals` | 待处理审批列表 |
| POST | `/api/v1/approvals/{id}/approve` | 批准（恢复图并执行沙箱） |
| POST | `/api/v1/approvals/{id}/reject` | 拒绝（不执行，记 skipped） |
| POST | `/api/v1/sandbox/execute` | 直接执行一段代码（调试用，仍走白名单与限额） |
| GET | `/api/v1/evals/latest`, `/overview` | 评测快照 / 历史汇总 |

## 评测

20 题固定集（事实 7 / 对比 7 / 开放 6），每题有人工及格线（最少引用数）。

| 指标 | 当前值 | 口径 |
|---|---|---|
| 完成率 | 20/20 | 跑到终态（`completed`）的比例 |
| 可核查率 | 1.00 | 引用句能在对应来源原文里定位的比例，只统计完成的运行 |
| 引用数 | 5.0 / 题 | 报告里 `[n]` 引用的平均条数 |
| 达标率 | 100% | 引用数 ≥ 人工及格线的比例 |
| P50 / P95 耗时 | 146ms / 165ms | 端到端 |
| 成本 / token | 约 2–4 分 / 6.8k | 规划、画像、取证判定与写作等多处；按官方价分档（输入 ¥2/M、输出 ¥8/M，高峰），
  空闲时段（含周末）半价 |

**这组数字现在衡量的是流水线是否跑通，不是回答质量。**
mock 检索对每个课题都返回结构相同的来源，所以每题都是 5 条引用、100% 可核查；
换成真实检索与模型后，同一套脚本可直接对比，数字才有区分度。

## 目录

```
app/
  api/v1/endpoints/   runs · events(SSE) · approvals · sandbox · evals · health
  services/           runs（主链路 + 续跑 + 取消）· approvals · evals
  graph/              planner · evidence · report · approval(interrupt 图) · budget · checkpoint
  worker/             lease（SKIP LOCKED 认领 + 过期回收）· main（主循环）
  db/                 models · session · base
sandbox/              runner（AST 白名单 + 受限执行）· Dockerfile
evals/                questions.json · run_eval.py · results/
web/                  Vue 3 工作台：任务 · 轨迹 · 证据板 · 报告 · 沙箱 · 评测
tests/                77 个单测（不含数据库依赖）
docs/                 独立 git 仓库：方案、决策记录、学习笔记、设计稿
```

## 质量

```bash
uv run pytest -q       # 77 passed
uv run ruff check .    # clean
```

## 已知限制

- **心跳续租有了，但没有抢占**：租约每 20 秒续一次，进程死了才会被回收；
  极端并发下两个 worker 仍可能同时写，靠 `(run_id, seq)` 唯一键兜底；
- **只有审批子图是 LangGraph**：主链路是顺序节点，断点靠 `run_steps` 而不是图状态；
- **检索仍有噪声**：搜索引擎会给中文查询返回词典/国学等无关页；已加「英文实体词必须出现」的硬过滤，
  纯中文查询只能靠字符重合度，仍可能漏进少量无关域名；LLM 重排试过并撤销（全有或全无的过滤
  实测空转，见 `docs/记录/决策记录.md` D22→D29），下一步是换检索 API；
- **不做冲突检测**：试过按「同单位数值不同 / 表述相反」判定，实测要么不触发、要么误报，
  已撤销（复盘见 `docs/学习/08-冲突检测.md`）；现在两份资料打架时报告不会提示；
- **可核查率不是正确率**：它只证明引用能在原文找到，不证明结论对；
- **覆盖度还是代理指标**：用「引用数 ≥ 及格线」近似，没有逐子问题对齐。

## 文档去哪了

架构取舍、阶段决策与学习笔记在独立的 `docs/` 仓库（本仓库已 gitignore）：

- `docs/方案/整体规划.md` — 阶段划分与目标
- `docs/记录/决策记录.md` — 每个「为什么不选另一个」
- `docs/学习/` — 按阶段编号的学习笔记（含面试问答与自测）
- `docs/设计/项目路径图.html` — 系统路径与进度