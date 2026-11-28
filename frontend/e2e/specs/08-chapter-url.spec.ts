import { expect, test } from '@playwright/test'

test('章节钻取与阶段由 URL 承载：刷新后保持，根路径恢复上次现场', async ({ page }) => {
  await page.goto('/p/e2e/novel/1/script')
  await expect(page).toHaveURL(/\/p\/e2e\/novel\/1\/script(?:\?.*)?$/)
  await expect(page.getByRole('heading', { name: /第 1 章/ }).first()).toBeVisible({ timeout: 20_000 })

  // 刷新不丢现场：URL 即真源
  await page.reload()
  await expect(page).toHaveURL(/\/p\/e2e\/novel\/1\/script(?:\?.*)?$/)
  await expect(page.getByRole('heading', { name: /第 1 章/ }).first()).toBeVisible()

  // 章节列表页已下线：/novel 根路径恢复到该剧上次的 chapter/tab，而不是目录表格
  await page.goto('/p/e2e/novel')
  await expect(page).toHaveURL(/\/p\/e2e\/novel\/1\/script(?:\?.*)?$/)
  await expect(page.getByText('返回章节列表')).toHaveCount(0)
})
