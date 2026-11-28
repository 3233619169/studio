import { expect, test } from '@playwright/test'

test('全局提示词工作台可打开剧目级入口', async ({ page }) => {
  await page.goto('/prompts')
  await expect(page.getByText('指令与词典库').first()).toBeVisible()
  await expect(page.getByText('大模型提示词指令')).toBeVisible()

  await page.goto('/p/e2e/prompts')
  await expect(page).toHaveURL(/\/p\/e2e\/prompts$/)
  await expect(page.getByText('大模型提示词指令')).toBeVisible()
})
