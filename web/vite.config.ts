import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import { existsSync, readFileSync, statSync } from "node:fs";
import { extname, join, resolve } from "node:path";

/**
 * 把 docs/设计 下的静态稿挂到 /design 路径，只在 dev server 生效。
 *
 * 为什么需要它：设计工作台按「目标」分屏，打开本地 HTML 文件会替换掉应用页面，
 * 于是一切到项目路径图，前面的页面就找不回来了。
 * 让设计稿与应用页面同源（都是 127.0.0.1:5173），就能在同一个会话里并排保留。
 */
function designDocs() {
  const designDir = resolve(__dirname, "../docs/设计");
  const MIME: Record<string, string> = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
  };

  return {
    name: "dsh-serve-design-docs",
    configureServer(server: any) {
      server.middlewares.use("/design", (req: any, res: any, next: () => void) => {
        const path = decodeURIComponent((req.url || "/").split("?")[0]);
        const file = resolve(join(designDir, "." + path));
        // 只允许读设计目录内的文件，避免路径穿越
        if (!file.startsWith(designDir) || !existsSync(file) || statSync(file).isDirectory()) {
          return next();
        }
        res.setHeader("content-type", MIME[extname(file).toLowerCase()] || "application/octet-stream");
        res.end(readFileSync(file));
      });
    },
  };
}

export default defineConfig({
  plugins: [vue(), designDocs()],
  server: {
    port: 5173,
    host: "127.0.0.1",
    // 允许读 web 根目录（应用本体）与 docs（设计稿），两者同源才能在一个会话里并排
    fs: { allow: [resolve(__dirname), resolve(__dirname, "../docs")] },
  },
});