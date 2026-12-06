<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { createRun, getSettings, NEEDS_SETUP, suggestTitle } from "../api";

const router = useRouter();
const canRun = ref(true);
const needsSetup = ref(false);
const submitError = ref("");

onMounted(async () => {
  try {
    const s = await getSettings();
    canRun.value = s.can_run;
    searchProvider.value = s.search_provider || "mock";
  } catch {
    canRun.value = true;
  }
});
const topic = ref("");
const budget = ref("标准");
const sandbox = ref(true);
// 是否让 agent 根据课题内容生成一个更准的标题；关掉就用用户写的原课题
// 标题建议：只有用户点「生成标题」才调模型，采纳与否由用户决定
const autoTitle = ref(false);
const titleSuggestion = ref("");
const titleError = ref("");
const suggesting = ref(false);

/**
 * 请模型给一个标题建议（可反复点击换一版）。
 */
async function askTitle() {
  if (suggesting.value || topic.value.trim().length < 4) return;
  suggesting.value = true;
  titleError.value = "";
  try {
    titleSuggestion.value = await suggestTitle(topic.value.trim());
  } catch {
    titleError.value = "标题生成失败，可以直接用你写的课题";
  } finally {
    suggesting.value = false;
  }
}

/**
 * 采纳建议：把课题输入框换成建议标题，之后提交的就是这个标题。
 */
function adoptTitle() {
  if (!titleSuggestion.value) return;
  topic.value = titleSuggestion.value;
  titleSuggestion.value = "";
}
// 检索源只在「设置」里配置；这里只展示当前值。
// 原来的下拉列的是 searxng/mock，既与设置冲突，又从未提交给后端（createRun 不带该字段），
// 属于纯装饰控件，已删除。
const searchProvider = ref("mock");
const PROVIDER_LABEL: Record<string, string> = {
  deepseek: "DeepSeek 官方搜索",
  tavily: "Tavily",
  bing: "Bing（直连）",
  searxng: "SearXNG（自建）",
  mock: "Mock（离线）",
};
const searchProviderLabel = computed(
  () => PROVIDER_LABEL[searchProvider.value] || searchProvider.value,
);
const maxSteps = ref(24);
const submitted = ref(false);

const presets = [
  { name: "轻量", steps: 12, cost: 120, desc: "3 个子问题，适合事实型" },
  { name: "标准", steps: 24, cost: 500, desc: "4–5 个子问题，含引用校验" },
  { name: "深度", steps: 40, cost: 1200, desc: "允许补搜两轮，耗时长" },
];

const picked = computed(() => presets.find((p) => p.name === budget.value) || presets[1]);

async function submit() {
  if (!topic.value.trim()) return;
  submitted.value = true;
  submitError.value = "";
  try {
    const run = await createRun(topic.value.trim(), maxSteps.value, sandbox.value, undefined, autoTitle.value);
    router.push(`/runs/${run.id}`);
  } catch (e: any) {
    submitted.value = false;
    if (e?.code === NEEDS_SETUP) {
      needsSetup.value = true;
      canRun.value = false;
    } else {
      submitError.value = e?.message || "创建失败";
    }
  }
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>新建任务</h1>
      <div class="sub">课题越具体，规划出的子问题越收敛；预算决定最多能跑多少步。</div>
    </div>
    <div class="actions">
      <button class="btn ghost" @click="router.push('/')">取消</button>
      <button class="btn primary" :disabled="!topic.trim() || submitted || !canRun" @click="submit">
        {{ submitted ? "已创建…" : "创建并运行" }}
      </button>
    </div>
  </div>

  <div
    v-if="needsSetup || !canRun"
    class="card pad"
    style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px; display: flex; justify-content: space-between; gap: 16px; align-items: center; flex-wrap: wrap"
  >
    <div>
      <b style="color: #a15c07">还不能执行：没有可用的模型 API</b>
      <div class="hint" style="margin-top: 4px; line-height: 1.7">
        没有 key 时拆题会静默走规则版，报告看起来正常却不是你想要的效果。
        先去设置页填一个厂商、测通连接；只想先跑通流程就打开「临时调试模式」。
      </div>
    </div>
    <button class="btn primary" @click="router.push('/settings')">去设置</button>
  </div>

  <div v-if="submitError" class="card pad" style="border-color: #f2c3bf; background: #fdecea; margin-bottom: 12px">
    <b style="color: #b42318">创建失败</b>
    <div class="hint" style="margin-top: 4px">{{ submitError }}</div>
  </div>

  <div class="grid two">
    <div class="card pad">
      <div class="field">
        <div class="label-row">
          <label>研究课题</label>
          <!-- 标题由用户手动触发：agent 起的名字不一定合适，采纳与否、要不要换一版都由人决定 -->
          <button
            class="link-btn"
            type="button"
            :disabled="suggesting || topic.trim().length < 4"
            @click="askTitle"
          >
            {{ suggesting ? "生成中…" : "生成标题" }}
          </button>
        </div>
        <textarea v-model="topic" placeholder="例如：2026 年向量数据库选型，比较 Qdrant、Milvus、pgvector 的成本与召回" />
        <div class="hint" style="margin-top: 5px">写清对象、维度、时间范围；系统会拆成 3–5 个子问题。</div>
        <div v-if="titleSuggestion" class="title-suggest">
          <span class="title-text">{{ titleSuggestion }}</span>
          <button class="link-btn" type="button" @click="adoptTitle">采纳</button>
          <button class="link-btn" type="button" :disabled="suggesting" @click="askTitle">换一版</button>
          <button class="link-btn muted" type="button" @click="titleSuggestion = ''">不用</button>
        </div>
        <div v-if="titleError" class="hint" style="margin-top: 6px; color: var(--warn)">{{ titleError }}</div>
      </div>

      <div class="field">
        <label>预算档位</label>
        <div class="grid three" style="gap: 8px">
          <button
            v-for="p in presets"
            :key="p.name"
            class="card pad"
            style="text-align: left; cursor: pointer"
            :style="budget === p.name ? 'border-color:#4f46e5;background:#eef0ff' : ''"
            @click="budget = p.name; maxSteps = p.steps"
          >
            <div style="font-weight: 600">{{ p.name }}</div>
            <div class="hint">{{ p.steps }} 步 · ¥{{ (p.cost / 100).toFixed(2) }}</div>
            <div class="hint" style="margin-top: 4px">{{ p.desc }}</div>
          </button>
        </div>
      </div>

      <div class="field">
        <label>检索来源</label>
        <!-- 这里原本是个下拉，且只列了 searxng/mock，既与「设置」里的配置冲突，
             又从来没被提交给后端（createRun 不带这个字段）——纯装饰。改为只读展示。 -->
        <!-- 只读展示当前检索源：用与 select 同高的容器，名称不换行、右侧给入口 -->
        <div class="provider-line">
          <span class="provider-name">{{ searchProviderLabel }}</span>
          <router-link to="/settings" class="provider-edit">去设置里修改</router-link>
        </div>
      </div>

      <div class="field">
        <label class="check">
          <input v-model="sandbox" type="checkbox" />
          <span class="box" />
          <span>允许代码执行（统计与计算类任务）</span>
        </label>
        <div class="hint">执行在无网络沙箱里，需要人工确认后才会运行。</div>
      </div>

      <div class="field" v-if="false">
        <label class="check">
          <input v-model="autoTitle" type="checkbox" />
          <span class="box" />
          <span>让 agent 生成更合适的标题</span>
        </label>
      </div>
    </div>

    <aside class="card pad">
      <div class="hint" style="letter-spacing: 0.08em">预计消耗</div>
      <div class="mono" style="font-size: 28px; font-weight: 600; margin: 6px 0">¥{{ (picked.cost / 100).toFixed(2) }}</div>
      <div class="hint">最多 {{ picked.steps }} 步 · 超预算自动降级</div>

      <div style="margin-top: 16px" class="kv">
        <span class="k">子问题</span><span>3–5 个</span>
        <span class="k">引用校验</span><span>逐条核对</span>
        <span class="k">代码执行</span><span>{{ sandbox ? "允许（需确认）" : "关闭" }}</span>
        <span class="k">预计时长</span><span>{{ budget === "深度" ? "6–10 分钟" : "3–5 分钟" }}</span>
      </div>

      <div style="margin-top: 18px; padding-top: 14px; border-top: 1px solid var(--line)" class="hint">
        创建后可在「运行详情」里实时看节点轨迹；随时可以取消，已完成的步骤不会浪费。
      </div>
    </aside>
  </div>
</template>
<style scoped>
/* 只读的检索源展示：和 select 同高（35px），名称单行不断开，右侧放修改入口。
   之前借用 .kv + .mono，两列栅格只给 92px，中文名字被挤成两行。 */
.provider-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 35px;
  padding: 6px 11px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fafbfd;
}
.provider-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.provider-edit {
  font-size: 12.5px;
  color: var(--indigo);
  text-decoration: none;
  white-space: nowrap;
  /* 点击区至少 24px 高：纯文字链在触屏上很难点中 */
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  padding: 0 2px;
}
.provider-edit:hover { text-decoration: underline; }
</style>

<style scoped>
/* 标题建议行：默认不出现，点了「生成标题」才展开 */
.label-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.link-btn {
  border: 0; background: none; padding: 2px 4px; cursor: pointer;
  font-size: 12px; color: var(--indigo); min-height: 24px;
}
.link-btn:disabled { color: var(--muted); cursor: default; }
.link-btn.muted { color: var(--muted); }
.title-suggest {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  margin-top: 8px; padding: 8px 10px;
  border: 1px solid var(--line); border-radius: 8px; background: #fafbfd;
}
.title-text { font-size: 13px; font-weight: 600; color: var(--ink); }
</style>
