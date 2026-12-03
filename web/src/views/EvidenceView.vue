<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { sources } from "../data";

const route = useRoute();
const runId = computed(() => route.params.id);
const conflicts = computed(() => sources.filter((s) => s.conflict));
</script>

<template>
  <div class="page-head">
    <div>
      <h1 style="font-size: 18px">证据板</h1>
      <div class="sub">每条结论都绑定到具体来源和原文句子；冲突会显式标出，不偷偷合并。</div>
    </div>
  </div>

  <div class="tabs">
    <RouterLink :to="`/runs/${runId}`">轨迹</RouterLink>
    <RouterLink :to="`/runs/${runId}/evidence`">证据板</RouterLink>
    <RouterLink :to="`/runs/${runId}/report`">报告</RouterLink>
    <RouterLink :to="`/runs/${runId}/sandbox`">沙箱</RouterLink>
  </div>

  <div v-if="conflicts.length" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">发现 {{ conflicts.length }} 处冲突证据</b>
    <div class="hint" style="margin-top: 4px">报告里会并列呈现两种说法，并标注来源；不替读者下结论。</div>
  </div>

  <div class="grid two">
    <div class="grid" style="gap: 10px">
      <article v-for="s in sources" :key="s.id" class="card pad">
        <div style="display: flex; justify-content: space-between; gap: 12px; align-items: baseline">
          <div style="min-width: 0">
            <div style="font-weight: 600">{{ s.title }}</div>
            <a :href="s.url" class="hint mono" target="_blank" rel="noreferrer">{{ s.domain }}</a>
          </div>
          <span class="pill" :class="s.verdict === 'support' ? 'ok' : s.verdict === 'refute' ? 'bad' : ''">
            <i class="dot" />{{ s.verdict === "support" ? "支持" : s.verdict === "refute" ? "反驳" : "中性" }}
          </span>
        </div>
        <blockquote style="margin: 10px 0 0; padding: 8px 12px; border-left: 3px solid var(--line); background: #fafbfd; color: #333842; font-size: 12.5px">
          {{ s.quote }}
        </blockquote>
        <div style="display: flex; gap: 10px; align-items: center; margin-top: 10px">
          <span class="hint">相关性</span>
          <div class="bar" style="flex: 1"><i :style="{ width: s.relevance * 100 + '%' }" /></div>
          <span class="mono small">{{ s.relevance.toFixed(2) }}</span>
          <span v-if="s.conflict" class="pill warn"><i class="dot" />冲突</span>
        </div>
      </article>
    </div>

    <aside class="card pad">
      <div class="hint" style="letter-spacing: 0.08em">统计</div>
      <div class="kv" style="margin-top: 10px">
        <span class="k">来源总数</span><span class="mono">{{ sources.length }}</span>
        <span class="k">支持</span><span class="mono">{{ sources.filter((s) => s.verdict === "support").length }}</span>
        <span class="k">反驳</span><span class="mono">{{ sources.filter((s) => s.verdict === "refute").length }}</span>
        <span class="k">平均相关性</span><span class="mono">{{ (sources.reduce((n, s) => n + s.relevance, 0) / sources.length).toFixed(2) }}</span>
      </div>
      <div class="hint" style="margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line)">
        引用校验会逐条检查「引用的句子是否真的出现在原文」，不通过的会退回补搜。
      </div>
    </aside>
  </div>
</template>