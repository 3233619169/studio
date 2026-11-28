import { expect, test } from '@playwright/test'

test('分集计划与剧本正稿可直接打开', async ({ page }) => {
  await page.goto('/p/e2e/novel')
  await expect(page).toHaveURL(/\/p\/e2e\/novel\/\d+\/(script|assets|storyboard)(?:\?.*)?$/)
  await expect(page.getByRole('heading', { name: /第 1 章/ }).first()).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('button', { name: /1 剧本/ })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('heading', { name: /第 1 章/ }).first()).toBeVisible()
  await expect(page.getByText('返回章节列表')).toHaveCount(0)
})
