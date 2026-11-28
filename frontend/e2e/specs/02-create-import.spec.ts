import path from 'node:path'
import { expect, test } from '@playwright/test'

const novelFixture = path.join(process.cwd(), 'e2e', 'fixtures', 'novel.txt')

test('新建剧目并导入原著，章节目录立即可见', async ({ page }) => {
  const name = `e2e-${Date.now()}`
  await page.goto('/')
  await page.getByRole('button', { name: '新增剧目' }).first().click()
  await page.getByLabel(/剧目名称/).fill(name)
  await page.getByRole('button', { name: '创建剧目' }).click()

  await expect(page).toHaveURL(new RegExp(`/p/${name}/novel/1/script(?:\\?.*)?$`))
  await expect(page.locator("header").getByText(name).first()).toBeAttached()

  const chooserPromise = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: '选择小说文件' }).click()
  const chooser = await chooserPromise
  await chooser.setFiles(novelFixture)
  await expect(page.getByRole('heading', { name: '第 1 章 · 雪夜归人' }).last()).toBeVisible({ timeout: 20_000 })
  await expect(page.getByText('山外有山').first()).toBeVisible()
  await expect(page.getByText('共 3 章').first()).toBeVisible()
})

