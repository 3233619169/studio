import { test } from '@playwright/test'

test('debug row buttons', async ({ page }) => {
  await page.goto('/p/e2e/novel')
  await page.waitForTimeout(4000)
  const info = await page.evaluate(() => {
    const hits = Array.from(document.querySelectorAll('body *')).filter(
      (el) => el.children.length === 0 && el.textContent?.includes('雪夜归人'),
    )
    const leaf = hits[0]
    if (!leaf) return 'NO LEAF'
    let node: Element | null = leaf
    for (let i = 0; i < 8 && node; i++) {
      const btns = node.querySelectorAll('button,a,[role=button]')
      if (btns.length > 0) {
        return Array.from(btns).map((b) => ({
          text: b.textContent?.trim(),
          aria: b.getAttribute('aria-label'),
          title: b.getAttribute('title'),
          tag: b.tagName,
        }))
      }
      node = node.parentElement
    }
    return 'NO BTN'
  })
  console.log('ROWBTN ' + JSON.stringify(info))
})
