<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  cancelRun,
  decideApproval,
  deleteRun,
  getRun,
  isTerminal,
  listApprovals,
  openRunEvents,
  statusLabel,
  statusTone,
  stepLabel,
  stepTone,
  type ApprovalDto,
} from "../api";
import { formatDuration } from "../format";

// 运行中的节点没有 latency_ms：用后端返回的真实起点 started_at 起算，
// 每秒刷新一次。不能用本地「第一次看到它」的时刻——离开页面再回来就清零，
// 那是假数字。
const tick = ref(Date.now());
let ticker: number | undefined;

function liveElapsed(step: any): number {
  if (step.ms) return step.ms;
  if (!step.started_at) return 0;
  const started = new Date(step.started_at).getTime();
  if (Number.isNaN(started)) return 0;
  return Math.max(0, tick.value - started);
}

onMounted(() => {
  ticker = window.setInterval(() => (tick.value = Date.now()), 1000);
});
onUnmounted(() => {
  if (ticker) window.clearInterval(ticker);
});
import { runs as mockRuns, steps as mockSteps } from "../data";

const route = useRoute();
const router = useRouter();

const originalTopic = ref("");
const profileName = ref("");
const run = ref<any>(mockRuns.find((r) => r.id === route.params.id) || mockRuns[0]);
const stepList = ref<any[]>(mockSteps as any[]);
const selected = ref<any>(stepList.value[stepList.value.length - 1]);
const cancelState = ref<"idle" | "requesting" | "requested" | "error">("idle");
const cancelError = ref("");
const offline = ref(false);
const live = ref(false);
const pending = ref<ApprovalDto | null>(null);
const deciding = ref(false);
const decideError = ref("");
let unsubscribe: (() => void) | null = null;
let refreshTimer: number | undefined;

function summarize(output: any): string {
  if (!output) return "";
  if (output.limit) {
    return `预算用尽：${output.limit} ${output.used}/${output.max}${output.degraded ? " · 报告已产出" : ""}`;
  }
  if (output.reason) return String(output.reason);
  if (output.conflicts !== undefined) {
    return `${output.evidence} 条证据 · 冲突 ${output.conflicts}`;
  }
  if (output.verified_ratio !== undefined) {
    return `可核查 ${Math.round(output.verified_ratio * 100)}% · 失败 ${output.failures}`;
  }
  if (output.questions && output.hits) {
    return `${output.questions} 个子问题 · ${output.hits} 条命中 · 去重 ${output.unique}`;
  }
  if (output.questions) return `拆出 ${output.questions.length} 个子问题`;
  return Object.keys(output).slice(0, 3).join(" / ");
}

function applyDto(dto: any) {
  run.value = {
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
    error: dto.error,
    cancelRequested: dto.cancel_requested,
    updatedAt: (dto.updated_at || dto.created_at)
      ? new Date(dto.updated_at || dto.created_at).toLocaleString("zh-CN", { hour12: false })
      : "—",
    sandbox: dto.allow_code ?? false,
  };
  // 标题可能被 agent 收窄过；原话存在规划步骤输出里，取出来给页头显示
  const planner = (dto.steps_detail || []).find((s: any) => s.node === "planner");
  originalTopic.value = String(planner?.output?.original_topic || "");
  profileName.value = String(planner?.output?.profile || "");
  // 每个节点的「输入」不是后端字段，而是上一步的产出：拆题吃画像、检索吃子问题、
// 写作吃证据。这里按上下游关系现算，避免界面上挂一句「暂未回传输入」。
  const rawSteps = (dto.steps_detail || []) as any[];
  const outOf = (node: string) =>
    rawSteps.find((item) => item.node === node)?.output || {};
  const profileOut = outOf("profile");
  const plannerOut = outOf("planner");
  const searchOut = outOf("search");
  const evidenceOut = outOf("evidence_judge");
  const writerOut = outOf("writer");
  const inputs: Record<string, string> = {
    profile: `课题：${plannerOut.original_topic || dto.topic}`,
    planner: profileOut.archetype
      ? `画像：${profileOut.archetype}（${(profileOut.dimensions || []).length} 维）`
      : `课题：${dto.topic}`,
    search: `子问题 ${(plannerOut.questions || []).length} 个 → 检索词 ${
      (plannerOut.queries || []).length
    } 条`,
    evidence_judge: `已抓正文 ${searchOut.fetched ?? "—"} 个来源`,
    writer: `证据 ${evidenceOut.evidence ?? "—"} 条，未覆盖问题 ${
      (dto.steps_detail || []).filter((s: any) => s.node === "cancel").length ? "—" : "见报告"
    }`,
    verifier: `引用 ${writerOut.citations ?? "—"} 条待核对`,
  };
  stepList.value = (dto.steps_detail || []).map((s: any) => ({
    seq: s.seq,
    node: s.node,
    status: s.status,
    ms: s.latency_ms || 0,
    // 必须把真实起点带进本地结构：只改渲染层、不映射这个字段，
    // liveElapsed 永远拿不到起点，界面就一直是 0s
    started_at: s.started_at || null,
    tokens: s.tokens || 0,
    costCents: s.cost_cents || 0,
    summary: summarize(s.output),
    input: inputs[s.node] || "",
    output: s.output ? JSON.stringify(s.output, null, 2) : "",
  }));
  const keep = stepList.value.find((s) => s.seq === selected.value?.seq);
  selected.value = keep || stepList.value[stepList.value.length - 1] || selected.value;
}

/** 重新拉一次详情；运行进入终态时顺手关掉 SSE。 */
async function loadDetail() {
  const dto = await getRun(String(route.params.id));
  applyDto(dto);
  if (dto.status === "waiting_approval") {
    await loadPendingApproval();
  } else {
    pending.value = null;
  }
  if (isTerminal(dto.status) && live.value) {
    live.value = false;
    unsubscribe?.();
    unsubscribe = null;
  }
  return dto;
}

/** SSE 只是「有变化」的信号，真正的数据还是会话外再拉一次，避免前端拼状态。 */
function scheduleRefresh() {
  window.clearTimeout(refreshTimer);
  refreshTimer = window.setTimeout(() => {
    loadDetail().catch(() => {});
  }, 250);
}

async function loadPendingApproval() {
  try {
    const list = await listApprovals();
    pending.value = list.find((a) => a.run_id === String(route.params.id)) || null;
  } catch {
    pending.value = null;
  }
}

onMounted(async () => {
  try {
    const dto = await loadDetail();
    if (!isTerminal(dto.status)) {
      live.value = true;
      unsubscribe = openRunEvents(
        String(route.params.id),
        () => scheduleRefresh(),
        () => scheduleRefresh(),
      );
    }
  } catch {
    offline.value = true;
  }
});

onUnmounted(() => {
  unsubscribe?.();
  window.clearTimeout(refreshTimer);
});

async function removeRun() {
  if (!window.confirm(`删除「${run.value.topic}」？步骤、来源、证据与报告都会一起删掉，不可恢复。`)) return;
  try {
    await deleteRun(String(route.params.id));
    router.push("/");
  } catch (e: any) {
    cancelError.value = e?.message || "删除失败";
  }
}

async function decide(approved: boolean) {
  if (!pending.value || deciding.value) return;
  deciding.value = true;
  decideError.value = "";
  try {
    await decideApproval(pending.value.id, approved);
    pending.value = null;
    await loadDetail();
  } catch (e: any) {
    decideError.value = e?.message || "处理失败";
    await loadDetail();
  } finally {
    deciding.value = false;
  }
}

async function requestCancel() {
  cancelState.value = "requesting";
  cancelError.value = "";
  try {
    const dto = await cancelRun(String(route.params.id));
    cancelState.value = "requested";
    run.value = { ...run.value, status: dto.status, cancelRequested: true };
  } catch (e: any) {
    cancelState.value = "error";
    cancelError.value = e?.message || "取消失败";
  }
}

const reversedSteps = computed(() => [...stepList.value].reverse());
const totalCost = computed(() => stepList.value.reduce((n, s) => n + s.costCents, 0));
const pct = (used: number, max: number) => (max > 0 ? Math.min(100, Math.round((used / max) * 100)) : 0);
const runPct = computed(() => pct(run.value.costCents, run.value.maxCostCents));
// 取消后状态不会立刻变终态（等 worker 收尾），所以还要看 cancel_requested：
// 只看本地 cancelState 的话，离开页面再回来又变回可点，等于能重复取消。
const canCancel = computed(
  () =>
    !isTerminal(run.value.status) &&
    !run.value.cancelRequested &&
    cancelState.value !== "requested",
);

// 步骤状态文案与配色统一从 api.ts 取，避免轨迹页与沙箱页各写一套后走样。
</script>

<template>
  <div class="page-head">
    <div style="min-width: 0">
      <h1 style="font-size: 18px">{{ run.topic }}</h1>
      <!-- 原始课题与画像放在同一行，用竖线隔开：两者都是「这题本来是什么/被当成什么」 -->
      <div
        v-if="(originalTopic && originalTopic !== run.topic) || profileName"
        class="hint topic-sub"
      >
        <template v-if="originalTopic && originalTopic !== run.topic">
          原始课题：{{ originalTopic }}
        </template>
        <template v-if="originalTopic && originalTopic !== run.topic && profileName">
          <span class="sep">|</span>
        </template>
        <template v-if="profileName">画像：{{ profileName }}</template>
      </div>
      <!-- 第一行：id + 更新时间 + 状态（状态靠右，与文字同一基线） -->
      <div class="sub meta-row">
        <span class="mono">{{ run.id }}</span>
        <span>更新 {{ run.updatedAt }}</span>
        <!-- 不要用 spacer 把状态推到最右：那样「更新 → 状态」的间距远大于「id → 更新」。 -->
        <span class="pill" :class="statusTone(run.status)"><i class="dot" />{{ statusLabel(run.status) }}</span>
        <span v-if="live" class="pill run live"><i class="dot" />实时</span>
      </div>
    </div>
    <div class="actions">
      <button class="btn ghost" @click="router.push('/')">返回列表</button>
      <button class="btn ghost" @click="removeRun">删除</button>
      <button
        v-if="!isTerminal(run.status)"
        class="btn danger"
        :disabled="!canCancel"
        @click="requestCancel"
      >
        {{ cancelState === "requesting" ? "请求中…" : cancelState === "requested" ? "已请求取消" : "取消运行" }}
      </button>
    </div>
  </div>

  <div v-if="offline" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">接口未连接，当前显示演示数据</b>
  </div>

  <div v-if="run.error" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">
      {{ run.status === "budget_exhausted" ? "预算用尽，流水线停在安全检查点" : "运行失败" }}
    </b>
    <div class="hint mono" style="margin-top: 4px">{{ run.error }}</div>
    <div v-if="run.status === 'budget_exhausted'" class="hint" style="margin-top: 4px">
      已产出的报告与证据保留，只是没有继续消耗预算。
    </div>
  </div>

  <div v-if="cancelError" class="card pad" style="border-color: #f2c3bf; background: #fdecea; margin-bottom: 12px">
    <b style="color: #b42318">取消失败</b>
    <div class="hint" style="margin-top: 4px">{{ cancelError }}</div>
  </div>

  <!-- 报告已生成但收尾出错：说清「东西拿到了、错在哪」，
       而不是只给一个红色「失败」让人以为整次运行白跑 -->
  <div
    v-if="run.status === 'completed_with_errors'"
    class="card pad"
    style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px"
  >
    <b style="color: #a15c07">报告已生成，收尾环节出错</b>
    <div class="hint" style="margin-top: 4px">
      检索、取证与写作都已完成，报告可以正常查看；失败发生在之后的沙箱/审批/校验步骤。
      <template v-if="run.error">错误：{{ run.error }}</template>
    </div>
  </div>

  <div v-if="pending" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <div style="display: flex; justify-content: space-between; align-items: baseline; gap: 12px">
      <b style="color: #a15c07">等待确认：这段代码要在沙箱里执行</b>
      <span class="hint">执行前必须有人点一次</span>
    </div>
    <pre class="code" style="margin-top: 10px">{{ pending.code }}</pre>
    <div style="display: flex; gap: 8px; margin-top: 10px; align-items: center">
      <button class="btn primary" :disabled="deciding" @click="decide(true)">批准执行</button>
      <button class="btn danger" :disabled="deciding" @click="decide(false)">拒绝</button>
      <RouterLink class="btn ghost" :to="`/runs/${run.id}/sandbox`">查看沙箱记录</RouterLink>
    </div>
    <div v-if="decideError" class="hint" style="color: #b42318; margin-top: 6px">{{ decideError }}</div>
  </div>

  <div class="tabs">
    <RouterLink :to="`/runs/${run.id}`">轨迹</RouterLink>
    <RouterLink :to="`/runs/${run.id}/evidence`">证据板</RouterLink>
    <RouterLink :to="`/runs/${run.id}/report`">报告</RouterLink>
    <RouterLink :to="`/runs/${run.id}/sandbox`">沙箱</RouterLink>
  </div>

  <div class="card pad" style="margin-bottom: 12px">
    <div style="display: flex; gap: 24px; flex-wrap: wrap">
      <div style="flex: 1; min-width: 180px">
        <div class="hint">步数</div>
        <div class="mono" style="font-size: 18px">{{ run.steps }} / {{ run.maxSteps }}</div>
      </div>
      <div style="flex: 1; min-width: 180px">
        <div class="hint">token（输入 / 输出）</div>
        <div class="mono" style="font-size: 18px">
          {{ ((run.tokens || 0) / 1000).toFixed(1) }}k
          <span class="hint" style="font-size: 12px">
            （{{ run.promptTokens || 0 }} / {{ run.completionTokens || 0 }}）
          </span>
        </div>
      </div>
      <div style="flex: 2; min-width: 220px">
        <div class="hint">费用 ¥{{ (run.costCents / 100).toFixed(2) }} / ¥{{ (run.maxCostCents / 100).toFixed(2) }}</div>
        <div class="bar" :class="{ warn: runPct > 80 }"><i :style="{ width: runPct + '%' }" /></div>
      </div>
    </div>
  </div>

  <div class="grid two">
    <div class="card">
      <div style="padding: 12px 14px; border-bottom: 1px solid var(--line); display: flex; justify-content: space-between">
        <b style="font-size: 13px">节点轨迹</b>
        <span class="hint">最新在上 · 点一行看输入输出</span>
      </div>
      <table class="trajectory">
        <colgroup>
          <col class="col-seq" />
          <col class="col-node" />
          <col class="col-status" />
          <col class="col-time" />
          <col />
        </colgroup>
        <thead>
          <tr>
            <th class="num">#</th>
            <th>节点</th>
            <th class="center">状态</th>
            <th class="num">耗时</th>
            <th>摘要</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="s in reversedSteps"
            :key="s.seq"
            class="row"
            :class="{ 'row-live': s.status === 'running' }"
            :style="s.status === 'running' ? '' : selected.seq === s.seq ? 'background:#f8faff' : ''"
            @click="selected = s"
          >
            <td class="num mono">{{ s.seq }}</td>
            <td class="mono node-cell">{{ s.node }}</td>
            <td class="center"><span class="pill" :class="stepTone(s.status)"><i class="dot" />{{ stepLabel(s.status) }}</span></td>
            <td class="num mono">
              <span v-if="s.status === 'running'">{{ Math.floor(liveElapsed(s) / 1000) }}s</span>
              <span v-else>{{ s.ms ? formatDuration(s.ms) : "—" }}</span>
            </td>
            <td class="small">
              <span v-if="s.status === 'running'" class="dash-live" title="运行中">
                <i /><i /><i />
              </span>
              <span v-else>{{ s.summary }}</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <aside class="card pad detail-pane">
      <div class="hint" style="letter-spacing: 0.08em">步骤详情 / 日志</div>
      <div style="font-weight: 600; margin: 6px 0 2px">{{ selected.node }}</div>
      <div class="hint mono">
        seq {{ selected.seq }} · {{ formatDuration(selected.ms) }} ·
        {{ selected.tokens || 0 }} tokens · 花费 ¥{{ (selected.costCents / 100).toFixed(2) }}
      </div>

      <!-- 输入是上一步的产出（画像 → 子问题 → 正文 → 证据），没有对应关系就不显示，
           而不是挂一句「后端暂未回传输入」占位 -->
      <template v-if="selected.input">
        <div style="margin-top: 14px" class="hint">输入</div>
        <pre class="code">{{ selected.input }}</pre>
      </template>

      <div style="margin-top: 12px" class="hint">输出</div>
      <pre class="code">{{ selected.output || "运行中，暂无输出" }}</pre>

      <div style="margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line)" class="kv">
        <span class="k">本次累计</span><span class="mono">¥{{ (totalCost / 100).toFixed(2) }}</span>
        <span class="k">错误</span><span>{{ selected.status === "failed" ? "见输出" : "无" }}</span>
      </div>
    </aside>
  </div>
</template>

<style scoped>
/* 节点轨迹：按内容分配列宽，别让「#、状态」这种窄列占掉半行；
   数字列右对齐并等宽，状态列居中，摘要列吃掉剩余空间并省略超长。 */
.trajectory { table-layout: fixed; width: 100%; }
.trajectory .col-seq { width: 40px; }
.trajectory .col-node { width: 128px; }
.trajectory .col-status { width: 92px; }
.trajectory .col-time { width: 84px; }
.trajectory th.center, .trajectory td.center { text-align: center; }
.trajectory .node-cell { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.trajectory td { vertical-align: middle; }
/* 摘要列：单行省略，行高一致；点开右侧详情看全文 */
.trajectory td:last-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* 运行中的行：摘要列用三颗依次亮起、再依次熄灭的圆点占位，
   表示「这一格还在等结果」。比单个破折号更像进行中，也不抢眼。 */
.dash-live {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 14px;
}
.dash-live i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #9aa3b2;
  opacity: .18;
  transform: scale(.85);
  animation: dash-seq 1.8s ease-in-out infinite;
}
/* 依次出现（0.3s 一个），第三颗亮完再从第一颗开始消失，循环即「依次出现再依次消失」 */
.dash-live i:nth-child(2) { animation-delay: .3s; }
.dash-live i:nth-child(3) { animation-delay: .6s; }

@keyframes dash-seq {
  0%   { opacity: .18; transform: scale(.85); }
  18%  { opacity: 1;   transform: scale(1); }
  36%  { opacity: .18; transform: scale(.85); }
  100% { opacity: .18; transform: scale(.85); }
}
</style>

<style scoped>
/* 页头元信息分两行：第一行 id 与更新时间，第二行状态/实时/画像。
   胶囊混在文字的基线里会高低不齐，改 flex 行内居中对齐。 */
.meta-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  line-height: 1.6;
}
.meta-row + .meta-row { margin-top: 4px; }
.topic-sub { margin-top: 2px; line-height: 1.6; word-break: break-word; }
.topic-sub .sep { margin: 0 8px; color: var(--muted); }
</style>
