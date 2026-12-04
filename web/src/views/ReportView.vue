<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { getReport, type ReportDto } from "../api";

const route = useRoute();
const runId = computed(() => route.params.id);
const offline = ref(false);
const report = ref<ReportDto | null>(null);

const FALLBACK_MD = `## 结论
在 **3000 万向量以内、单团队运维** 的场景下，Qdrant 的综合成本最低 [1]；规模超过 1 亿且需要多租户时，Milvus 更合适 [2]。

## 成本
- 自托管 Qdrant 的内存占用约为 Milvus 的 60% [1]
- pgvector 在 1000 万规模下 QPS ≈ 320（召回 0.95）[3]

## 风险
- 单机 Qdrant 在 2 亿向量以上有延迟抖动 [4]`;

const FALLBACK_CITATIONS = [
  { n: 1, quote: "Qdrant 内存占用更低", url: "https://example.com/qdrant-vs-milvus", title: "Qdrant vs Milvus" },
  { n: 2, quote: "Milvus 支持多租户隔离", url: "https://example.com/milvus-arch", title: "Milvus 架构" },
  { n: 3, quote: "pgvector QPS ≈ 320", url: "https://example.org/pgvector-bench", title: "pgvector benchmark" },
  { n: 4, quote: "单机 2 亿以上有抖动", url: "https://example.org/qdrant-limits", title: "Qdrant 单机限制" },
];

onMounted(async () => {
  try {
    report.value = await getReport(String(runId.value));
  } catch {
    offline.value = true;
    report.value = { markdown: FALLBACK_MD, citations: FALLBACK_CITATIONS, verified_ratio: 0.92 };
  }
});

const citations = computed(() => report.value?.citations ?? []);
const ratio = computed(() => Math.round((report.value?.verified_ratio ?? 0) * 100));
/** 校验没通过的引用条数（``verified`` 缺省视为通过，老报告没有这个字段）。 */
const failedCount = computed(() => citations.value.filter((c) => c.verified === false).length);

function esc(text: string): string {
  return text.replace(
    /[&<>"]/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c] as string),
  );
}

/** 链接文字只显示域名与路径，避免一行里塞进整条 URL 把排版撑歪。 */
function shortUrl(url: string): string {
  const shown = url.replace(/^https?:\/\//, "").replace(/\/$/, "");
  return shown.length > 46 ? `${shown.slice(0, 44)}…` : shown;
}

function anchor(url: string): string {
  return `<a class="src" href="${esc(url)}" target="_blank" rel="noreferrer">${esc(shortUrl(url))}</a>`;
}

/**
 * 把报告里的链接变成可点的。
 *
 * 报告里的来源写成 ``<https://…>``（尖括号包住），转义后是 ``&lt;https://…&gt;``；
 * 先把它换掉，再处理不带尖括号的裸链接。必须排在引用角标之前——角标替换出来的
 * 锚点自带 ``href="https://…"``，排后面会被再次包一层。
 */
function autolink(html: string): string {
  return html
    .replace(/&lt;(https?:\/\/[^\s&]+?)&gt;/g, (_m, url: string) => anchor(url))
    .replace(
      /(^|[\s（(])(https?:\/\/[^\s<>&]+)/g,
      (_m, pre: string, url: string) => `${pre}${anchor(url)}`,
    );
}

function inline(text: string, links: Map<number, string>): string {
  return autolink(esc(text))
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/\[(\d+)\]/g, (_, n) => {
      const url = links.get(Number(n));
      const label = `[${n}]`;
      return url
        ? `<a class="cite" href="${esc(url)}" target="_blank" rel="noreferrer">${label}</a>`
        : `<span class="cite">${label}</span>`;
    });
}

/** 极简 Markdown：支持 #/##、有序/无序列表、段落、链接与引用角标，够报告展示。 */
function mdToHtml(md: string, links: Map<number, string>): string {
  const out: string[] = [];
  let list: "ul" | "ol" | null = null;
  const closeList = () => {
    if (list) out.push(`</${list}>`);
    list = null;
  };

  for (const raw of md.split("\n")) {
    const line = raw.trim();
    if (!line) {
      closeList();
      continue;
    }
    if (line.startsWith("## ")) {
      closeList();
      out.push(`<h3>${inline(line.slice(3), links)}</h3>`);
    } else if (line.startsWith("# ")) {
      closeList();
      out.push(`<h2>${inline(line.slice(2), links)}</h2>`);
    } else if (line.startsWith("- ")) {
      if (list !== "ul") {
        closeList();
        out.push("<ul>");
        list = "ul";
      }
      out.push(`<li>${inline(line.slice(2), links)}</li>`);
    } else if (/^\d+\.\s/.test(line)) {
      if (list !== "ol") {
        closeList();
        out.push("<ol>");
        list = "ol";
      }
      out.push(`<li>${inline(line.replace(/^\d+\.\s/, ""), links)}</li>`);
    } else {
      closeList();
      out.push(`<p>${inline(line, links)}</p>`);
    }
  }
  closeList();
  return out.join("");
}

const rendered = computed(() => {
  const links = new Map<number, string>();
  for (const c of report.value?.citations ?? []) links.set(c.n, c.url);
  return mdToHtml(report.value?.markdown ?? "", links);
});
</script>

<template>
  <div class="page-head">
    <div>
      <h1 style="font-size: 18px">报告</h1>
      <div class="sub">引用编号可点；校验通过 {{ ratio }}%（{{ citations.length }} 条引用）。</div>
    </div>
    <div class="actions">
      <button class="btn ghost">导出 Markdown</button>
      <button class="btn primary">复制引用</button>
    </div>
  </div>

  <div v-if="offline" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">接口未连接，显示演示报告</b>
  </div>

  <div class="tabs">
    <RouterLink :to="`/runs/${runId}`">轨迹</RouterLink>
    <RouterLink :to="`/runs/${runId}/evidence`">证据板</RouterLink>
    <RouterLink :to="`/runs/${runId}/report`">报告</RouterLink>
    <RouterLink :to="`/runs/${runId}/sandbox`">沙箱</RouterLink>
  </div>

  <div class="grid two report-page">
    <article class="card pad report" v-html="rendered" />

    <aside class="card pad">
      <div class="hint" style="letter-spacing: 0.08em">引用核对</div>

      <div class="kv" style="margin-top: 10px">
        <span class="k">引用总数</span><span class="mono">{{ citations.length }}</span>
        <span class="k">可核查率</span><span class="mono">{{ ratio }}%</span>
        <span class="k">未定位</span><span class="mono">{{ failedCount }}</span>
      </div>

      <div class="hint" style="margin-top: 14px; line-height: 1.75">
        来源只在正文「证据清单」列一次，这里不再重复。
      </div>
      <div class="hint" style="margin-top: 8px; line-height: 1.75">
        可核查率 = 引用句能在对应来源原文里找到的比例，衡量的是<strong>可溯源</strong>，不是结论是否正确。
      </div>
    </aside>
  </div>
</template>

<style>
/* 报告卡填满所在列；整页收成一个居中的排版列，宽屏上不会在两张卡之间留出空隙，
   单行字数也不会随屏幕一起变长（960 − 320 − 12 ≈ 628px，约 45 字）。 */
.report-page { max-width: 960px; margin: 0 auto; }
.report { width: 100%; }

.report h2 { font-size: 18px; margin: 4px 0 10px; }
.report h3 { font-size: 14px; margin: 20px 0 8px; }
.report p, .report li { font-size: 13.5px; line-height: 1.85; }
.report ul, .report ol { padding-left: 20px; margin: 8px 0; }
.report li { margin-bottom: 6px; }

/* 链接只有一种样子：编号与来源用同一套颜色、同一套下划线，避免两种链接风格打架。 */
.report a.cite,
.report a.src,
.report-page aside a {
  color: var(--indigo);
  text-decoration: underline;
  text-decoration-thickness: 1px;
  text-underline-offset: 2px;
  font-weight: 500;
}
.report a.cite { font-family: var(--mono); font-size: 12px; margin-left: 2px; }
.report a.src { overflow-wrap: anywhere; }
.report a.cite:hover,
.report a.src:hover,
.report-page aside a:hover { color: var(--ink); }

.report-page .kv .k { color: var(--muted); }
</style>