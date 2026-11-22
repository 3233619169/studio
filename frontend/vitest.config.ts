import path from "node:path"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vitest/config"

/**
 * 前端单测配置（docs/studio-flow-redesign/03-test-matrix.md §5.2）。
 *
 * 设计取舍：
 * - environment 用 node，不引 jsdom/@testing-library：首轮被测对象是纯函数
 *   （studioRoute.ts 的 resolver/writer/parser 与 App.tsx 的入口分流），不需要 DOM。
 *   App.tsx 顶层会读 window.location.search，测试里用最小 window 桩满足它（见测试文件）。
 * - 复用 vite 的 @ 别名与 react 插件，避免 tsx/别名解析失败；不加载 tailwind 插件
 *   （样式与单测无关，且会让启动变慢）。
 * - 用例不得依赖 8088 后端或网络：所有输入都是 URLSearchParams / 字面量对象。
 */
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.{ts,tsx}"],
    exclude: ["node_modules", "dist"],
    // 单测必须是确定性的：禁止 .only 遗留
    allowOnly: false,
    reporters: ["default"],
    coverage: {
      // v8：与 vitest 同源，node 环境无需额外 transform
      provider: "v8",
      // 覆盖率口径 = 纯函数层（docs/studio-flow-redesign/03-test-matrix.md §5.2）。
      // src/App.tsx 等组件为 1500 行级渲染单元，首轮不做 DOM 渲染测试，故不纳入口径。
      include: ["src/lib/**/*.{ts,js}"],
      exclude: ["src/lib/**/*.d.ts"],
      reporter: ["text", "json-summary", "lcov"],
      reportsDirectory: "coverage",
      // 门槛对齐 03-test-matrix.md §7.1 L1：低于阈值时 vitest 退出码非 0，可直接进门禁。
      thresholds: {
        lines: 70,
        functions: 70,
        statements: 70,
        branches: 60,
      },
    },
  },
})