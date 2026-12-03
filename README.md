# deep-research-harness

**受控的深度研究流水线**：给一个课题，自动拆子问题、并发检索取证、判定证据、写出带编号引用的报告——每一步可回放、有预算、可断点续跑，代码执行跑在隔离沙箱里。

> 不追求比通用 Agent 更聪明。通用 Agent（Claude Code、ChatGPT Deep Research）作为产品更强；
> 本项目解决的是它们给不了的三件事：**结论可溯源、成本可控、数据不出内网**。

## 和通用 Agent 的差别

| 通用 Agent | 本项目 |
|---|---|
| 结论对不对靠人看 | 每条结论绑定原文引用，机械校验可核查率 |
| 跑多久、花多少没上限 | 步数 / token / 金额预算，超限降级或终止 |
| 过程黑盒 | 节点级 run_steps，输入输出、耗时、成本可回放 |
| 数据要出内网 | SearXNG + 可换本地模型，离线可跑 |
| 代码执行不透明 | 独立沙箱容器：无网络、只读根、限额、超时、白名单 |

## 一句话技术栈

FastAPI + LangGraph + MySQL + Redis（可选）+ SearXNG + Vue 3 + 独立沙箱容器。

## 状态

**规划阶段**：仓库与设计文档已就绪，代码从 W1 开始。完整规划见 [docs/PLAN.md](docs/PLAN.md)。

```bash
# 规划中的启动方式（W1 后才可用）
cp .env.example .env
uv sync
docker compose up -d mysql searxng
uv run alembic upgrade head
uv run uvicorn app.main:app --port 8200
cd web && pnpm install && pnpm dev
```

## 目录

```
app/        FastAPI、LangGraph 图、工具、worker、沙箱客户端
web/        Vue 3 工作台（任务、轨迹、证据、报告、评测）
sandbox/    代码执行沙箱镜像与运行器
evals/      20 个评测课题与报告
docs/       规划与决策记录
```