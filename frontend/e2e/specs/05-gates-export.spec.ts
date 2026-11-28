import { expect, test } from '@playwright/test'

test('交付区提供下载剪映草稿入口，点击触发打包请求', async ({ page }) => {
  await page.goto('/p/e2e/novel')
  await page.getByRole('button', { name: /3 分镜/ }).click()

  // 打桩打包请求：e2e 只验证入口可用，不真实执行剪映草稿打包
  const downloadResponse = page.waitForResponse(
    (resp) =>
      resp.url().includes('/api/export/jianying/download') && resp.request().method() === 'POST',
  )
  await page.route(/\/api\/export\/jianying\/download/, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/zip',
      body: Buffer.from('PK\x03\x04', 'binary'),
    }),
  )

  const deliverButton = page.getByRole('button', { name: '导出成片', exact: true }).first()
  await expect(deliverButton).toBeVisible()
  await deliverButton.click()

  const downloadButton = page.getByRole('button', { name: '下载剪映草稿' }).first()
  await expect(downloadButton).toBeVisible()
  await expect(downloadButton).toBeEnabled()

  await downloadButton.click()
  const response = await downloadResponse
  expect(response.status()).toBe(200)
  const payload = response.request().postDataJSON()
  expect(payload.project).toMatch(/projects[\\/]e2e$/)

  // 打包请求成功收尾后按钮恢复，页面未进入错误状态
  await expect(downloadButton).toBeVisible()
  await expect(downloadButton).toBeEnabled()
})
