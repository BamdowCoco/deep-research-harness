/** 后端接口封装：列表、创建、详情。
 *
 * 后端未启动时由调用方回退到 mock 数据，保证 demo 仍可演示。
 */
const API = (import.meta.env.VITE_API_BASE as string) || "http://127.0.0.1:8200/api/v1";

export interface RunDto {
  id: string;
  topic: string;
  status: string;
  steps: number;
  max_steps: number;
  tokens: number;
  prompt_tokens: number;
  completion_tokens: number;
  max_tokens: number;
  cost_cents: number;
  max_cost_cents: number;
  cancel_requested: boolean;
  allow_code: boolean;
  error: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface StepDto {
  seq: number;
  node: string;
  status: string;
  latency_ms: number | null;
  started_at?: string | null;
  output: Record<string, unknown> | null;
  error: string | null;
}

export interface SourceDto {
  url: string;
  title: string;
  domain: string;
}

export interface RunDetailDto extends RunDto {
  steps_detail: StepDto[];
  sources: SourceDto[];
}

const LABEL: Record<string, string> = {
  queued: "排队中", planning: "规划中", running: "运行中",
  waiting_approval: "待确认", sources_ready: "来源就绪", evidence_ready: "证据就绪",
  completed: "已完成", completed_with_errors: "已完成（有错误）", failed: "失败", cancelled: "已取消",
  budget_exhausted: "预算用尽",
};

export function statusLabel(status: string): string {
  return LABEL[status] || status;
}

export function statusTone(status: string): string {
  if (status === "completed") return "ok";
  if (status === "completed_with_errors") return "warn";
  if (status === "failed") return "bad";
  if (status === "waiting_approval" || status === "budget_exhausted") return "warn";
  if (status === "sources_ready") return "teal";
  if (status === "running" || status === "planning") return "run live";
  return "";
}

/** 步骤状态 → 文案。未知状态原样显示——硬套成「失败」会把「已批准」标红。 */
const STEP_LABEL: Record<string, string> = {
  ok: "完成",
  running: "运行中",
  waiting: "待确认",
  approved: "已批准",
  rejected: "已拒绝",
  skipped: "已跳过",
  cancelled: "已取消",
  failed: "失败",
  budget_exhausted: "预算用尽",
};

export function stepLabel(status: string): string {
  return STEP_LABEL[status] || status;
}

/** 步骤状态 → 配色：绿=正常结束，琥珀=待处理/被跳过，红=失败。 */
export function stepTone(status: string): string {
  if (status === "ok" || status === "approved") return "ok";
  if (status === "running") return "run live";
  if (status === "waiting" || status === "skipped" || status === "budget_exhausted" || status === "rejected")
    return "warn";
  if (status === "failed") return "bad";
  return "";
}

/** 运行是否已经结束：结束后不再订阅 SSE，也不允许再取消。 */
export const TERMINAL_STATUSES = [
  "completed",
  "completed_with_errors",
  "failed",
  "cancelled",
  "budget_exhausted",
];

export function isTerminal(status: string): boolean {
  return TERMINAL_STATUSES.includes(status);
}

export interface RunPage {
  items: RunDto[];
  total: number;
  limit: number;
  offset: number;
}

/** 分页取运行列表：新创建的在前面。 */
export async function listRuns(limit = 20, offset = 0, scope = "all"): Promise<RunPage> {
  const res = await fetch(`${API}/runs?limit=${limit}&offset=${offset}&scope=${scope}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

/**
 * 让模型给课题生成一个标题建议（不改任何数据，采纳与否由用户决定）。
 *
 * @param topic 用户写的课题
 * @returns 建议标题
 */
export async function suggestTitle(topic: string): Promise<string> {
  const res = await fetch(`${API}/runs/titles/suggest`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ topic }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = (await res.json()) as { title: string };
  return data.title;
}

export async function createRun(
  topic: string,
  maxSteps?: number,
  allowCode = false,
  maxCostCents?: number,
  autoTitle = true,
): Promise<RunDto> {
  const res = await fetch(`${API}/runs`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      topic,
      max_steps: maxSteps,
      allow_code: allowCode,
      auto_title: autoTitle,
      max_cost_cents: maxCostCents,
    }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const err = new Error(body.message || `HTTP ${res.status}`) as Error & { code?: string };
    err.code = body.code;
    throw err;
  }
  return res.json();
}

/** 删除运行（及其步骤、来源、证据、报告、审批）。进行中的运行会返回 409。 */
export async function deleteRun(id: string): Promise<void> {
  const res = await fetch(`${API}/runs/${id}`, { method: "DELETE" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.message || `HTTP ${res.status}`);
  }
}

/** 请求取消：排队/待审批立即生效，运行中在下一个节点边界生效。 */
export async function cancelRun(id: string): Promise<RunDto> {
  const res = await fetch(`${API}/runs/${id}/cancel`, { method: "POST" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.message || `HTTP ${res.status}`);
  }
  return res.json();
}

export interface ApprovalDto {
  id: number;
  run_id: string;
  topic: string;
  code: string;
  created_at: string | null;
}

export async function listApprovals(): Promise<ApprovalDto[]> {
  const res = await fetch(`${API}/approvals`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

/** 批准或拒绝一次代码执行；重复处理会返回 409。 */
export async function decideApproval(
  id: number,
  approved: boolean,
  approverId = "reviewer",
): Promise<{ status: string; run_id: string }> {
  const res = await fetch(`${API}/approvals/${id}/${approved ? "approve" : "reject"}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ approver_id: approverId }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.message || `HTTP ${res.status}`);
  }
  return res.json();
}

export async function getRun(id: string): Promise<RunDetailDto> {
  const res = await fetch(`${API}/runs/${id}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  return {
    ...data,
    steps_detail: (data.steps_detail || []).map((s: Record<string, unknown>) => ({
      seq: s.seq,
      node: s.node,
      status: s.status,
      latency_ms: s.latency_ms,
      // 运行中步骤的真实起点：不映射它，详情页的耗时永远是 0s
      started_at: s.started_at ?? null,
      output: s.output,
      error: s.error,
    })),
  };
}

/** 把 DTO 映射成列表页使用的结构。 */
export function toRunRow(dto: RunDto) {
  return {
    id: dto.id,
    topic: dto.topic,
    status: dto.status,
    steps: dto.steps,
    maxSteps: dto.max_steps,
    tokens: dto.tokens,
    promptTokens: dto.prompt_tokens,
    completionTokens: dto.completion_tokens,
    maxTokens: dto.max_tokens,
    costCents: dto.cost_cents,
    maxCostCents: dto.max_cost_cents,
    updatedAt: (dto.updated_at || dto.created_at)
      ? new Date((dto.updated_at || dto.created_at) as string).toLocaleString("zh-CN", { hour12: false })
      : "—",
    sandbox: dto.allow_code,
    error: dto.error,
  };
}
export interface EvidenceDto {
  id: number;
  quote: string;
  verdict: string;
  relevance: number;
  source: { url: string; title: string; domain: string };
}

export async function getEvidence(id: string): Promise<EvidenceDto[]> {
  const res = await fetch(`${API}/runs/${id}/evidence`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export interface ReportDto {
  markdown: string;
  citations: Array<{ n: number; quote: string; url: string; title: string; verified?: boolean }>;
  verified_ratio: number;
}

export async function getReport(id: string): Promise<ReportDto> {
  const res = await fetch(`${API}/runs/${id}/report`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

/** 订阅节点事件：返回取消函数，组件卸载时调用。 */
export function openRunEvents(
  id: string,
  onStep: (payload: { seq: number; node: string; status: string }) => void,
  onDone: (payload: { status: string }) => void,
): () => void {
  const source = new EventSource(`${API}/runs/${id}/events`);
  source.addEventListener("step", (event: MessageEvent) => onStep(JSON.parse(event.data)));
  source.addEventListener("done", (event: MessageEvent) => {
    onDone(JSON.parse(event.data));
    source.close();
  });
  return () => source.close();
}

export interface EvalRow {
  id: string;
  cat: string;
  topic: string;
  run_id: string;
  status: string;
  elapsed_ms: number;
  steps: number;
  sources: number;
  evidence: number;
  citations: number;
  verified_ratio: number;
  cost_cents: number;
  tokens: number;
  meets_expectation: boolean;
}

export interface EvalSummary {
  total: number;
  completed: number;
  completion_rate: number;
  verified_ratio_mean: number;
  citations_mean: number;
  expectation_rate: number;
  cost_cents_mean: number;
  tokens_mean: number;
  latency_p50_ms: number;
  latency_p95_ms: number;
  by_category: Record<string, { total: number; completed: number; citations: number }>;
}

export interface SandboxStats {
  calls: number;
  blocked: number;
  skipped: number;
  block_rate: number;
  success_rate: number;
}

export interface EvalSuite {
  available: boolean;
  file?: string;
  generated_at?: string;
  hint?: string;
  rows: EvalRow[];
  summary: EvalSummary;
  sandbox: SandboxStats;
}

export interface LlmPreset {
  id: string;
  name: string;
  base_url: string;
  model: string;
  note: string;
}

export interface AppSettings {
  provider: string;
  base_url: string;
  model: string;
  api_key_masked: string;
  has_api_key: boolean;
  verified_at: string | null;
  verify_error: string | null;
  search_provider: string;
  debug_mode: boolean;
  llm_ready: boolean;
  can_run: boolean;
  presets: LlmPreset[];
  updated_at: string | null;
}

export interface TestResult {
  ok: boolean;
  latency_ms: number;
  models: string[];
  error: string | null;
}

export async function getSettings(): Promise<AppSettings> {
  const res = await fetch(`${API}/settings`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function saveSettings(patch: Record<string, unknown>): Promise<AppSettings> {
  const res = await fetch(`${API}/settings`, {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.message || `HTTP ${res.status}`);
  }
  return res.json();
}

export async function testSettings(patch: Record<string, unknown>): Promise<TestResult> {
  const res = await fetch(`${API}/settings/test`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.message || `HTTP ${res.status}`);
  }
  return res.json();
}

/** 创建失败时是否因为没配模型（后端 409 LLM_NOT_CONFIGURED）。 */
export const NEEDS_SETUP = "LLM_NOT_CONFIGURED";

/** 最近一次评测集结果；没跑过时 available = false。 */
export async function getEvalLatest(): Promise<EvalSuite> {
  const res = await fetch(`${API}/evals/latest`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

/** 库内历史运行的汇总（不依赖评测集）。 */
export async function getEvalOverview(): Promise<Omit<EvalSuite, "available">> {
  const res = await fetch(`${API}/evals/overview`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

