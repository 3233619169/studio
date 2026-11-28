import { beforeAll, describe, expect, it } from "vitest"

/**
 * 工作室入口分流单测。
 *
 * 产品只剩一条路径（我的剧目 → 章节工作台），旧的 mode/stage 家族键全部退场，
 * 被测对象是 App.tsx 里唯一的路由解析函数 `readStudioLocation`。
 *
 * 注意：本文件只判定入口选择，不渲染组件。
 */

type AppModule = typeof import("@/App")

let readStudioLocation: AppModule["readStudioLocation"]

/** App.tsx 在模块顶层读取 `window.location.search`；node 环境没有 window，装最小桩。 */
function installWindowStub(): void {
  const g = globalThis as unknown as { window?: unknown }
  if (g.window) return
  g.window = {
    location: { search: "", pathname: "/", hash: "" },
    history: { replaceState() {}, pushState() {} },
  }
}

function loc(query: string): ReturnType<AppModule["readStudioLocation"]> {
  return readStudioLocation(new URLSearchParams(query))
}

beforeAll(async () => {
  installWindowStub()
  const app = await import("@/App")
  readStudioLocation = app.readStudioLocation
})

describe("readStudioLocation · 唯一入口", () => {
  it("无参数 → 剧目列表", () => {
    expect(loc("")).toEqual({ view: "pick", dramaId: null, chapter: null, tab: null })
  })

  it("view=novel → 章节工作台，并保留剧目 id", () => {
    expect(loc("view=novel&drama=d-1")).toEqual({
      view: "novel",
      dramaId: "d-1",
      chapter: null,
      tab: null,
    })
  })

  it("未知 view 一律回剧目列表", () => {
    expect(loc("view=run").view).toBe("pick")
    expect(loc("view=style").view).toBe("pick")
    expect(loc("view=result").view).toBe("pick")
  })

  it("旧高级模式参数被忽略，不再切走页面", () => {
    expect(loc("mode=advanced&stage=2&chapter=3")).toEqual({
      view: "pick",
      dramaId: null,
      chapter: null,
      tab: null,
    })
    expect(loc("mode=advanced&view=novel&drama=d-1").view).toBe("novel")
  })

  it("旧 run / node / doc / job 参数不影响当前视图", () => {
    expect(loc("view=novel&run=r-1&node=segment&doc=final&job=init").view).toBe("novel")
  })
})