import { defineConfig, devices } from '@playwright/test'

const API_PORT = 8099
const AUTH_PORT = 8100
const POWERSHELL = process.platform === "win32" ? "powershell" : "pwsh"

/**
 * Two servers on purpose: 8099 runs without auth so the eight product flows
 * start at the pick page; 8100 runs with auth so the login gate is tested
 * against a real signed cookie instead of a mocked 401.
 */
export default defineConfig({
  testDir: './e2e/specs',
  outputDir: '../.tmp/e2e/artifacts',
  timeout: 30_000,
  expect: { timeout: 8_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [
    ['list'],
    ['html', { outputFolder: '../.tmp/e2e/report', open: 'never' }],
  ],
  use: {
    baseURL: `http://127.0.0.1:${API_PORT}`,
    locale: 'zh-CN',
    viewport: { width: 1440, height: 900 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], channel: 'chrome' },
    },
  ],
  webServer: [
    {
      command: `${POWERSHELL} -NoProfile -ExecutionPolicy Bypass -File e2e/start-api.ps1 -Port ${API_PORT}`,
      url: `http://127.0.0.1:${API_PORT}/api/health`,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      stdout: 'pipe',
      stderr: 'pipe',
    },
    {
      command: `${POWERSHELL} -NoProfile -ExecutionPolicy Bypass -File e2e/start-api.ps1 -Port ${AUTH_PORT} -Auth`,
      url: `http://127.0.0.1:${AUTH_PORT}/api/health`,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      stdout: 'pipe',
      stderr: 'pipe',
    },
  ],
})
