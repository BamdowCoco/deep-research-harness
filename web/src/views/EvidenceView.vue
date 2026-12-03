<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { getEvidence, type EvidenceDto } from "../api";
import { sources as mockSources } from "../data";

const route = useRoute();
const runId = computed(() => route.params.id);
const evidence = ref<EvidenceDto[]>([]);
const offline = ref(false);

function fromMock() {
  evidence.value = (mockSources as any[]).map((s) => ({
    id: s.id,
    quote: s.quote,
    verdict: s.verdict,
    relevance: s.relevance,
    source: { url: s.url, title: s.title, domain: s.domain },
  }));
}

onMounted(async () => {
  try {
    evidence.value = await getEvidence(String(runId.value));
  } catch {
    offline.value = true;
    fromMock();
  }
});

const conflicts = computed(() => evidence.value.filter((e) => e.verdict === "refute"));
const avgRelevance = computed(() =>
  evidence.value.length
    ? (evidence.value.reduce((n, e) => n + e.relevance, 0) / evidence.value.length).toFixed(2)
    : "—",
);
</script>

<template>
  <div class="page-head">
    <div>
      <h1 style="font-size: 18px">证据板</h1>
      <div class="sub">每条结论都绑定到具体来源和原文句子；反驳证据会显式标出，不偷偷合并。</div>
    </div>
  </div>

  <div v-if="offline" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">接口未连接，显示演示数据</b>
  </div>

  <div class="tabs">
    <RouterLink :to="`/runs/${runId}`">轨迹</RouterLink>
    <RouterLink :to="`/runs/${runId}/evidence`">证据板</RouterLink>
    <RouterLink :to="`/runs/${runId}/report`">报告</RouterLink>
    <RouterLink :to="`/runs/${runId}/sandbox`">沙箱</RouterLink>
  </div>

  <div v-if="conflicts.length" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">发现 {{ conflicts.length }} 条反驳证据</b>
    <div class="hint" style="margin-top: 4px">报告里会并列呈现，并标注来源；不替读者下结论。</div>
  </div>

  <div class="grid two">
    <div class="grid" style="gap: 10px">
      <div v-if="!evidence.length" class="card pad empty">还没有证据；等运行到 evidence_judge 后再看。</div>
      <article v-for="e in evidence" :key="e.id" class="card pad">
        <div style="display: flex; justify-content: space-between; gap: 12px; align-items: baseline">
          <div style="min-width: 0">
            <div style="font-weight: 600">{{ e.source.title || e.source.domain }}</div>
            <a :href="e.source.url" class="hint mono" target="_blank" rel="noreferrer">{{ e.source.domain }}</a>
          </div>
          <span class="pill" :class="e.verdict === 'support' ? 'ok' : e.verdict === 'refute' ? 'bad' : ''">
            <i class="dot" />{{ e.verdict === "support" ? "支持" : e.verdict === "refute" ? "反驳" : "中性" }}
          </span>
        </div>
        <blockquote style="margin: 10px 0 0; padding: 8px 12px; border-left: 3px solid var(--line); background: #fafbfd; color: #333842; font-size: 12.5px">
          {{ e.quote }}
        </blockquote>
        <div style="display: flex; gap: 10px; align-items: center; margin-top: 10px">
          <span class="hint">相关性</span>
          <div class="bar" style="flex: 1"><i :style="{ width: e.relevance * 100 + '%' }" /></div>
          <span class="mono small">{{ e.relevance.toFixed(2) }}</span>
        </div>
      </article>
    </div>

    <aside class="card pad">
      <div class="hint" style="letter-spacing: 0.08em">统计</div>
      <div class="kv" style="margin-top: 10px">
        <span class="k">证据总数</span><span class="mono">{{ evidence.length }}</span>
        <span class="k">支持</span><span class="mono">{{ evidence.filter((e) => e.verdict === "support").length }}</span>
        <span class="k">反驳</span><span class="mono">{{ conflicts.length }}</span>
        <span class="k">平均相关性</span><span class="mono">{{ avgRelevance }}</span>
      </div>
      <div class="hint" style="margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line)">
        引用校验会逐条检查「引用的句子是否真的出现在原文」，不通过的会退回补搜。
      </div>
    </aside>
  </div>
</template>