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
  cost_cents: number;
  error: string | null;
  created_at: string | null;
}

export interface StepDto {
  seq: number;
  node: string;
  status: string;
  latency_ms: number | null;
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
  waiting_approval: "待确认", sources_ready: "来源就绪",
  completed: "已完成", failed: "失败", cancelled: "已取消",
};

export function statusLabel(status: string): string {
  return LABEL[status] || status;
}

export function statusTone(status: string): string {
  if (status === "completed") return "ok";
  if (status === "failed") return "bad";
  if (status === "waiting_approval") return "warn";
  if (status === "sources_ready") return "teal";
  if (status === "running" || status === "planning") return "run live";
  return "";
}

export async function listRuns(): Promise<RunDto[]> {
  const res = await fetch(`${API}/runs`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function createRun(topic: string, maxSteps?: number, allowCode = false): Promise<RunDto> {
  const res = await fetch(`${API}/runs`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ topic, max_steps: maxSteps, allow_code: allowCode }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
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
    tokens: 0,
    maxTokens: 200000,
    costCents: dto.cost_cents,
    maxCostCents: 500,
    updatedAt: dto.created_at ? new Date(dto.created_at).toLocaleString("zh-CN", { hour12: false }) : "—",
    sandbox: false,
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
