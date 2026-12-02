import { expect, test } from "@playwright/test"

test("资产大图弹层支持滚轮缩放与稳定拖拽", async ({ page }) => {
  await page.goto("/p/e2e/novel/1/assets")
  await page.getByLabel("搜索资产设定").waitFor()
  const card = page.locator("[data-asset-code]").filter({ has: page.locator("img") }).first()
  await card.click()
  await page.getByRole("button", { name: "放大预览" }).first().click()

  const dialog = page.getByRole("dialog")
  await expect(dialog).toBeVisible()
  const percentage = dialog.locator('[aria-live="polite"]')
  await expect(percentage).toHaveText("100%")
  const box = await dialog.boundingBox()
  expect(box).not.toBeNull()
  await page.mouse.move(box!.x + box!.width / 2, box!.y + 24)
  await page.mouse.wheel(0, -400)
  await expect(percentage).not.toHaveText("100%")
  const afterHeaderWheel = await percentage.textContent()

  const image = dialog.locator("img").first()
  const imageBox = await image.boundingBox()
  expect(imageBox).not.toBeNull()
  await page.mouse.move(imageBox!.x + imageBox!.width / 2, imageBox!.y + imageBox!.height / 2)
  await page.mouse.wheel(0, -250)
  await expect(percentage).not.toHaveText(afterHeaderWheel!)

  await page.getByRole("button", { name: "放大图片", exact: true }).click()
  await page.getByRole("button", { name: "放大图片", exact: true }).click()
  const content = dialog.locator(".react-transform-component")
  const beforeDrag = await content.evaluate((element) => element.style.transform)
  const dragBox = await image.boundingBox()
  expect(dragBox).not.toBeNull()
  await page.mouse.move(dragBox!.x + dragBox!.width / 2, dragBox!.y + dragBox!.height / 2)
  await page.mouse.down()
  for (let step = 1; step <= 12; step += 1) {
    await page.mouse.move(
      dragBox!.x + dragBox!.width / 2 + step * 10,
      dragBox!.y + dragBox!.height / 2 + step * 4,
    )
  }
  await page.mouse.up()
  const afterDrag = await content.evaluate((element) => element.style.transform)
  expect(afterDrag).not.toBe(beforeDrag)
  await page.waitForTimeout(250)
  expect(await content.evaluate((element) => element.style.transform)).toBe(afterDrag)
})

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
