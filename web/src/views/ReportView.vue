<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { getReport, getRun, type ReportDto } from "../api";

const route = useRoute();
const runId = computed(() => route.params.id);
const offline = ref(false);
/** 运行存在但还没产出报告（例如排队中、取消在写作之前）。 */
const missing = ref(false);
const report = ref<ReportDto | null>(null);
const topic = ref("");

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
  getRun(String(runId.value))
    .then((run) => (topic.value = run.topic))
    .catch(() => (topic.value = ""));
  try {
    report.value = await getReport(String(runId.value));
  } catch (e: any) {
    // 404 = 这次运行还没有报告；其它错误才当成接口不通，退回演示数据
    if (String(e?.message || "").includes("404")) {
      missing.value = true;
    } else {
      offline.value = true;
      report.value = { markdown: FALLBACK_MD, citations: FALLBACK_CITATIONS, verified_ratio: 0.92 };
    }
  }
});

const citations = computed(() => report.value?.citations ?? []);
const ratio = computed(() => Math.round((report.value?.verified_ratio ?? 0) * 100));

/** 按钮的短暂反馈：'' 正常 / 'done' 成功 / 'fail' 失败。 */
const actionState = ref<"" | "done" | "fail">("");
let actionTimer: number | undefined;

function flash(state: "done" | "fail") {
  actionState.value = state;
  window.clearTimeout(actionTimer);
  actionTimer = window.setTimeout(() => (actionState.value = ""), 1600);
}

/**
 * 导出 Markdown。
 *
 * 导出的是后端返回的完整 markdown（含「证据清单」），与页面上隐藏那一段不冲突：
 * 页面为了不重复展示来源而省掉它，文件里要保留，读者脱离系统时也能追到出处。
 */
function exportMarkdown() {
  const raw = report.value?.markdown ?? "";
  if (!raw) return;
  // 老报告没有首行标题，导出时补上，保证文件自带报告标题
  const md = raw.startsWith("# ") ? raw : `# ${topic.value || "报告"}\n\n${raw}`;
  // 文件名用报告标题（首行 H1），而不是 report-<id>：用户存下来要能认出来是哪份。
  // 去掉文件系统不允许的字符，并限长。
  const heading = (md.match(/^#\s+(.+)$/m)?.[1] || topic.value || "报告").trim();
  const safeName = heading.replace(/[\\/:*?"<>|]/g, "").slice(0, 60) || "报告";
  const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${safeName}.md`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  // 立刻 revoke 会让部分浏览器取消下载，延后释放
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
  flash("done");
}

/** 复制引用：每行一条，便于贴进文档或工单。 */
async function copyCitations() {
  const lines = citations.value.map((c) => `[${c.n}] ${c.title || c.url} ${c.url}`.trim());
  if (!lines.length) return;
  const text = lines.join("\n");
  try {
    await navigator.clipboard.writeText(text);
    flash("done");
  } catch {
    // 非安全上下文（http）没有 clipboard API，退回 textarea + execCommand。
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    flash(ok ? "done" : "fail");
  }
}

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
      // URL 里不允许出现中文标点：否则「（https://x）」「https://x，」会把括号/逗号吃进链接
      /(^|[\s（(])(https?:\/\/[^\s<>&\u3000-\u303F\uFF00-\uFFEF]+)/g,
      (_m, pre: string, url: string) => `${pre}${anchor(url)}`,
    );
}

function inline(text: string, links: Map<number, string>): string {
  // 行内代码先于其它规则处理：报告里常出现 `take_gil`、`site:` 这类片段，
  // 原样渲染会把反引号直接露出来（实测 GIL 报告的每个标识符都带反引号）。
  return autolink(esc(text))
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/\[(\d+)\]/g, (_, n) => {
      const url = links.get(Number(n));
      const label = `[${n}]`;
      return url
        ? `<a class="cite" href="${esc(url)}" target="_blank" rel="noreferrer">${label}</a>`
        : `<span class="cite">${label}</span>`;
    });
}

/** 极简 Markdown：标题、有序/无序列表、表格、段落、链接与引用角标。 */
function mdToHtml(md: string, links: Map<number, string>): string {
  const out: string[] = [];
  let list: "ul" | "ol" | null = null;
  const closeList = () => {
    if (list) out.push(`</${list}>`);
    list = null;
  };

  const lines = md.split("\n");
  const isRow = (line: string) => line.trim().startsWith("|") && line.trim().endsWith("|");
  const isSeparator = (line: string) => /^\|[\s:|-]+\|$/.test(line.trim());
  const cellsOf = (line: string) =>
    line.trim().slice(1, -1).split("|").map((c) => c.trim());

  /** 表格：第一行当表头，中间的分隔行丢掉，其余是数据行。 */
  const renderTable = (rows: string[]): string => {
    const body = rows.filter((row) => !isSeparator(row)).map(cellsOf);
    if (!body.length) return "";
    const [head, ...rest] = body;
    const th = head.map((c) => `<th>${inline(c, links)}</th>`).join("");
    const trs = rest
      .map((cells) => `<tr>${cells.map((c) => `<td>${inline(c, links)}</td>`).join("")}</tr>`)
      .join("");
    // 表格外面套一层：横向滚动交给容器，table 自身保持 display:table + width:100%。
    // 之前把 table 设成 display:block（为了滚动），内部表格按内容收缩，
    // 右侧会留一条空白，看着像没铺满。
    return `<div class="table-wrap"><table><thead><tr>${th}</tr></thead><tbody>${trs}</tbody></table></div>`;
  };

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index].trim();
    if (!line) {
      closeList();
      continue;
    }

    if (isRow(line)) {
      closeList();
      const rows: string[] = [];
      while (index < lines.length && isRow(lines[index].trim())) {
        rows.push(lines[index].trim());
        index += 1;
      }
      index -= 1;
      out.push(renderTable(rows));
      continue;
    }

    if (line.startsWith("## ")) {
      closeList();
      out.push(`<h3>${inline(line.slice(3), links)}</h3>`);
    } else if (line.startsWith("# ")) {
      closeList();
      out.push(`<h2>${inline(line.slice(2), links)}</h2>`);
    } else if (line.startsWith("- ") || line.startsWith("* ")) {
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

/**
 * 正文只渲染结论与问题：「证据清单」是所有来源的逐条罗列，与侧栏重复。
 * markdown 原文保持完整（导出/存档仍带来源）。
 */
const bodyMd = computed(() => {
  let md = report.value?.markdown ?? "";
  // 首行的「# 课题」由页面标题承担，正文里不再重复
  md = md.replace(/^\s*#\s+.*\n+/, "");
  const cut = md.indexOf("## 证据清单");
  return cut >= 0 ? md.slice(0, cut) : md;
});

const rendered = computed(() => {
  const links = new Map<number, string>();
  for (const c of report.value?.citations ?? []) links.set(c.n, c.url);
  return mdToHtml(bodyMd.value, links);
});
</script>

<template>
  <div class="page-head">
    <div>
      <h1 style="font-size: 18px">{{ topic || "报告" }}</h1>
      <div class="sub">引用编号可点；校验通过 {{ ratio }}%（{{ citations.length }} 条引用）。</div>
    </div>
    <div class="actions">
      <button class="btn ghost" :disabled="!report" @click="exportMarkdown">
        {{ actionState === "done" ? "已导出" : "导出 Markdown" }}
      </button>
      <button class="btn primary" :disabled="!citations.length" @click="copyCitations">
        {{ actionState === "fail" ? "复制失败" : actionState === "done" ? "已复制" : "复制引用" }}
      </button>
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
    <article v-if="rendered" class="card pad report" v-html="rendered" />
    <article v-else class="card pad report">
      <div class="hint">{{ missing ? "这次运行还没有产出报告（可能仍在生成，或在写作前就结束了）。" : "报告内容为空。" }}</div>
    </article>

    <aside class="card pad">
      <div class="hint" style="letter-spacing: 0.08em">引用来源</div>
      <ol class="source-list">
        <li v-for="c in citations" :key="c.n">
          <span class="n">[{{ c.n }}]</span>
          <a :href="c.url" target="_blank" rel="noreferrer">{{ c.title || c.url }}</a>
        </li>
      </ol>

      <div class="kv" style="margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line)">
        <span class="k">引用总数</span><span class="mono">{{ citations.length }}</span>
        <span class="k">可核查率</span><span class="mono">{{ ratio }}%</span>
      </div>
      <div class="hint" style="margin-top: 10px; line-height: 1.7">
        可核查率 = 引用句能在对应来源原文里找到的比例，衡量可溯源，不是结论对错。
      </div>
    </aside>
  </div>
</template>

<style>
/* 方案 B：要点式。层级拉开、正文收紧、列表与高亮承担信息组织。 */
.report-page { width: 100%; }
/* 宽屏上限：1280 下完全铺满；更宽的屏两侧留白，正文行长不至于无限拉长 */
.report { width: 100%; max-width: 1100px; }

@media (min-width: 1600px) {
  .grid.two.report-page { grid-template-columns: minmax(0, 1fr) 400px; }
}

/* 窄屏：报告与来源栏并排会把正文挤到 330px 左右，表格必然折行；
   1240 以下改为上下堆叠，正文拿回整行宽度 */
@media (max-width: 1240px) {
  .grid.two.report-page { grid-template-columns: minmax(0, 1fr); }
}

.report h2 {
  font-size: 21px; line-height: 1.35; margin: 0 0 6px; letter-spacing: -0.01em;
}
.report h2::after {
  content: ""; display: block; width: 42px; height: 3px;
  background: var(--indigo); margin-top: 10px; border-radius: 2px;
}
.report h3 {
  font-size: 16px; margin: 26px 0 10px; padding-bottom: 6px;
  border-bottom: 1px solid var(--line); letter-spacing: 0.01em;
}
.report h4 { font-size: 14px; margin: 14px 0 6px; color: #303a4d; }
.report p, .report li { font-size: 14px; line-height: 1.8; }
.report p { margin: 8px 0; }
.report ul, .report ol { padding-left: 18px; margin: 6px 0 10px; }
.report li { margin: 4px 0; }
.report li::marker { color: var(--indigo); }
/* 表格可能 4 列以上：容器窄时允许横向滚动，不能把「依据」列裁掉——
   读者看不到引用列，就等于这张表没有出处。 */
/* 表格与正文同字号、同宽：字号 12.5 → 14px，铺满卡片；列多时保持横向滚动 */`n/* 表格容器负责横向滚动；表格本身铺满卡片宽度 */
/* 表格不横向滚动：窄屏时靠固定布局 + 单元格换行自适应，保证一屏看完 */
.table-wrap { width: 100%; margin: 12px 0 16px; }
.report table { width: 100%; table-layout: auto; border-collapse: collapse; font-size: 14px; line-height: 1.7; }
.report th, .report td { border: 1px solid var(--line); padding: 8px 10px; text-align: left; vertical-align: top; white-space: normal; overflow-wrap: anywhere; word-break: break-word; }
/* 表头也允许换行：nowrap 会把窄屏下的列顶宽，逼出横向滚动 */
.report th { background: #f2f4fb; font-weight: 600; white-space: normal; }
.report tbody tr:nth-child(even) td { background: #fafbff; }
/* 重点：荧光笔效果比纯加粗更容易扫到 */
.report strong, .report b {
  font-weight: 600;
  background: linear-gradient(transparent 62%, #ffe9a8 62%);
  padding: 0 1px;
}

.report-page .source-list { list-style: none; margin: 10px 0 0; padding: 0; font-size: 12.5px; }
.report-page .source-list li { display: flex; align-items: baseline; gap: 6px; margin-bottom: 8px; }
.report-page .source-list .n { flex: 0 0 auto; color: var(--muted); font: 500 12px var(--mono); }
.report-page .source-list a {
  flex: 1; min-width: 0; color: var(--indigo); text-decoration: none;
  line-height: 1.6; padding: 4px 0;
  /* 长 URL 与长提交号会把这一列撑出卡片（实测伸出 389px），必须允许任意断行 */
  overflow-wrap: anywhere; word-break: break-word;
}
.report-page .source-list a:hover { text-decoration: underline; }

/* 正文宽度：直接用卡片宽度铺满（方案 B）。
   试过限宽居中（46em）与限宽左对齐（54em）：宽屏下两侧留白太多，观感空；
   用户选择铺满，行长约 55–60 字，靠 1.75 行高与段间距缓解阅读疲劳。 */
/* 行内代码：报告里出现 `take_gil`、`site:` 这类片段，用等宽底衬区分 */
.report code {
  font: 0.95em/1.5 var(--mono);
  background: #eef1f8;
  border: 1px solid var(--line);
  border-radius: 4px;
  padding: 0 4px;
  overflow-wrap: anywhere;
}

.report a.cite {
  text-decoration: none; font: 600 12px var(--mono); color: var(--indigo);
  background: var(--indigo-soft); border-radius: 4px; margin-left: 2px;
  /* 可点击的元素要有够大的点击区：表格里的角标尤其小 */
  display: inline-block; padding: 3px 6px; line-height: 18px;
}
.report a.cite:hover { background: #dfe3ff; }
.report a.src { color: var(--indigo); text-decoration: underline; text-underline-offset: 2px; overflow-wrap: anywhere; }
.report a.src:hover { color: var(--ink); }
</style>

