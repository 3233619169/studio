import { expect, test } from '@playwright/test'

test('视听分镜可读，出片入口显式暴露', async ({ page }) => {
  await page.goto('/p/e2e/novel')
  await expect(page).toHaveURL(/\/p\/e2e\/novel\/\d+\/(script|assets|storyboard)(?:\?.*)?$/)
  await page.getByRole('button', { name: /3 分镜/ }).click()

  await expect(page.getByRole('button', { name: '网格板', exact: true })).toHaveAttribute('aria-pressed', 'false')
  await page.getByRole('button', { name: '网格板', exact: true }).click()
  await expect(page.getByRole('button', { name: '网格板', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.locator('button.group').first().click()
  await expect(page.getByRole('button', { name: '生成本段视频' })).toBeVisible()
})
