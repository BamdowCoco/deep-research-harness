<script setup lang="ts">
/**
 * 课题列只显示前 22 字：表格固定布局下，nowrap 的长文本会画出单元格，
 * 视觉上被裁掉、但测量工具判定为「和相邻列叠字」。直接截字符最稳。
 *
 * @param topic 完整课题
 * @returns 截断后的文本
 */
import { computed, onMounted, ref } from "vue";
import { getEvalLatest, type EvalSuite, type EvalSummary, type SandboxStats } from "../api";
import { formatDuration } from "../format";

/**
 * 课题列只显示前 22 字：表格固定布局下，nowrap 的长文本虽然视觉被裁掉，
 * 但测量工具仍按完整文本判定，会报「和相邻列叠字」。直接截字符最稳。
 *
 * @param topic 完整课题
 * @returns 截断后的文本
 */
function shortTopic(topic: string): string {
  const text = topic || "";
  return text.length > 22 ? `${text.slice(0, 22)}…` : text;
}

const suite = ref<EvalSuite | null>(null);
const summary = ref<EvalSummary | null>(null);
const sandbox = ref<SandboxStats | null>(null);
const offline = ref(false);

onMounted(async () => {
  try {
    const latest = await getEvalLatest();
    if (latest.available) {
      suite.value = latest;
      summary.value = latest.summary;
      sandbox.value = latest.sandbox;
    }
  } catch {
    offline.value = true;
  }
});

const CAT_LABEL: Record<string, string> = { factoid: "事实", compare: "对比", sparse: "开放" };
const catLabel = (cat: string) => CAT_LABEL[cat] || cat;

const cards = computed(() => {
  const s = summary.value;
  if (!s) return [];
  return [
    {
      label: "完成率",
      value: `${Math.round(s.completion_rate * 100)}%`,
      note: `${s.completed} / ${s.total} 题跑到终态`,
    },
    {
      label: "可核查率",
      value: `${Math.round(s.verified_ratio_mean * 100)}%`,
      note: "引用句能在来源原文里定位",
    },
    {
      label: "P95 耗时",
      value: formatDuration(s.latency_p95_ms),
      note: `P50 ${formatDuration(s.latency_p50_ms)}`,
    },
    {
      label: "引用数均值",
      value: `${s.citations_mean}`,
      note: `达标率 ${Math.round(s.expectation_rate * 100)}%`,
    },
  ];
});

const secondary = computed(() => {
  const s = summary.value;
  const sb = sandbox.value;
  if (!s) return [];
  return [
    { label: "单次成本", value: `${s.cost_cents_mean} 分` },
    { label: "token 均值", value: `${s.tokens_mean}` },
    { label: "沙箱调用", value: sb ? `${sb.calls}` : "—" },
    { label: "沙箱拦截率", value: sb ? `${Math.round(sb.block_rate * 100)}%` : "—" },
  ];
});

const categories = computed(() => {
  const s = summary.value;
  if (!s) return [];
  return Object.entries(s.by_category).map(([cat, bucket]) => ({
    cat,
    label: catLabel(cat),
    completed: bucket.completed,
    total: bucket.total,
    citations: bucket.citations,
  }));
});

const generatedAt = computed(() => {
  const raw = suite.value?.generated_at;
  return raw ? new Date(raw).toLocaleString("zh-CN", { hour12: false }) : "—";
});
</script>

<template>
  <div class="page-head">
    <div>
      <h1>评测看板</h1>
      <div class="sub">
        20 题固定集（事实 7 / 对比 7 / 开放 6）；指标机械可算，不含主观打分。
      </div>
    </div>
    <div class="actions">
      <span v-if="suite" class="pill teal"><i class="dot" />{{ suite.file }}</span>
    </div>
  </div>

  <div v-if="offline" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">接口未连接</b>
    <div class="hint" style="margin-top: 4px">先启动 API：uv run uvicorn app.main:app --port 8200</div>
  </div>

  <div v-if="!offline && !suite" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">还没有跑过评测集</b>
    <div class="hint mono" style="margin-top: 6px">uv run python evals/run_eval.py</div>
  </div>

  <template v-if="suite">
    <div class="grid four" style="margin-bottom: 12px">
      <div v-for="m in cards" :key="m.label" class="card pad metric">
        <div class="hint">{{ m.label }}</div>
        <div class="mono" style="font-size: 24px; font-weight: 600; margin: 4px 0">{{ m.value }}</div>
        <div class="hint">{{ m.note }}</div>
      </div>
    </div>

    <div class="card pad" style="margin-bottom: 12px; display: flex; gap: 28px; flex-wrap: wrap">
      <div v-for="s in secondary" :key="s.label">
        <div class="hint">{{ s.label }}</div>
        <div class="mono" style="font-size: 15px; margin-top: 2px">{{ s.value }}</div>
      </div>
      <div style="flex: 1"></div>
      <div class="hint" style="align-self: flex-end">生成于 {{ generatedAt }}</div>
    </div>

    <div class="grid two stretch evals-grid">
      <div class="card">
        <table class="evals-table">
          <thead>
            <tr>
              <th>题号</th><th>课题</th><th>类型</th><th>状态</th>
              <th class="num">引用</th><th class="num">可核查</th><th class="num">耗时</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in suite.rows" :key="row.id" class="row">
              <td class="mono">{{ row.id }}</td>
              <td>{{ shortTopic(row.topic) }}</td>
              <td class="hint">{{ catLabel(row.cat) }}</td>
              <td>
                <span class="pill" :class="row.status === 'completed' ? 'ok' : 'warn'">
                  <i class="dot" />{{ row.status === "completed" ? "完成" : row.status }}
                </span>
              </td>
              <td class="num mono">{{ row.citations }}</td>
              <td class="num mono">{{ Math.round(row.verified_ratio * 100) }}%</td>
              <td class="num mono">{{ formatDuration(row.elapsed_ms) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <aside class="card pad">
        <div class="hint" style="letter-spacing: 0.08em">分类完成情况</div>
        <div style="margin-top: 12px; display: flex; flex-direction: column; gap: 10px">
          <div v-for="c in categories" :key="c.cat">
            <div style="display: flex; justify-content: space-between" class="hint">
              <span>{{ c.label }}</span>
              <span class="mono">{{ c.completed }}/{{ c.total }} · 引用 {{ c.citations }}</span>
            </div>
            <div class="bar"><i :style="{ width: (c.completed / c.total) * 100 + '%' }" /></div>
          </div>
        </div>

        <div class="hint" style="margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line); line-height: 1.75">
          当前用 mock 检索 + 规则写作：每道题都会拿到 5 条引用、可核查率 100%，
          所以这组数字衡量的是<strong>流水线是否跑通</strong>，还不能区分题目难度。
          换成真实检索与模型后，同一套脚本直接对比。
        </div>
        <div class="hint" style="margin-top: 8px; line-height: 1.75">
          成本与 token 为 0，是因为没配模型 key，拆题走了规则版——不是统计漏了。
        </div>
      </aside>
    </div>
  </template>
</template>

<style scoped>
/* 评测表 7 列：固定布局 + 课题列省略，避免把卡片撑破、压到右侧统计栏上 */
/* 评测表 7 列，和右侧统计栏并排时每一列都被压缩、课题必然溢出。
   改为上下堆叠：表格吃满宽度，统计栏放到下方。 */
.evals-grid { grid-template-columns: minmax(0, 1fr); }
.evals-table { table-layout: fixed; width: 100%; }
.evals-table th, .evals-table td { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.evals-table th:nth-child(1) { width: 64px; }
.evals-table th:nth-child(3) { width: 96px; }
.evals-table th:nth-child(4) { width: 96px; }
.evals-table th:nth-child(5), .evals-table th:nth-child(6), .evals-table th:nth-child(7) { width: 84px; }
</style>
