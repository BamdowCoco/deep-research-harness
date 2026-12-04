import { createRouter, createWebHistory } from "vue-router";

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", name: "runs", component: () => import("./views/RunsView.vue"), meta: { title: "任务列表" } },
    { path: "/runs/new", name: "new", component: () => import("./views/NewRunView.vue"), meta: { title: "新建任务" } },
    { path: "/runs/:id", name: "run", component: () => import("./views/RunDetailView.vue"), meta: { title: "运行详情" } },
    { path: "/runs/:id/evidence", name: "evidence", component: () => import("./views/EvidenceView.vue"), meta: { title: "证据板" } },
    { path: "/runs/:id/report", name: "report", component: () => import("./views/ReportView.vue"), meta: { title: "报告" } },
    { path: "/runs/:id/sandbox", name: "sandbox", component: () => import("./views/SandboxView.vue"), meta: { title: "沙箱记录" } },
    { path: "/evals", name: "evals", component: () => import("./views/EvalsView.vue"), meta: { title: "评测看板" } },
    { path: "/settings", name: "settings", component: () => import("./views/SettingsView.vue"), meta: { title: "设置" } },
  ],
});