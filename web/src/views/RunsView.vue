<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { deleteRun, listRuns, statusLabel, statusTone, toRunRow } from "../api";
import { runs as mockRuns } from "../data";

const router = useRouter();
const filter = ref<"all" | "active" | "done">("all");
const list = ref<any[]>([]);
const offline = ref(false);
const loading = ref(false);
const page = ref(0);
const pageSize = 20;
const total = ref(0);

/** 排序与筛选都在后端做：前端只负责翻页，避免「当前页再排一次」的错觉。 */
async function load() {
  loading.value = true;
  try {
    const data = await listRuns(pageSize, page.value * pageSize, filter.value);
    list.value = data.items.map(toRunRow);
    total.value = data.total;
  } catch {
    offline.value = true;
    list.value = (mockRuns as any[]).slice(0, pageSize);
    total.value = mockRuns.length;
  } finally {
    loading.value = false;
  }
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

onMounted(load);

function open(id: string) {
  router.push(`/runs/${id}`);
}

async function remove(id: string, topic: string) {
  if (!window.confirm(`删除「${topic}」？步骤、来源、证据与报告都会一起删掉，不可恢复。`)) return;
  try {
    await deleteRun(id);
    await load();
  } catch (e: any) {
    window.alert(e?.message || "删除失败");
  }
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
    <a href="#" :class="{ 'router-link-active': filter === 'all' }" @click.prevent="setFilter('all')">全部</a>
    <a href="#" :class="{ 'router-link-active': filter === 'active' }" @click.prevent="setFilter('active')">进行中</a>
    <a href="#" :class="{ 'router-link-active': filter === 'done' }" @click.prevent="setFilter('done')">已结束</a>
    <span class="hint" style="margin-left: auto; align-self: center">共 {{ total }} 条</span>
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
          <th class="num">操作</th>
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
          <td class="num">
            <button class="btn sm danger" @click.stop="remove(r.id, r.topic)">删除</button>
          </td>
        </tr>
        <tr v-if="!loading && !visible.length">
          <td colspan="7" class="small" style="padding: 22px 14px; color: var(--muted)">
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
.pager {
  display: flex; justify-content: space-between; align-items: center;
  padding: 10px 14px; border-top: 1px solid var(--line);
}
</style>