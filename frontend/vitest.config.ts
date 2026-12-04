import path from "node:path"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vitest/config"

/**
 * 前端单测配置。
 *
 * 纯函数与源码契约测试仍可直接运行；组件测试（Testing Library）跑在 jsdom。
 * ResizeObserver / matchMedia / scrollIntoView 的桩统一放在 `src/test/setup.ts`。
 *
 * 覆盖率口径（A1′ 护栏）：
 * - 采集范围由 lib 目录扩到 src 下全部 ts/tsx，组件 / api / hooks 一并进入度量；
 * - 全局硬阈值移除：扩口径后 aggregate 必然大幅下降，不再用一条全局线阻断，
 *   改为 per-glob 地板（仅 lib 目录保留既有 70/60），整体水位由
 *   `scripts/check-coverage-ratchet.mjs` 对照 `coverage-baseline.json` 只许上升；
 * - `src/main.tsx` 是应用挂载入口（render App + router），无可独立单测的业务分支，排除。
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
      include: ["src/**/*.{ts,tsx}"],
      exclude: [
        "**/*.d.ts",
        "src/api/schema.d.ts",
        "src/components/ui/**",
        "src/__tests__/**",
        "**/*.test.{ts,tsx}",
        "src/test/**",
        "src/main.tsx",
      ],
      clean: true,
      reporter: ["text", "json-summary", "lcov"],
      reportsDirectory: "coverage",
      // per-glob 附加地板：仅纯函数层保留既有 L1 门槛；其余目录由 ratchet 守基线。
      thresholds: {
        "src/lib/**/*.{ts,tsx}": {
          lines: 70,
          functions: 70,
          statements: 70,
          branches: 60,
        },
      },
    },
  },
})
