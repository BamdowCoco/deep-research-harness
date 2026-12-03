<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";

const route = useRoute();
const runId = computed(() => route.params.id);

const html = `
<h2>结论</h2>
<p>在 <b>3000 万向量以内、单团队运维</b> 的场景下，Qdrant 的综合成本最低 <span class="cite">[1]</span>；当规模超过 1 亿且需要多租户隔离时，Milvus 的分布式能力更合适 <span class="cite">[4]</span>。</p>

<h3>成本</h3>
<ul>
  <li>自托管 Qdrant 的内存占用约为 Milvus 的 60% <span class="cite">[1]</span></li>
  <li>pgvector 在 1000 万规模下 QPS ≈ 320（召回 0.95）<span class="cite">[2]</span></li>
  <li>Milvus 托管版按 CU 计费，自托管成本主要是人力 <span class="cite">[3]</span></li>
</ul>

<h3>风险</h3>
<p>单机 Qdrant 在 2 亿向量以上有延迟抖动 <span class="cite">[5]</span>，与 [1] 的结论存在冲突，需要结合规模判断。</p>
`;

const citations = [
  { id: 1, text: "Qdrant vs Milvus: cost and performance", url: "https://example.com/qdrant-vs-milvus" },
  { id: 2, text: "pgvector 0.8 benchmark", url: "https://example.org/pgvector-bench" },
  { id: 3, text: "Vector DB pricing comparison 2026", url: "https://example.net/pricing" },
  { id: 4, text: "Milvus architecture deep dive", url: "https://example.com/milvus-arch" },
  { id: 5, text: "Qdrant single-node limits", url: "https://example.org/qdrant-limits" },
];
</script>

<template>
  <div class="page-head">
    <div>
      <h1 style="font-size: 18px">报告</h1>
      <div class="sub">引用编号可点；校验通过 21 / 23 条，2 条待补搜。</div>
    </div>
    <div class="actions">
      <button class="btn ghost">导出 Markdown</button>
      <button class="btn primary">复制引用</button>
    </div>
  </div>

  <div class="tabs">
    <RouterLink :to="`/runs/${runId}`">轨迹</RouterLink>
    <RouterLink :to="`/runs/${runId}/evidence`">证据板</RouterLink>
    <RouterLink :to="`/runs/${runId}/report`">报告</RouterLink>
    <RouterLink :to="`/runs/${runId}/sandbox`">沙箱</RouterLink>
  </div>

  <div class="grid two">
    <article class="card pad report" v-html="html" />

    <aside class="card pad">
      <div class="hint" style="letter-spacing: 0.08em">引用来源</div>
      <ol style="margin: 10px 0 0; padding-left: 18px; font-size: 12.5px">
        <li v-for="c in citations" :key="c.id" style="margin-bottom: 8px">
          <a :href="c.url" target="_blank" rel="noreferrer">{{ c.text }}</a>
        </li>
      </ol>

      <div style="margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line)" class="kv">
        <span class="k">引用总数</span><span class="mono">23</span>
        <span class="k">可核查</span><span class="mono">21</span>
        <span class="k">冲突</span><span class="mono">1</span>
      </div>
    </aside>
  </div>
</template>

<style>
.report h2 { font-size: 18px; margin: 4px 0 10px; }
.report h3 { font-size: 14px; margin: 20px 0 8px; }
.report p, .report li { font-size: 13.5px; line-height: 1.85; }
.report ul { padding-left: 18px; }
.report .cite { font: 600 12px var(--mono); color: var(--indigo); background: var(--indigo-soft); border-radius: 4px; padding: 1px 5px; margin-left: 2px; }
</style>