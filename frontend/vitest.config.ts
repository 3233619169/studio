import path from "node:path"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vitest/config"

/**
 * 前端单测配置。
 *
 * 纯函数与源码契约测试仍可直接运行；组件测试（Testing Library）跑在 jsdom。
 * ResizeObserver / matchMedia / scrollIntoView 的桩统一放在 `src/test/setup.ts`。
 */
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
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