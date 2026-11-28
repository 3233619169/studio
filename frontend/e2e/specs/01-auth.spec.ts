import { expect, test } from '@playwright/test'

const AUTH_BASE = 'http://127.0.0.1:8100'

test.describe('登录门禁', () => {
  test.use({ baseURL: AUTH_BASE })

  test('未登录显示登录页，登录后进入工坊，退出后回到登录页', async ({ page }) => {
    await page.goto('/')
    await expect(page.getByRole('heading', { name: '登录短剧工坊' })).toBeVisible()

    await page.getByLabel('用户名').fill('e2e')
    await page.getByLabel('密码').fill('wrong-password')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await expect(page.getByText('用户名或密码错误')).toBeVisible()

    await page.getByLabel('密码').fill('e2e-password')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await expect(page.getByText('我的剧目').first()).toBeVisible()
    await page.getByRole('button', { name: '更多系统操作' }).click()
    await expect(page.getByRole('menuitem', { name: '退出登录' })).toBeVisible()

    await page.getByRole('menuitem', { name: '退出登录' }).click()
    await expect(page.getByRole('heading', { name: '登录短剧工坊' })).toBeVisible()
  })
})
