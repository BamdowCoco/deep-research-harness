<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { listRuns, statusLabel, statusTone, toRunRow } from "../api";
import { runs as mockRuns } from "../data";

const router = useRouter();
const filter = ref<"all" | "active" | "done">("all");
const list = ref<any[]>(mockRuns as any[]);
const offline = ref(false);

onMounted(async () => {
  try {
    list.value = (await listRuns()).map(toRunRow);
  } catch {
    offline.value = true;
  }
});

const PRIORITY: Record<string, number> = {
  running: 0, planning: 1, queued: 2, waiting_approval: 3,
  completed: 8, failed: 9, cancelled: 9, budget_exhausted: 8,
};

function byStatusThenTime(a: any, b: any) {
  const d = (PRIORITY[a.status] ?? 5) - (PRIORITY[b.status] ?? 5);
  return d !== 0 ? d : a.id < b.id ? 1 : -1;
}

const visible = computed(() => {
  const base = list.value.filter((r) => {
    if (filter.value === "active") return ["running", "planning", "queued", "waiting_approval"].includes(r.status);
    if (filter.value === "done") return ["completed", "failed", "cancelled", "budget_exhausted"].includes(r.status);
    return true;
  });
  return [...base].sort(byStatusThenTime);
});

function open(id: string) {
  router.push(`/runs/${id}`);
}

function pct(used: number, max: number) {
  return Math.min(100, Math.round((used / max) * 100));
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>任务列表</h1>
      <div class="sub">每个课题有预算上限；点开可看节点轨迹、证据与报告。</div>
    </div>
    <div class="actions">
      <button class="btn ghost" @click="filter = 'all'">刷新</button>
      <button class="btn primary" @click="router.push('/runs/new')">新建任务</button>
    </div>
  </div>

  <div v-if="offline" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">接口未连接，当前显示演示数据</b>
    <div class="hint" style="margin-top: 4px">先启动 API 与 worker：uv run uvicorn app.main:app --port 8200</div>
  </div>

  <div class="tabs">
    <a href="#" :class="{ 'router-link-active': filter === 'all' }" @click.prevent="filter = 'all'">全部 {{ list.length }}</a>
    <a href="#" :class="{ 'router-link-active': filter === 'active' }" @click.prevent="filter = 'active'">进行中</a>
    <a href="#" :class="{ 'router-link-active': filter === 'done' }" @click.prevent="filter = 'done'">已结束</a>
  </div>

  <div class="card">
    <table>
      <thead>
        <tr>
          <th>课题</th>
          <th>状态</th>
          <th class="num">步数</th>
          <th class="num">预算消耗</th>
          <th class="num">费用</th>
          <th>更新</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in visible" :key="r.id" class="row" @click="open(r.id)">
          <td>
            <div style="font-weight: 500">{{ r.topic }}</div>
            <div class="hint mono">{{ r.id }} · {{ r.sandbox ? "允许代码执行" : "仅检索" }}</div>
          </td>
          <td><span class="pill" :class="statusTone(r.status)"><i class="dot" />{{ statusLabel(r.status) }}</span></td>
          <td class="num mono">{{ r.steps }} / {{ r.maxSteps }}</td>
          <td class="num" style="min-width: 120px">
            <div class="bar" :class="{ warn: pct(r.costCents, r.maxCostCents) > 80 }"><i :style="{ width: pct(r.costCents, r.maxCostCents) + '%' }" /></div>
            <div class="hint mono">{{ pct(r.costCents, r.maxCostCents) }}%</div>
          </td>
          <td class="num mono">¥{{ (r.costCents / 100).toFixed(2) }}</td>
          <td class="hint">{{ r.updatedAt }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>