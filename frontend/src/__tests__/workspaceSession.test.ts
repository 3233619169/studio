import { beforeEach, describe, expect, it } from "vitest"

import {
  clearWorkspaceState,
  readWorkspaceState,
  writeWorkspaceState,
} from "@/lib/workspaceSession"

describe("workspaceSession", () => {
  beforeEach(() => sessionStorage.clear())

  it("按剧目隔离读写工作区快照", () => {
    writeWorkspaceState("projects/drama-a", "promptTab", "assets")
    writeWorkspaceState("projects/drama-b", "promptTab", "storyboard")

    expect(readWorkspaceState("projects/drama-a", "promptTab", "all")).toBe("assets")
    expect(readWorkspaceState("projects/drama-b", "promptTab", "all")).toBe("storyboard")
    expect(readWorkspaceState("projects/drama-c", "promptTab", "all")).toBe("all")
  })

  it("损坏的 JSON 回退默认值，不把页面打崩", () => {
    sessionStorage.setItem("studio:workspace:drama:promptTab", "{not-json")
    expect(readWorkspaceState("drama", "promptTab", "all")).toBe("all")
  })

  it("清理只影响指定剧目", () => {
    writeWorkspaceState("drama-a", "promptTab", "style")
    writeWorkspaceState("drama-a", "search", "叶飞")
    writeWorkspaceState("drama-b", "promptTab", "assets")

    clearWorkspaceState("drama-a")

    expect(readWorkspaceState("drama-a", "promptTab", "all")).toBe("all")
    expect(readWorkspaceState("drama-a", "search", "")).toBe("")
    expect(readWorkspaceState("drama-b", "promptTab", "all")).toBe("assets")
  })
})
