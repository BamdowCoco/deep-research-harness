<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { getRun, openRunEvents, statusLabel, statusTone } from "../api";
import { runs as mockRuns, steps as mockSteps } from "../data";

const route = useRoute();
const router = useRouter();

const run = ref<any>(mockRuns.find((r) => r.id === route.params.id) || mockRuns[0]);
const stepList = ref<any[]>(mockSteps as any[]);
const selected = ref<any>(stepList.value[stepList.value.length - 1]);
const cancelled = ref(false);
const offline = ref(false);
const live = ref(false);
let unsubscribe: (() => void) | null = null;



function summarize(output: any): string {
  if (!output) return "";
  if (output.questions && output.hits) {
    return `${output.questions} 个子问题 · ${output.hits} 条命中 · 去重 ${output.unique}`;
  }
  if (output.questions) return `拆出 ${output.questions.length} 个子问题`;
  return Object.keys(output).slice(0, 3).join(" / ");
}

onMounted(async () => {
  try {
    const dto: any = await getRun(String(route.params.id));
    run.value = {
      id: dto.id,
      topic: dto.topic,
      status: dto.status,
      steps: dto.steps,
      maxSteps: dto.max_steps,
      tokens: 0,
      maxTokens: 200000,
      costCents: dto.cost_cents,
      maxCostCents: 500,
      updatedAt: dto.created_at
        ? new Date(dto.created_at).toLocaleString("zh-CN", { hour12: false })
        : "—",
      sandbox: false,
    };
    stepList.value = (dto.steps_detail || []).map((s: any) => ({
      seq: s.seq,
      node: s.node,
      status: s.status,
      ms: s.latency_ms || 0,
      tokens: 0,
      costCents: 0,
      summary: summarize(s.output),
      input: "（后端暂未回传输入）",
      output: s.output ? JSON.stringify(s.output, null, 2) : "",
    }));
    selected.value = stepList.value[stepList.value.length - 1] || selected.value;
    if (!["completed", "failed", "cancelled"].includes(run.value.status)) {
      live.value = true;
      unsubscribe = openRunEvents(
        String(route.params.id),
        () => {},
        () => window.location.reload(),
      );
    }
  } catch {
    offline.value = true;
  }
});

onUnmounted(() => unsubscribe?.());

const reversedSteps = computed(() => [...stepList.value].reverse());
const totalCost = computed(() => stepList.value.reduce((n, s) => n + s.costCents, 0));
const pct = (used: number, max: number) => Math.min(100, Math.round((used / max) * 100));
const runPct = computed(() => pct(run.value.costCents, run.value.maxCostCents));

function nodeTone(status: string) {
  if (status === "ok") return "ok";
  if (status === "running") return "run live";
  if (status === "waiting") return "warn";
  return "bad";
}
</script>

<template>
  <div class="page-head">
    <div style="min-width: 0">
      <h1 style="font-size: 18px">{{ run.topic }}</h1>
      <div class="sub">
        <span class="mono">{{ run.id }}</span> · 更新 {{ run.updatedAt }} ·
        <span class="pill" :class="statusTone(run.status)"><i class="dot" />{{ statusLabel(run.status) }}</span>
        <span v-if="live" class="pill run live"><i class="dot" />实时</span>
      </div>
    </div>
    <div class="actions">
      <button class="btn ghost" @click="router.push('/')">返回列表</button>
      <button class="btn danger" :disabled="run.status === 'completed' || cancelled" @click="cancelled = true">
        {{ cancelled ? "已请求取消" : "取消运行" }}
      </button>
    </div>
  </div>

  <div v-if="offline" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">接口未连接，当前显示演示数据</b>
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
        <div class="hint">token</div>
        <div class="mono" style="font-size: 18px">{{ (run.tokens / 1000).toFixed(0) }}k / {{ (run.maxTokens / 1000).toFixed(0) }}k</div>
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
      <table>
        <thead>
          <tr><th class="num">#</th><th>节点</th><th>状态</th><th class="num">耗时</th><th class="num">token</th><th>摘要</th></tr>
        </thead>
        <tbody>
          <tr
            v-for="s in reversedSteps"
            :key="s.seq"
            class="row"
            :style="selected.seq === s.seq ? 'background:#f8faff' : ''"
            @click="selected = s"
          >
            <td class="num mono">{{ s.seq }}</td>
            <td class="mono">{{ s.node }}</td>
            <td><span class="pill" :class="nodeTone(s.status)"><i class="dot" />{{ s.status === "ok" ? "完成" : s.status === "running" ? "运行中" : s.status === "waiting" ? "待确认" : "失败" }}</span></td>
            <td class="num mono">{{ s.ms ? s.ms + "ms" : "—" }}</td>
            <td class="num mono">{{ s.tokens || "—" }}</td>
            <td class="small">{{ s.summary }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <aside class="card pad detail-pane">
      <div class="hint" style="letter-spacing: 0.08em">步骤详情 / 日志</div>
      <div style="font-weight: 600; margin: 6px 0 2px">{{ selected.node }}</div>
      <div class="hint mono">seq {{ selected.seq }} · {{ selected.ms }}ms · {{ selected.costCents }} 分</div>

      <div style="margin-top: 14px" class="hint">输入</div>
      <pre class="code">{{ selected.input || "（无）" }}</pre>

      <div style="margin-top: 12px" class="hint">输出</div>
      <pre class="code">{{ selected.output || "运行中，暂无输出" }}</pre>

      <div style="margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line)" class="kv">
        <span class="k">本次累计</span><span class="mono">¥{{ (totalCost / 100).toFixed(2) }}</span>
        <span class="k">错误</span><span>{{ selected.status === "failed" ? "见输出" : "无" }}</span>
      </div>
    </aside>
  </div>
</template>