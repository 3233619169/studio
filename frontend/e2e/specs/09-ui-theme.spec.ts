import { expect, test } from "@playwright/test"

test("统一工作台在昼夜主题下保持外壳，分镜默认故事板", async ({ page }) => {
  await page.goto("/p/e2e/novel/1/script")
  await expect(page.getByText("章节列表")).toBeVisible()
  const headerHeight = await page.locator("header").first().evaluate((element) => element.getBoundingClientRect().height)
  expect(headerHeight).toBe(56)

  await page.getByRole("button", { name: /2 资产/ }).click()
  await expect(page.getByLabel("搜索资产设定")).toBeVisible()
  await expect(page.getByText("章节列表")).toHaveCount(0)
  await expect(page.getByRole("button", { name: "本章状态与工具" })).toHaveCount(0)

  await page.evaluate(() => localStorage.setItem("studio-theme", "light"))
  await page.reload()
  await expect(page.locator("html")).not.toHaveClass(/dark/)
  await expect(page.getByLabel("搜索资产设定")).toBeVisible()
  await expect(page.getByText("正在载入本章资产图库...")).toHaveCount(0)
  await page.screenshot({ path: "../.tmp/e2e/assets-light.png", fullPage: true })

  await page.evaluate(() => localStorage.setItem("studio-theme", "dark"))
  await page.reload()
  await expect(page.locator("html")).toHaveClass(/dark/)
  await expect(page.getByLabel("搜索资产设定")).toBeVisible()
  await expect(page.getByText("正在载入本章资产图库...")).toHaveCount(0)
  await page.screenshot({ path: "../.tmp/e2e/assets-dark.png", fullPage: true })

  await page.getByRole("button", { name: /3 分镜/ }).click()
  await expect(page.getByRole("button", { name: "网格板", exact: true })).toHaveAttribute("aria-pressed", "false")
  await page.getByRole("button", { name: "网格板", exact: true }).click()
  await expect(page.getByRole("button", { name: "网格板", exact: true })).toHaveAttribute("aria-pressed", "true")
  await expect(page.getByText("封面墙")).toBeVisible()
  await page.screenshot({ path: "../.tmp/e2e/storyboard-dark.png", fullPage: true })
})
