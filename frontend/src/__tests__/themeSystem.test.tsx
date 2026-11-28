import { readFileSync } from "node:fs"
import { join } from "node:path"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, test } from "vitest"

import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { ThemeProvider, useTheme } from "@/components/theme-provider"

function ThemeHarness() {
  const { toggle } = useTheme()
  return (
    <Dialog open>
      <DialogContent>
        <DialogTitle>系统弹窗</DialogTitle>
        <DialogDescription>弹窗继承根节点主题</DialogDescription>
        <button type="button" onClick={toggle}>切换主题</button>
      </DialogContent>
    </Dialog>
  )
}

beforeEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove("dark")
  document.documentElement.style.colorScheme = ""
})

describe("系统主题与 Dialog", () => {
  test("Portal 弹窗不锁暗色，随根节点主题切换", async () => {
    localStorage.setItem("studio-theme", "dark")
    render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>,
    )

    const dialog = screen.getByRole("dialog")
    expect(dialog).toHaveClass("bg-card", "text-card-foreground")
    expect(dialog.className).not.toMatch(/asset-studio|surface/)
    await waitFor(() => expect(document.documentElement).toHaveClass("dark"))

    fireEvent.click(screen.getByRole("button", { name: "切换主题" }))
    await waitFor(() => expect(document.documentElement).not.toHaveClass("dark"))
    expect(document.documentElement.style.colorScheme).toBe("light")
    expect(screen.getByRole("dialog")).toBe(dialog)

    fireEvent.click(screen.getByRole("button", { name: "切换主题" }))
    await waitFor(() => expect(document.documentElement).toHaveClass("dark"))
    expect(document.documentElement.style.colorScheme).toBe("dark")
  })

  test("system 偏好使用浅色时根节点与弹窗均不强制暗色", async () => {
    localStorage.setItem("studio-theme", "system")
    render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>,
    )

    await waitFor(() => expect(document.documentElement.style.colorScheme).toBe("light"))
    expect(document.documentElement).not.toHaveClass("dark")
    expect(screen.getByRole("dialog")).toHaveClass("bg-card")
  })

  test("表面令牌只在根主题定义，不再有资产局部暗色作用域", () => {
    const css = readFileSync(join(process.cwd(), "src/index.css"), "utf8")

    expect(css).toContain(":root {")
    expect(css).toContain(".dark {")
    expect(css).toContain("--card-elevated:")
    expect(css).toContain("--color-card-elevated: var(--card-elevated)")
    expect(css).not.toContain(".asset-studio")
  })
})
