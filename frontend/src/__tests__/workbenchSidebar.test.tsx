import * as React from "react"
import { renderToString } from "react-dom/server"
import { describe, expect, test, vi } from "vitest"

import { SidebarProvider } from "@/components/ui/sidebar"
import { WorkbenchSidebar } from "@/components/onboarding/novel/WorkbenchSidebar"

describe("WorkbenchSidebar · 导航层次结构与二级页面收纳", () => {
  test("无剧目时：仅展示「我的剧目」与「指令与词典中心」一级导航，无独立「原著与分集」一级菜单", () => {
    const html = renderToString(
      <SidebarProvider>
        <WorkbenchSidebar
          view="pick"
          dramaName=""
          hasDrama={false}
          stats={null}
          onNavigate={vi.fn()}
        />
      </SidebarProvider>
    )

    expect(html).toContain("我的剧目")
    expect(html).toContain("指令与词典中心")
    // 没有选剧时，不出现二级原著与分集菜单
    expect(html).not.toContain("原著与分集")
  })

  test("有剧目时：原著与分集作为「我的剧目」的二级菜单展示", () => {
    const html = renderToString(
      <SidebarProvider>
        <WorkbenchSidebar
          view="novel"
          dramaName="霸道总裁爱上我"
          hasDrama={true}
          stats={{ episodes: 10, scriptDone: 5, storyboardDone: 2 }}
          onNavigate={vi.fn()}
        />
      </SidebarProvider>
    )

    expect(html).toContain("我的剧目")
    expect(html).toContain("指令与词典中心")
    // 作为子级展示
    expect(html).toContain("霸道总裁爱上我 · 原著与分集")
    expect(html).toContain("data-slot=\"sidebar-menu-sub\"")
  })

  test("在 novel 视图时展示分集/剧本/分镜工作台统计", () => {
    const html = renderToString(
      <SidebarProvider>
        <WorkbenchSidebar
          view="novel"
          dramaName="霸道总裁爱上我"
          hasDrama={true}
          stats={{ episodes: 10, scriptDone: 5, storyboardDone: 2 }}
          onNavigate={vi.fn()}
        />
      </SidebarProvider>
    )

    expect(html).toContain("分集")
    expect(html).toContain("10")
    expect(html).toContain("剧本")
    expect(html).toContain("5/10")
    expect(html).toContain("分镜")
    expect(html).toContain("2/10")
  })
})
