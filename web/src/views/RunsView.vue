<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { deleteRun, listRuns, statusLabel, statusTone, toRunRow } from "../api";
import { runs as mockRuns } from "../data";

const router = useRouter();
const filter = ref<"all" | "active" | "done">("all");
const list = ref<any[]>([]);
const offline = ref(false);
const loading = ref(false);
const updatedAt = ref("");
const page = ref(0);
const pageSize = 20;
const total = ref(0);

/**
 * 排序与筛选都在后端做：前端只负责翻页，避免「当前页再排一次」的错觉。
 *
 * @param silent 定时轮询用：不显示「刷新中」，避免每 5 秒闪一次
 */
async function load(silent = false) {
  if (!silent) loading.value = true;
  try {
    const data = await listRuns(pageSize, page.value * pageSize, filter.value);
    list.value = data.items.map(toRunRow);
    total.value = data.total;
    offline.value = false;
    updatedAt.value = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  } catch {
    offline.value = true;
    if (!silent) list.value = (mockRuns as any[]).slice(0, pageSize);
    total.value = mockRuns.length;
  } finally {
    loading.value = false;
  }
}

/**
 * 列表里的课题只显示前 48 个字，超出加省略号。
 *
 * 为什么不用 CSS 的 line-clamp：在 table-cell 里它会撑破单元格、和后面的状态胶囊重叠
 * （check_design 实测报过「文字叠在一起」）。这里直接截字符，布局一定稳。
 *
 * @param topic 完整课题
 * @returns 截断后的文本
 */
function shortTopic(topic: string): string {
  const text = topic || "";
  return text.length > 48 ? `${text.slice(0, 48)}…` : text;
}

/**
 * 表格里的更新时间只显示「月-日 时:分」。
 *
 * 完整时间戳（2026/12/7 02:56:57）在窄屏下会把这一列撑破；
 * 完整值放在 title 里，需要精确时间时悬停可看。
 *
 * @param value 后端返回的时间串
 * @returns 短格式时间；解析不了就原样返回
 */
function shortTime(value: string): string {
  const match = /^(\d{4})\/(\d{1,2})\/(\d{1,2})\s+(\d{1,2}:\d{2})/.exec(value || "");
  if (!match) return value || "";
  const [, , month, day, time] = match;
  return `${month.padStart(2, "0")}-${day.padStart(2, "0")} ${time}`;
}

function setFilter(next: "all" | "active" | "done") {
  if (filter.value === next) return;
  filter.value = next;
  page.value = 0;
  load();
}

function prevPage() {
  if (page.value === 0) return;
  page.value -= 1;
  load();
}

function nextPage() {
  if (page.value + 1 >= pageCount.value) return;
  page.value += 1;
  load();
}

const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));
const visible = computed(() => list.value);

// 定时刷新：有进行中的任务时才追进度，全部结束就降频，避免空转打扰后端。
// 页面隐藏时一律跳过请求。
const POLL_ACTIVE_MS = 5000;
const POLL_IDLE_MS = 30000;
let timer: number | null = null;
let idleTimer: number | null = null;

/** 列表里是否有还在跑的任务（决定用哪个轮询频率）。 */
const hasActive = computed(() =>
  list.value.some((item: any) => item.status === "running" || item.status === "queued"),
);

function schedulePoll() {
  if (timer !== null) window.clearInterval(timer);
  const interval = hasActive.value ? POLL_ACTIVE_MS : POLL_IDLE_MS;
  timer = window.setInterval(() => {
    if (document.visibilityState === "visible" && !loading.value) load(true);
  }, interval);
}

onMounted(async () => {
  await load();
  schedulePoll();
});

// 任务全部结束后把频率降下来（不必等下一次整轮刷新才生效）
watch(hasActive, () => schedulePoll());

onUnmounted(() => {
  if (timer !== null) window.clearInterval(timer);
  if (idleTimer !== null) window.clearTimeout(idleTimer);
});

function open(id: string) {
  router.push(`/runs/${id}`);
}

const selectMode = ref(false);
const selected = ref<string[]>([]);

function toggleSelectMode() {
  selectMode.value = !selectMode.value;
  selected.value = [];
}

function toggleOne(id: string) {
  const index = selected.value.indexOf(id);
  if (index >= 0) selected.value.splice(index, 1);
  else selected.value.push(id);
}

const allChecked = computed(
  () => visible.value.length > 0 && selected.value.length === visible.value.length,
);

function toggleAll() {
  selected.value = allChecked.value ? [] : visible.value.map((r) => r.id);
}

async function removeSelected() {
  const ids = [...selected.value];
  if (!ids.length) return;
  if (!window.confirm(`删除选中的 ${ids.length} 条任务？步骤、来源、证据与报告都会一起删掉，不可恢复。`)) {
    return;
  }
  const failed: string[] = [];
  for (const id of ids) {
    try {
      await deleteRun(id);
    } catch (e: any) {
      failed.push(`${id.slice(0, 8)}: ${e?.message || "删除失败"}`);
    }
  }
  selected.value = [];
  await load();
  if (failed.length) window.alert(`部分未删除（进行中的任务需先取消）：\n${failed.join("\n")}`);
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
      <template v-if="!selectMode">
        <button class="btn ghost" title="进入多选，可批量删除" @click="toggleSelectMode">
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true" style="vertical-align: -2px; margin-right: 5px">
            <rect x="1.5" y="1.5" width="13" height="13" rx="3" stroke="currentColor" stroke-width="1.4" />
            <path d="M4.5 8l2.2 2.2L11.5 5.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
          选择
        </button>
        <button class="btn ghost" :disabled="loading" @click="load()">
          {{ loading ? "刷新中…" : "刷新" }}
        </button>
        <button class="btn primary" @click="router.push('/runs/new')">新建任务</button>
      </template>
      <template v-else>
        <span class="hint" style="align-self: center">已选 {{ selected.length }} 项</span>
        <button class="btn ghost" :disabled="!visible.length" @click="toggleAll">
          {{ allChecked ? "全不选" : "全选本页" }}
        </button>
        <button class="btn danger" :disabled="!selected.length" @click="removeSelected">
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true" style="vertical-align: -2px; margin-right: 5px">
            <path d="M3 4.5h10M6 4.5V3h4v1.5M5 4.5l.6 8.2h4.8l.6-8.2" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
          删除所选
        </button>
        <button class="btn ghost" @click="toggleSelectMode">取消</button>
      </template>
    </div>
  </div>

  <div v-if="offline" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">接口未连接，当前显示演示数据</b>
    <div class="hint" style="margin-top: 4px">先启动 API 与 worker：uv run uvicorn app.main:app --port 8200</div>
  </div>

  <div class="tabs">
    <a href="#" :class="{ 'router-link-active': filter === 'all' }" @click.prevent="setFilter('all')">全部</a>
    <a href="#" :class="{ 'router-link-active': filter === 'active' }" @click.prevent="setFilter('active')">进行中</a>
    <a href="#" :class="{ 'router-link-active': filter === 'done' }" @click.prevent="setFilter('done')">已结束</a>
    <span class="hint" style="margin-left: auto; align-self: center">
          共 {{ total }} 条<span v-if="updatedAt" class="refresh-note"> · 上次更新 {{ updatedAt }}</span>
        </span>
  </div>

  <div class="card">
    <table class="runs-table">
      <thead>
        <tr>
          <th v-if="selectMode" style="width: 44px">
            <input type="checkbox" :checked="allChecked" @change="toggleAll" aria-label="全选" />
          </th>
          <th>课题</th>
          <th class="col-status center">状态</th>
          <th class="num col-steps center">步数</th>
          <th class="num col-budget center">预算消耗</th>
          <th class="num col-cost center">费用</th>
          <th class="col-time">更新</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in visible" :key="r.id" class="row" @click="selectMode ? toggleOne(r.id) : open(r.id)">
          <td v-if="selectMode" @click.stop>
            <input
              type="checkbox"
              :checked="selected.includes(r.id)"
              @change="toggleOne(r.id)"
              :aria-label="`选择 ${r.topic}`"
            />
          </td>
          <td>
            <div class="topic-cell" :title="r.topic">{{ shortTopic(r.topic) }}</div>
            <div class="hint mono run-meta">{{ r.id }} · {{ r.sandbox ? "允许代码执行" : "仅检索" }}</div>
          </td>
          <td class="center"><span class="pill" :class="statusTone(r.status)"><i class="dot" />{{ statusLabel(r.status) }}</span></td>
          <td class="num mono center">{{ r.steps }} / {{ r.maxSteps }}</td>
          <td class="num center col-budget">
            <div class="bar" :class="{ warn: pct(r.costCents, r.maxCostCents) > 80 }"><i :style="{ width: pct(r.costCents, r.maxCostCents) + '%' }" /></div>
            <div class="hint mono">{{ pct(r.costCents, r.maxCostCents) }}%</div>
          </td>
          <td class="num mono center">{{ "¥" }}{{ (r.costCents / 100).toFixed(2) }}</td>
          <td class="hint" :title="r.updatedAt">{{ shortTime(r.updatedAt) }}</td>
        </tr>
        <tr v-if="!loading && !visible.length">
          <td :colspan="selectMode ? 7 : 6" class="small" style="padding: 22px 14px; color: var(--muted)">
            没有符合条件的任务。
          </td>
        </tr>
      </tbody>
    </table>

    <div class="pager">
      <span class="hint">
        第 {{ page + 1 }} / {{ pageCount }} 页 · 每页 {{ pageSize }} 条
      </span>
      <div style="display: flex; gap: 8px">
        <button class="btn ghost" :disabled="page === 0 || loading" @click="prevPage">上一页</button>
        <button class="btn ghost" :disabled="page + 1 >= pageCount || loading" @click="nextPage">下一页</button>
      </div>
    </div>
  </div>
</template>

<style>
/* 课题可能是一整句长问题（拆题后的子问题也可能很长）：
   限制两行、超出省略，避免把整张表的行高撑开；完整内容看 title 提示。 */
/* 表格用固定布局：自动布局下各列宽由内容撑开，长课题会把单元格撑破、
   并把状态胶囊压到文字下面。固定布局 + 列宽后，课题列自己换行，其他列不移动。 */
.runs-table { table-layout: fixed; width: 100%; }
/* id 行不换行：固定布局下它会顶出单元格、压到状态列上；截断即可 */
.run-meta { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
/* 列宽用百分比而不是固定像素：页面变窄时这些列一起缩，把宽度让给课题列。
   固定像素会在窄屏下把课题列挤成一条竖线（实测折成 6 行）。 */
.runs-table .col-status { width: 11%; }
/* 胶囊不换行：状态文案固定（已完成/已取消…），换行会顶出列宽 */
.runs-table .pill { white-space: nowrap; }
/* 窄且变化不大的列居中：状态、步数、预算、费用；课题与更新保持左对齐 */
.runs-table th.center, .runs-table td.center { text-align: center; }
/* 居中列的左右内边距收紧：11% 的状态列减去 28px 内边距只剩 55px，
   装不下 65px 的胶囊，会被挤到不居中。收紧到 6px 后内容区足够。 */
.runs-table th.center, .runs-table td.center { padding-left: 6px; padding-right: 6px; }
.runs-table .bar { max-width: 112px; margin: 0 auto; }
.runs-table .col-steps { width: 8%; }
.runs-table .col-budget { width: 12%; }
.runs-table .col-cost { width: 9%; }
.runs-table .col-time { width: 12%; }
.topic-cell {
  font-weight: 500;
  word-break: break-word;
  overflow-wrap: anywhere;
  white-space: normal;
}
.pager {
  display: flex; justify-content: space-between; align-items: center;
  padding: 10px 14px; border-top: 1px solid var(--line);
}
</style>
