/// <reference types="vite/client" />

// 没有 vue-tsc 时，让 tsc 至少能对 .ts 做类型检查：.vue 声明为宽松组件类型。
declare module "*.vue" {
  import type { DefineComponent } from "vue";
  const component: DefineComponent<Record<string, unknown>, Record<string, unknown>, unknown>;
  export default component;
}