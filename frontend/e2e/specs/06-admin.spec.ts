import { expect, test } from '@playwright/test'

test('管理台展示任务台账与图表', async ({ page }) => {
  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: '运行台账' })).toBeVisible()
  await expect(page.getByText('任务分布')).toBeVisible()
  await expect(page.getByText('暂无任务').first()).toBeVisible()
})
