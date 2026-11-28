import * as React from "react"
import { fireEvent, render, screen } from "@testing-library/react"
import { renderToString } from "react-dom/server"
import { describe, expect, test, vi } from "vitest"

import { SidebarProvider } from "@/components/ui/sidebar"
import { WorkbenchSidebar } from "@/components/onboarding/novel/WorkbenchSidebar"

const activeCount = (html: string) => (html.match(/data-active="true"/g) ?? []).length

describe("WorkbenchSidebar · 一级模块与剧目内部路径", () => {
  test("侧栏只有两个一级模块，没有「原著与章节」入口", () => {
    const html = renderToString(
      <SidebarProvider>
        <WorkbenchSidebar view="pick" stats={null} onNavigate={vi.fn()} />
      </SidebarProvider>
    )

    expect(html).toContain("我的剧目")
    expect(html).toContain("指令与词典中心")
    expect(html).not.toContain("原著与章节")
    expect(html).not.toContain("原著与分集")
    expect(html).not.toContain('data-slot="sidebar-menu-sub"')
  })

  test("进入剧目后：侧栏仍不出现章节入口，「我的剧目」承接该模块的高亮", () => {
    const html = renderToString(
      <SidebarProvider>
        <WorkbenchSidebar
          view="novel"
          stats={{ chapters: 10, scriptDone: 5, storyboardDone: 2 }}
          onNavigate={vi.fn()}
        />
      </SidebarProvider>
    )

    expect(html).not.toContain("原著与章节")
    expect(html).not.toContain("原著与分集")
    expect(html).not.toContain('data-slot="sidebar-menu-sub"')
    expect(activeCount(html)).toBe(1)
  })

  test("指令与词典中心是独立的另一模块，进入时只有它高亮", () => {
    const html = renderToString(
      <SidebarProvider>
        <WorkbenchSidebar view="prompts" stats={null} onNavigate={vi.fn()} />
      </SidebarProvider>
    )

    expect(html).toContain("指令与词典中心")
    expect(html).not.toContain("原著与分集")
    expect(activeCount(html)).toBe(1)
  })

  test("在 novel 视图时展示章节/剧本/分镜工作台统计", () => {
    const html = renderToString(
      <SidebarProvider>
        <WorkbenchSidebar
          view="novel"
          stats={{ chapters: 10, scriptDone: 5, storyboardDone: 2 }}
          onNavigate={vi.fn()}
        />
      </SidebarProvider>
    )

    expect(html).toContain("章节")
    expect(html).toContain("10")
    expect(html).toContain("剧本")
    expect(html).toContain("5/10")
    expect(html).toContain("分镜")
    expect(html).toContain("2/10")
  })

  test("图标栏：两个模块入口都能导航，设置与主题动作可选接线", () => {
    const onNavigate = vi.fn()
    const onToggleTheme = vi.fn()
    const onOpenSettings = vi.fn()
    render(
      <SidebarProvider>
        <WorkbenchSidebar
          view="novel"
          stats={null}
          onNavigate={onNavigate}
          themeResolved="dark"
          onToggleTheme={onToggleTheme}
          onOpenSettings={onOpenSettings}
        />
      </SidebarProvider>
    )
    fireEvent.click(screen.getByRole("button", { name: "我的剧目" }))
    fireEvent.click(screen.getByRole("button", { name: "指令与词典中心" }))
    fireEvent.click(screen.getByRole("button", { name: "切换到浅色主题" }))
    fireEvent.click(screen.getByRole("button", { name: "设置" }))
    expect(onNavigate).toHaveBeenCalledWith("pick")
    expect(onNavigate).toHaveBeenCalledWith("prompts")
    expect(onToggleTheme).toHaveBeenCalledTimes(1)
    expect(onOpenSettings).toHaveBeenCalledTimes(1)
  })
})
