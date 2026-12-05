<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import {
  decideApproval,
  getRun,
  listApprovals,
  statusLabel,
  statusTone,
  stepLabel,
  stepTone,
  type ApprovalDto,
} from "../api";

const route = useRoute();
const runId = computed(() => String(route.params.id));

const run = ref<any>(null);
const steps = ref<any[]>([]);
const approvals = ref<ApprovalDto[]>([]);
const busy = ref(false);
const message = ref("");
const error = ref("");
const offline = ref(false);

/** 本运行待确认的那一条（后端一次只挂一条审批）。 */
const pending = computed(() => approvals.value.find((a) => a.run_id === runId.value) || null);

/** 审批与沙箱两类步骤：这就是「代码在沙箱里发生了什么」的完整记录。 */
const records = computed(() =>
  steps.value
    .filter((s) => s.node === "approval" || s.node === "sandbox")
    .sort((a, b) => b.seq - a.seq),
);

const lastSandbox = computed(() => [...records.value].reverse().find((s) => s.node === "sandbox") || null);

const code = computed(
  () =>
    pending.value?.code ||
    (records.value.find((s) => s.node === "approval")?.output?.code as string) ||
    "",
);

const stdoutText = computed(() => {
  const out = lastSandbox.value?.output;
  if (!out) return "";
  if (out.stdout) return String(out.stdout);
  if (out.evidence_count !== undefined) {
    return `evidence_count ${out.evidence_count}\nmean_relevance ${out.mean_relevance}`;
  }
  if (out.skipped) return `该步骤被跳过：${out.reason || "未说明"}`;
  return JSON.stringify(out, null, 2);
});

// 状态文案与配色统一来自 api.ts
const tone = stepTone;
const label = stepLabel;

function describe(s: any): string {
  const out = s.output || {};
  if (out.skipped) return `跳过：${out.reason || "未说明"}`;
  if (out.stdout) {
    const line = String(out.stdout).trim().split("\n").filter(Boolean).pop();
    return line ? `${line}${out.ms ? ` · ${out.ms}ms` : ""}` : "已执行";
  }
  if (out.evidence_count !== undefined) {
    return `evidence ${out.evidence_count} · 均值 ${out.mean_relevance}`;
  }
  if (s.node === "approval") {
    if (s.status === "waiting") return "等待人工确认";
    if (s.status === "approved") return `已批准${out.approver ? `（${out.approver}）` : ""}`;
    if (s.status === "rejected") return `已拒绝${out.approver ? `（${out.approver}）` : ""}`;
  }
  return "—";
}

async function reload() {
  try {
    const [detail, list] = await Promise.all([getRun(runId.value), listApprovals()]);
    run.value = detail;
    steps.value = detail.steps_detail || [];
    approvals.value = list;
  } catch {
    offline.value = true;
  }
}

async function decide(approved: boolean) {
  if (!pending.value || busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await decideApproval(pending.value.id, approved);
    message.value = approved
      ? "已批准：代码在沙箱里执行完毕，结果已写回步骤。"
      : "已拒绝：代码没有运行，运行照常结束并标注该计算未执行。";
    await reload();
  } catch (e: any) {
    error.value = e?.message || "处理失败";
    await reload();
  } finally {
    busy.value = false;
  }
}

onMounted(reload);
</script>

<template>
  <div class="page-head">
    <div>
      <h1 style="font-size: 18px">沙箱记录</h1>
      <div class="sub">
        代码必须人工确认后才执行；执行被 AST 白名单、资源限额与超时共同约束。
      </div>
    </div>
  </div>

  <div class="tabs">
    <RouterLink :to="`/runs/${runId}`">轨迹</RouterLink>
    <RouterLink :to="`/runs/${runId}/evidence`">证据板</RouterLink>
    <RouterLink :to="`/runs/${runId}/report`">报告</RouterLink>
    <RouterLink :to="`/runs/${runId}/sandbox`">沙箱</RouterLink>
  </div>

  <div v-if="offline" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">接口未连接</b>
    <div class="hint" style="margin-top: 4px">先启动 API 与 worker，再打开本页。</div>
  </div>

  <div v-if="message" class="card pad" style="border-color: #bfe3c8; background: #eefaf1; margin-bottom: 12px">
    <b style="color: #067647">{{ message }}</b>
  </div>
  <div v-if="error" class="card pad" style="border-color: #f2c3bf; background: #fdecea; margin-bottom: 12px">
    <b style="color: #b42318">{{ error }}</b>
  </div>

  <div class="grid stack">
    <aside class="card pad">
      <div style="display: flex; justify-content: space-between; align-items: baseline">
        <div class="hint" style="letter-spacing: 0.08em">执行详情</div>
        <span v-if="run" class="pill" :class="statusTone(run.status)">
          <i class="dot" />{{ statusLabel(run.status) }}
        </span>
      </div>

      <div class="hint" style="margin-top: 12px">代码</div>
      <pre v-if="code" class="code">{{ code }}</pre>
      <div v-else class="hint" style="margin-top: 6px">
        本次运行没有代码执行（新建任务时未勾选「允许代码执行」，或还没走到这一步）。
      </div>

      <div v-if="pending" style="margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line)">
        <div class="hint" style="margin-bottom: 8px">代码需要人工确认后才会执行。</div>
        <div style="display: flex; gap: 8px">
          <button class="btn primary" :disabled="busy" @click="decide(true)">批准执行</button>
          <button class="btn danger" :disabled="busy" @click="decide(false)">拒绝</button>
        </div>
      </div>

      <div v-if="lastSandbox && !pending" style="margin-top: 12px">
        <div class="hint">
          {{ lastSandbox.status === "skipped" ? "跳过原因" : "stdout" }}
        </div>
        <pre class="code">{{ stdoutText }}</pre>
      </div>
    </aside>

    <div>
      <div class="card">
        <table class="records">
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
              <th>说明（最新在上）</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in records" :key="s.seq">
              <td class="num mono">{{ s.seq }}</td>
              <td class="mono node-cell">{{ s.node }}</td>
              <td class="center"><span class="pill" :class="tone(s.status)"><i class="dot" />{{ label(s.status) }}</span></td>
              <td class="num mono">{{ s.latency_ms ? s.latency_ms + "ms" : "—" }}</td>
              <td class="small mono desc-cell">{{ describe(s) }}</td>
            </tr>
            <tr v-if="!records.length">
              <td colspan="5" class="small" style="padding: 18px 14px; color: var(--muted)">
                还没有审批或执行记录。
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="card pad" style="margin-top: 12px">
        <div class="hint" style="letter-spacing: 0.08em">隔离策略</div>
        <div class="grid three" style="margin-top: 10px; gap: 10px">
          <div class="hint">容器无网络<br /><b class="mono">--network none</b></div>
          <div class="hint">只读根 + tmpfs<br /><b class="mono">read-only</b></div>
          <div class="hint">限额与超时<br /><b class="mono">256m / 10s</b></div>
        </div>
      </div>
    </div>
  </div>
</template>
<style scoped>
/* 与运行详情一致：按内容分配列宽，数字右对齐等宽、状态居中，
   说明列吃掉剩余空间并单行省略（完整内容在左侧详情里看）。 */
.records { table-layout: fixed; width: 100%; }
.records .col-seq { width: 40px; }
.records .col-node { width: 128px; }
.records .col-status { width: 92px; }
.records .col-time { width: 84px; }
.records th.center, .records td.center { text-align: center; }
.records .node-cell, .records .desc-cell {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.records td { vertical-align: middle; }
</style>
