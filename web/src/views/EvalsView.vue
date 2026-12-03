<script setup lang="ts">
import { computed } from "vue";
import { evals } from "../data";

const passRate = computed(() => Math.round((evals.filter((e) => e.passed).length / evals.length) * 100));
const avgCite = computed(() => evals.reduce((n, e) => n + e.citation, 0) / evals.length);
const avgCost = computed(() => evals.reduce((n, e) => n + e.cost, 0) / evals.length);

const metrics = computed(() => [
  { label: "完成率", value: passRate.value + "%", note: `${evals.filter((e) => e.passed).length} / ${evals.length} 题` },
  { label: "引用可核查率", value: (avgCite.value * 100).toFixed(0) + "%", note: "抽 50 条人工核对" },
  { label: "平均成本", value: "¥" + avgCost.value.toFixed(2), note: "单次运行" },
  { label: "P95 延迟", value: "4.2 min", note: "端到端" },
]);
</script>

<template>
  <div class="page-head">
    <div>
      <h1>评测看板</h1>
      <div class="sub">20 题固定集（事实 8 / 对比 8 / 开放 4）；指标每次改动都重跑。</div>
    </div>
    <div class="actions"><button class="btn ghost">重跑全部</button><button class="btn primary">导出报告</button></div>
  </div>

  <div class="grid four" style="margin-bottom: 12px">
    <div v-for="m in metrics" :key="m.label" class="card pad metric">
      <div class="hint">{{ m.label }}</div>
      <div class="mono" style="font-size: 24px; font-weight: 600; margin: 4px 0">{{ m.value }}</div>
      <div class="hint">{{ m.note }}</div>
    </div>
  </div>

  <div class="grid two stretch">
    <div class="card">
      <table>
        <thead><tr><th>题号</th><th>课题</th><th>类型</th><th>结果</th><th class="num">引用</th><th class="num">成本</th></tr></thead>
        <tbody>
          <tr v-for="e in evals" :key="e.id" class="row">
            <td class="mono">{{ e.id }}</td>
            <td>{{ e.topic }}</td>
            <td class="hint">{{ e.type }}</td>
            <td><span class="pill" :class="e.passed ? 'ok' : 'bad'"><i class="dot" />{{ e.passed ? "通过" : "未通过" }}</span></td>
            <td class="num mono">{{ (e.citation * 100).toFixed(0) }}%</td>
            <td class="num mono">¥{{ e.cost.toFixed(2) }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <aside class="card pad">
      <div class="hint" style="letter-spacing: 0.08em">引用可核查率分布</div>
      <div style="margin-top: 12px; display: flex; flex-direction: column; gap: 10px">
        <div v-for="e in evals" :key="e.id">
          <div style="display: flex; justify-content: space-between" class="hint">
            <span class="mono">{{ e.id }}</span><span class="mono">{{ (e.citation * 100).toFixed(0) }}%</span>
          </div>
          <div class="bar"><i :style="{ width: e.citation * 100 + '%' }" /></div>
        </div>
      </div>
      <div class="hint" style="margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line)">
        未通过的 E03 主要是引用错位，已进入 W2 的补搜回退。
      </div>
    </aside>
  </div>
</template>