<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { runs, statusText, statusTone, steps } from "../data";

const route = useRoute();
const router = useRouter();
const run = computed(() => runs.find((r) => r.id === route.params.id) || runs[0]);
const selected = ref(steps[steps.length - 1]);
const layout = ref<"split" | "stack">("split");
const cancelled = ref(false);

const totalCost = computed(() => steps.reduce((n, s) => n + s.costCents, 0));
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
        <span class="pill" :class="statusTone(run.status)"><i class="dot" />{{ statusText[run.status] }}</span>
      </div>
    </div>
    <div class="actions">
      <div class="seg">
        <button :class="{ on: layout === 'split' }" @click="layout = 'split'">左右</button>
        <button :class="{ on: layout === 'stack' }" @click="layout = 'stack'">上下</button>
      </div>
      <button class="btn ghost" @click="router.push('/')">返回列表</button>
      <button class="btn danger" :disabled="run.status === 'completed' || cancelled" @click="cancelled = true">
        {{ cancelled ? "已请求取消" : "取消运行" }}
      </button>
    </div>
  </div>

  <div class="tabs">
    <RouterLink :to="`/runs/${run.id}`">轨迹</RouterLink>
    <RouterLink :to="`/runs/${run.id}/evidence`">证据板</RouterLink>
    <RouterLink :to="`/runs/${run.id}/report`">报告</RouterLink>
    <RouterLink :to="`/runs/${run.id}/sandbox`">沙箱</RouterLink>
  </div>

  <div class="grid" :class="layout === 'split' ? 'two' : 'stack'">
    <div>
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

      <div class="card">
        <div style="padding: 12px 14px; border-bottom: 1px solid var(--line); display: flex; justify-content: space-between">
          <b style="font-size: 13px">节点轨迹</b>
          <span class="hint">点一行看输入输出 · SSE 实时</span>
        </div>
        <table>
          <thead>
            <tr><th class="num">#</th><th>节点</th><th>状态</th><th class="num">耗时</th><th class="num">token</th><th>摘要</th></tr>
          </thead>
          <tbody>
            <tr
              v-for="s in steps"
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