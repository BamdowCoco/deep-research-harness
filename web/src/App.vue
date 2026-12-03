<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";

const route = useRoute();
const title = computed(() => (route.meta.title as string) || "工作台");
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

        <div class="group">当前任务</div>
        <RouterLink to="/runs/r-2f91">
          <span class="ico">◔</span><span class="label">运行详情</span>
        </RouterLink>
        <RouterLink to="/runs/r-2f91/evidence">
          <span class="ico">❝</span><span class="label">证据板</span>
        </RouterLink>
        <RouterLink to="/runs/r-2f91/report">
          <span class="ico">▦</span><span class="label">报告</span>
        </RouterLink>
        <RouterLink to="/runs/r-2f91/sandbox">
          <span class="ico">⌘</span><span class="label">沙箱记录</span>
        </RouterLink>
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
        <span class="pill teal"><i class="dot" />本地环境</span>
        <span class="small muted">演示数据</span>
      </header>
      <main class="content">
        <RouterView />
      </main>
    </div>
  </div>
</template>