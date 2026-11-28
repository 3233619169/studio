import { type ClassValue, clsx } from 'clsx'
import { extendTailwindMerge } from 'tailwind-merge'

/**
 * 自定义字号档（index.css 的 --text-ui-*）必须注册进 font-size 组：
 * 否则 tailwind-merge 把 `text-ui-label` 和 `text-success-strong` 之类的语义色
 * 一起当成 text-color 组合并互相覆盖，业务代码会被迫用 [color:var(--x)] 绕开。
 * 注册后 `text-ui-label text-muted-foreground` 分属字号/颜色两组，可以共存。
 */
const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      'font-size': [{ text: ['ui-display', 'ui-heading', 'ui-title', 'ui-body', 'ui-label', 'ui-micro', '2xs'] }],
    },
  },
})

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}
