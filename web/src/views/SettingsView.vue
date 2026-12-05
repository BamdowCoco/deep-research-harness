<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { getSettings, saveSettings, testSettings, type AppSettings, type TestResult } from "../api";

const settings = ref<AppSettings | null>(null);
const offline = ref(false);
const saving = ref(false);
const testing = ref(false);
const message = ref("");
const error = ref("");
const testResult = ref<TestResult | null>(null);
const models = ref<string[]>([]);
const pulling = ref(false);

/** 表单只放「要提交的值」；密钥不回显，留空表示不修改。 */
const form = ref({ provider: "", base_url: "", model: "", api_key: "" });

const presets = computed(() => settings.value?.presets ?? []);
const ready = computed(() => settings.value?.llm_ready ?? false);
/** 填过 key（本次输入或已保存）才允许拉模型：没有 key 拉回来也是 401。 */
const hasKey = computed(() => Boolean(form.value.api_key) || (settings.value?.has_api_key ?? false));
const canPull = computed(() => Boolean(form.value.base_url) && hasKey.value);
const debugMode = computed(() => settings.value?.debug_mode ?? false);

function applyPreset(id: string) {
  const preset = presets.value.find((p) => p.id === id);
  if (!preset) return;
  form.value.provider = preset.id;
  form.value.base_url = preset.base_url;
  form.value.model = preset.model;
  error.value = "";
}

async function load() {
  try {
    const data = await getSettings();
    settings.value = data;
    form.value = {
      provider: data.provider,
      base_url: data.base_url,
      model: data.model,
      api_key: "",
    };
  } catch {
    offline.value = true;
  }
}

async function save() {
  saving.value = true;
  message.value = "";
  error.value = "";
  try {
    const patch: Record<string, unknown> = {
      provider: form.value.provider,
      base_url: form.value.base_url,
      model: form.value.model,
    };
    if (form.value.api_key) patch.api_key = form.value.api_key;
    settings.value = await saveSettings(patch);
    form.value.api_key = "";
    message.value = "已保存";
  } catch (e: any) {
    error.value = e?.message || "保存失败";
  } finally {
    saving.value = false;
  }
}

async function runTest() {
  testing.value = true;
  testResult.value = null;
  message.value = "";
  error.value = "";
  try {
    const patch: Record<string, unknown> = { base_url: form.value.base_url, model: form.value.model };
    if (form.value.api_key) patch.api_key = form.value.api_key;
    testResult.value = await testSettings(patch);
    if (testResult.value.ok) {
      message.value = "连接可用";
      models.value = testResult.value.models;
    }
  } catch (e: any) {
    error.value = e?.message || "测试失败";
  } finally {
    testing.value = false;
  }
}

/**
 * 拉取该厂商的可用模型：打的就是 ``{base_url}/models``，和「测试连接」同一件事，
 * 只是把返回的模型名填进候选列表。拉不到就保留手填，不阻塞保存。
 */
async function pullModels() {
  pulling.value = true;
  testResult.value = null;
  message.value = "";
  error.value = "";
  try {
    const patch: Record<string, unknown> = { base_url: form.value.base_url, model: form.value.model };
    if (form.value.api_key) patch.api_key = form.value.api_key;
    const result = await testSettings(patch);
    testResult.value = result;
    models.value = result.models;
    if (result.ok && result.models.length) {
      message.value = `拉到 ${result.models.length} 个可用模型`;
      if (!form.value.model) form.value.model = result.models[0];
    } else if (result.ok) {
      message.value = "接口可用，但没返回模型列表，请手动填写模型名";
    }
  } catch (e: any) {
    error.value = e?.message || "拉取失败";
  } finally {
    pulling.value = false;
  }
}

async function toggleDebug(value: boolean) {
  try {
    settings.value = await saveSettings({ debug_mode: value });
    message.value = value ? "已打开调试模式：不再调用模型" : "已关闭调试模式";
  } catch (e: any) {
    error.value = e?.message || "切换失败";
  }
}

const statusText = computed(() => {
  if (debugMode.value) return "调试模式";
  if (ready.value) return "已配置";
  return "未配置";
});

const presetDocs = "https://github.com/bkywksj/ai-profile-docs";

onMounted(load);
</script>

<template>
  <div class="page-head">
    <div>
      <h1>设置</h1>
      <div class="sub">模型 API、检索源与调试模式。没配好之前，任务会被拦住并提示来这里。</div>
    </div>
    <div class="actions">
      <span class="pill" :class="debugMode ? 'warn' : ready ? 'ok' : 'bad'">
        <i class="dot" />{{ statusText }}
      </span>
    </div>
  </div>

  <div v-if="offline" class="card pad" style="border-color: #f0d5a6; background: #fdf4e3; margin-bottom: 12px">
    <b style="color: #a15c07">接口未连接</b>
    <div class="hint" style="margin-top: 4px">先启动 API：uv run uvicorn app.main:app --port 8200</div>
  </div>

  <div v-if="message" class="card pad" style="border-color: #bfe3c8; background: #eefaf1; margin-bottom: 12px">
    <b style="color: #067647">{{ message }}</b>
  </div>
  <div v-if="error" class="card pad" style="border-color: #f2c3bf; background: #fdecea; margin-bottom: 12px">
    <b style="color: #b42318">{{ error }}</b>
  </div>

  <div class="grid two stretch">
    <div class="card pad">
      <!-- 小节标题与提示语要有层级差：标题更深更粗，提示语保持浅灰 -->
      <div class="section-title">模型 API</div>

      <div class="field" style="margin-top: 12px">
        <label>厂商预设</label>
        <div class="preset-grid">
          <button
            v-for="p in presets"
            :key="p.id"
            class="preset"
            :class="{ active: form.provider === p.id }"
            @click="applyPreset(p.id)"
          >
            <b>{{ p.name }}</b>
            <span class="hint">{{ p.note }}</span>
          </button>
        </div>
        <div class="hint" style="margin-top: 6px">
          选预设只会填地址与默认模型，密钥仍需自己填。
        </div>
      </div>

      <div class="field">
        <label>Base URL</label>
        <input v-model="form.base_url" placeholder="https://api.deepseek.com/v1" />
      </div>

      <div class="field">
        <label>API Key</label>
        <input
          v-model="form.api_key"
          type="password"
          :placeholder="settings?.has_api_key ? `已保存 ${settings.api_key_masked}（留空不修改）` : 'sk-...'"
        />
      </div>

      <div class="field">
        <label>模型</label>
        <div style="display: flex; gap: 8px">
          <select v-if="models.length" v-model="form.model" style="flex: 1">
            <option v-if="form.model && !models.includes(form.model)" :value="form.model">
              {{ form.model }}（当前值）
            </option>
            <option v-for="m in models" :key="m" :value="m">{{ m }}</option>
          </select>
          <input v-else v-model="form.model" placeholder="deepseek-chat" style="flex: 1" />

          <button class="btn ghost" :disabled="pulling || !canPull" @click="pullModels">
            {{ pulling ? "拉取中…" : "拉取模型" }}
          </button>
          <button v-if="models.length" class="btn ghost" @click="models = []">手填</button>
        </div>
        <div class="hint" style="margin-top: 5px">
          拉取会顺带验证 key：能拉到说明地址与密钥都对；没有列表时可点「手填」输入模型名。
        </div>
        <div v-if="!canPull" class="hint" style="margin-top: 4px; color: var(--muted)">
          先填 Base URL 与 API Key，才能拉取模型列表。
        </div>
      </div>

      <div style="display: flex; gap: 8px; align-items: center; margin-top: 4px">
        <button class="btn ghost" :disabled="testing || !form.base_url" @click="runTest">
          {{ testing ? "测试中…" : "测试连接" }}
        </button>
        <button class="btn primary" :disabled="saving" @click="save">
          {{ saving ? "保存中…" : "保存" }}
        </button>
        <span v-if="settings?.verified_at" class="hint">上次测通：{{ settings.verified_at.replace("T", " ") }}</span>
      </div>

      <div
        v-if="testResult"
        class="card pad"
        style="margin-top: 12px"
        :style="testResult.ok ? 'border-color:#bfe3c8;background:#eefaf1' : 'border-color:#f2c3bf;background:#fdecea'"
      >
        <b :style="testResult.ok ? 'color:#067647' : 'color:#b42318'">
          {{ testResult.ok ? `连接可用（${testResult.latency_ms}ms）` : "连接失败" }}
        </b>
        <div v-if="testResult.error" class="hint mono" style="margin-top: 4px">{{ testResult.error }}</div>
        <div v-if="testResult.models.length" class="hint" style="margin-top: 4px">
          可用模型 {{ testResult.models.length }} 个：{{ testResult.models.slice(0, 4).join("、") }}…
        </div>
      </div>

      <div class="hint" style="margin-top: 12px">
        base_url 只写到版本段（多数是 <code>/v1</code>，智谱是 <code>/v4</code>）；来源见
        <a :href="presetDocs" target="_blank" rel="noreferrer">ai-profile-docs</a>。
      </div>
    </div>

    <aside class="card pad">
      <div class="hint" style="letter-spacing: 0.08em">运行方式</div>

      <div class="field" style="margin-top: 12px">
        <label class="check">
          <input type="checkbox" :checked="debugMode" @change="toggleDebug(($event.target as HTMLInputElement).checked)" />
          <span class="box" />
          <span>临时调试模式（不调用模型）</span>
        </label>
        <div class="hint hint-strong" style="margin-top: 6px">
          打开后拆题走规则版、检索走本地 mock，不用任何 key 就能把流程跑通。
          它只用于开发和演示，产出的报告不代表接入真实模型后的质量。
        </div>
      </div>

      <div class="field">
        <label>检索来源</label>
        <select
          :value="settings?.search_provider"
          @change="saveSettings({ search_provider: ($event.target as HTMLSelectElement).value }).then((d) => (settings = d))"
        >
          <option value="mock">Mock（离线）</option>
          <option value="deepseek">DeepSeek 官方搜索（复用上面的 key）</option>
          <option value="tavily">Tavily（需 TAVILY_API_KEY）</option>
          <option value="searxng">SearXNG（自建）</option>
          <option value="bing">Bing（直连，无需 key）</option>
        </select>
        <div class="hint" style="margin-top: 6px">
          直连 Bing 只拿得到标题与摘要；DeepSeek 搜索支持 site: 语法并回传正文，
          推荐优先用它（与上面的模型 key 共用鉴权）。
        </div>
        <label style="margin-top: 12px; display: block">
          检索服务的 API Key（选 Tavily 等需要单独 key 的源时填；DeepSeek 搜索留空即可）
        </label>
        <input
          :placeholder="settings?.search_api_key_masked || '留空表示沿用上面的模型 key'"
          @change="saveSettings({ search_api_key: ($event.target as HTMLInputElement).value }).then((d) => (settings = d))"
        />
        <div class="hint" style="margin-top: 6px">
          与模型 key 分开存：换检索服务不会动到模型配置，反之亦然。
        </div>
      </div>

      <div class="hint" style="margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line); line-height: 1.75">
        既没有配好模型、也没打开调试模式时，新建任务会被拒绝并提示回这一页——
        避免「以为在用模型，其实在跑规则」。
      </div>
    </aside>
  </div>
</template>

<style>
/* 小节标题：比正文更深更粗，和下面的提示语拉开层级，避免整屏一片灰看不清重点 */
.section-title {
  font-size: 15px;
  font-weight: 700;
  color: #0b1220;
  letter-spacing: 0.02em;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--line);
}
.preset-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
/* 这一段是要读者照着做的说明，不是脚注：放大、加粗、用正文色，别混在一堆灰字里 */
.hint-strong {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
  line-height: 1.7;
}
.preset {
  display: flex; flex-direction: column; gap: 2px; align-items: flex-start;
  padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--radius);
  background: #fff; cursor: pointer; text-align: left; font: inherit; color: var(--ink);
}
.preset:hover { border-color: #c7cbff; }
.preset.active { border-color: var(--indigo); background: var(--indigo-soft); }
.preset .hint { font-size: 12px; line-height: 1.45; }
@media (max-width: 720px) {
  .preset-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .preset .hint { display: none; }
}
</style>