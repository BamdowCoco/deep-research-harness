<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute } from "vue-router";
import { sandboxRuns } from "../data";

const route = useRoute();
const runId = computed(() => route.params.id);
const ordered = computed(() =>
  [...sandboxRuns].sort((a, b) => {
    const pa = a.status === "pending" ? 0 : 1;
    const pb = b.status === "pending" ? 0 : 1;
    return pa !== pb ? pa - pb : b.id - a.id;
  }),
);
const selected = ref(ordered.value[0]);
const decided = ref<"approved" | "rejected" | null>(null);

const tone = (s: string) =>
  s === "ok" ? "ok" : s === "blocked" || s === "error" ? "bad" : s === "pending" ? "warn" : "";
const label = (s: string) =>
  s === "ok" ? "成功" : s === "blocked" ? "已拦截" : s === "timeout" ? "超时" : s === "pending" ? "待确认" : "失败";
</script>

<template>
  <div class="page-head">
    <div>
      <h1 style="font-size: 18px">沙箱记录</h1>
      <div class="sub">每次执行都有代码、退出码与耗时；被拦截的代码不会运行。</div>
    </div>
  </div>

  <div class="tabs">
    <RouterLink :to="`/runs/${runId}`">轨迹</RouterLink>
    <RouterLink :to="`/runs/${runId}/evidence`">证据板</RouterLink>
    <RouterLink :to="`/runs/${runId}/report`">报告</RouterLink>
    <RouterLink :to="`/runs/${runId}/sandbox`">沙箱</RouterLink>
  </div>

  <div class="grid stack">
    <aside class="card pad">
      <div style="display: flex; justify-content: space-between; align-items: baseline">
        <div class="hint" style="letter-spacing: 0.08em">执行详情</div>
        <span class="pill" :class="tone(selected.status)"><i class="dot" />{{ label(selected.status) }}</span>
      </div>

      <div class="hint" style="margin-top: 12px">代码</div>
      <pre class="code">{{ selected.code }}</pre>

      <div v-if="selected.status === 'blocked'" class="card pad" style="margin-top: 12px; border-color: #f2c3bf; background: #fdecea">
        <b style="color: #b42318">已拦截：{{ selected.reason }}</b>
        <div class="hint" style="margin-top: 4px">AST 白名单拒绝执行；报告里会标注「该计算被安全策略拦截」。</div>
      </div>

      <div v-if="selected.stdout" style="margin-top: 12px">
        <div class="hint">stdout</div>
        <pre class="code">{{ selected.stdout }}</pre>
      </div>

      <div v-if="selected.status === 'pending'" style="margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line)">
        <div class="hint" style="margin-bottom: 8px">代码需要人工确认后才会执行。</div>
        <div style="display: flex; gap: 8px">
          <button class="btn primary" @click="decided = 'approved'">批准执行</button>
          <button class="btn danger" @click="decided = 'rejected'">拒绝</button>
        </div>
        <div v-if="decided" class="hint" style="margin-top: 8px">
          {{ decided === "approved" ? "已批准，执行结果将回填为证据。" : "已拒绝，报告会标注该计算未执行。" }}
        </div>
      </div>
    </aside>
    <div>
      <div class="card">
        <table>
          <thead><tr><th class="num">#</th><th>状态</th><th class="num">耗时</th><th>时间</th><th>说明</th></tr></thead>
          <tbody>
            <tr
              v-for="s in ordered"
              :key="s.id"
              class="row"
              :style="selected.id === s.id ? 'background:#f8faff' : ''"
              @click="selected = s; decided = null"
            >
              <td class="num mono">{{ s.id }}</td>
              <td><span class="pill" :class="tone(s.status)"><i class="dot" />{{ label(s.status) }}</span></td>
              <td class="num mono">{{ s.ms ? s.ms + "ms" : "—" }}</td>
              <td class="hint mono">{{ s.at }}</td>
              <td class="small">{{ s.reason || (s.status === "pending" ? "等待人工确认" : "执行完成") }}</td>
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