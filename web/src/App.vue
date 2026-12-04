<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { getSettings } from "./api";

const route = useRoute();
const debugMode = ref(false);

onMounted(async () => {
  try {
    debugMode.value = (await getSettings()).debug_mode;
  } catch {
    debugMode.value = false;
  }
});
const title = computed(() => (route.meta.title as string) || "工作台");

/** 当前任务：路由里有 id 就用它，否则回退到上次打开的那条。 */
const lastRunId = ref(localStorage.getItem("dsh:lastRunId") || "");
watch(
  () => route.params.id,
  (id) => {
    if (typeof id === "string" && id) {
      lastRunId.value = id;
      localStorage.setItem("dsh:lastRunId", id);
    }
  },
  { immediate: true },
);
const currentRunId = computed(() => lastRunId.value);
</script>

<template>
  <div class="app">
    <aside class="side">
      <div class="brand">
        <div class="name">深度研究流水线</div>
        <div class="sub">deep-research-harness</div>
      </div>

      <nav class="nav">
        <div class="group">工作台</div>
        <RouterLink to="/" exact-active-class="router-link-active">
          <span class="ico">▤</span><span class="label">任务列表</span>
        </RouterLink>
        <RouterLink to="/runs/new">
          <span class="ico">＋</span><span class="label">新建任务</span>
        </RouterLink>
        <RouterLink to="/evals">
          <span class="ico">◫</span><span class="label">评测看板</span>
        </RouterLink>
        <RouterLink to="/settings">
          <span class="ico">⚙</span><span class="label">设置</span>
        </RouterLink>

        <template v-if="currentRunId">
          <div class="group">当前任务</div>
          <RouterLink :to="`/runs/${currentRunId}`">
            <span class="ico">◔</span><span class="label">运行详情</span>
          </RouterLink>
          <RouterLink :to="`/runs/${currentRunId}/evidence`">
            <span class="ico">❝</span><span class="label">证据板</span>
          </RouterLink>
          <RouterLink :to="`/runs/${currentRunId}/report`">
            <span class="ico">▦</span><span class="label">报告</span>
          </RouterLink>
          <RouterLink :to="`/runs/${currentRunId}/sandbox`">
            <span class="ico">⌘</span><span class="label">沙箱记录</span>
          </RouterLink>
        </template>
      </nav>

      <div class="foot">
        <div>模型 deepseek-flash</div>
        <div>预算 500 分 / 次</div>
      </div>
    </aside>

    <div class="main">
      <header class="topbar">
        <span class="crumb">工作台 / <b>{{ title }}</b></span>
        <span class="spacer" />
        <span v-if="debugMode" class="pill warn" title="未调用模型，拆题走规则、检索走 mock">
          <i class="dot" />调试模式
        </span>
        <span class="pill teal env-pill"><i class="dot" />本地环境</span>
      </header>
      <main class="content">
        <RouterView />
      </main>
    </div>
  </div>
</template>