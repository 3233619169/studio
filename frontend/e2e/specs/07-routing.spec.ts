import { expect, test } from '@playwright/test'

test('深链、旧 query 链接与未知路径都落到正确页面', async ({ page }) => {
  await page.goto('/p/e2e')
  await expect(page).toHaveURL(/\/p\/e2e\/novel\/\d+\/(script|assets|storyboard)(?:\?.*)?$/)
  await expect(page.getByRole('heading', { name: /第 1 章/ }).first()).toBeVisible()

  await page.goto('/?view=prompts')
  await expect(page).toHaveURL(/\/prompts$/)
  await expect(page.getByText('指令与词典库').first()).toBeVisible()

  await page.goto('/not-a-real-path')
  await expect(page).toHaveURL('http://127.0.0.1:8099/')
  await expect(page.getByText('我的剧目').first()).toBeVisible()
})

test('切到指令中心，返回当前章节工作台，页面状态不丢', async ({ page }) => {
  await page.goto('/p/e2e/novel/1/assets')
  await expect(page.getByRole('heading', { name: '章内资产' })).toBeVisible()
  await page.getByRole('button', { name: '指令与词典中心' }).first().click()
  const search = page.getByPlaceholder('搜索指令、降敏规则、词典...')
  await search.fill('叶飞')
  await expect(search).toHaveValue('叶飞')

  await page.getByRole('button', { name: '我的剧目' }).first().click()
  await expect(page).toHaveURL('http://127.0.0.1:8099/p/e2e/novel/1/assets')
  await expect(page.getByRole('heading', { name: '章内资产' })).toBeVisible()

  await page.getByRole('button', { name: '指令与词典中心' }).first().click()
  await expect(page).toHaveURL(/\/p\/e2e\/prompts$/)
  await expect(page.getByPlaceholder('搜索指令、降敏规则、词典...')).toHaveValue('叶飞')
})

test('指令中心往返当前剧目不重挂页面，也不重新请求剧目列表', async ({ page }) => {
  let dramaListRequests = 0
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/api/dramas/list') dramaListRequests += 1
  })

  await page.goto('/p/e2e/novel/1/assets')
  const shellHeader = page.locator('header').first()
  await expect(shellHeader).toBeVisible()
  await shellHeader.evaluate((element) => element.setAttribute('data-persist-probe', 'kept'))
  const requestsAtDrama = dramaListRequests

  await page.getByRole('button', { name: '指令与词典中心' }).first().click()
  await expect(page.getByPlaceholder('搜索指令、降敏规则、词典...')).toBeVisible()
  await page.getByRole('button', { name: '我的剧目' }).first().click()
  await expect(page).toHaveURL('http://127.0.0.1:8099/p/e2e/novel/1/assets')
  await expect(shellHeader).toHaveAttribute('data-persist-probe', 'kept')
  expect(dramaListRequests).toBe(requestsAtDrama)
})

test('超宽屏工作台外壳铺满视口，不再出现两侧黑边', async ({ page }) => {
  await page.setViewportSize({ width: 3840, height: 2160 })
  await page.goto('/p/e2e/novel/1/assets')
  await expect(page.getByRole('heading', { name: '章内资产' })).toBeVisible()

  const bounds = await page.locator('header').evaluate((header) => {
    const rect = header.getBoundingClientRect()
    return { left: rect.left, width: rect.width, viewport: window.innerWidth }
  })
  expect(bounds.left).toBe(10)
  expect(bounds.width).toBe(bounds.viewport - 20)
})
