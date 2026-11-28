import { fireEvent, render, screen } from "@testing-library/react"
import { expect, test, vi } from "vitest"

import { ScriptReader, ScriptSceneNav } from "@/components/onboarding/novel/ScriptReader"

/**
 * 场次锚点契约（方案 P0-6）：
 * 1) 单场章不渲染锚点条（没有导航价值，只占一条高度）；
 * 2) 多场章按场号列出 chip，文案取【场景】后的场景名；
 * 3) 点 chip 滚动到对应 `scene-N` 锚点；
 * 4) 锚点 id 只在 `anchorable` 打开时生成——对照视图两栏同时渲染时不能撞 id。
 */

const SCRIPT = [
  "## 第 2 章 古神塔！古神传承！",
  "",
  "【场景】古神塔底层 · 夜",
  "（碎石从穹顶落下）",
  "叶飞：这就是古神传承？",
  "",
  "【场景】紫竹林 · 清晨",
  "张超：你的剑，慢了。",
].join("\n")

test("单场章不渲染锚点条", () => {
  render(<ScriptSceneNav text={"【场景】紫竹林 · 清晨\n叶飞：走。"} />)
  expect(screen.queryByLabelText("场次锚点")).toBeNull()
})

test("多场章列出场次 chip 并可在点击时滚动到锚点", () => {
  const spy = vi.fn()
  const anchor = document.createElement("div")
  anchor.id = "scene-2"
  anchor.scrollIntoView = spy
  document.body.appendChild(anchor)

  render(<ScriptSceneNav text={SCRIPT} />)
  expect(screen.getByLabelText("场次锚点")).toBeTruthy()
  expect(screen.getByText("场次 2")).toBeTruthy()
  expect(screen.getByText("场1 · 古神塔底层 · 夜")).toBeTruthy()

  fireEvent.click(screen.getByText("场2 · 紫竹林 · 清晨"))
  expect(spy).toHaveBeenCalled()
  anchor.remove()
})

test("anchorable 才挂场景 id，默认不挂（避免对照视图重复 id）", () => {
  const { container, rerender } = render(<ScriptReader text={SCRIPT} />)
  expect(container.querySelector("#scene-1")).toBeNull()

  rerender(<ScriptReader text={SCRIPT} anchorable />)
  expect(container.querySelector("#scene-1")).toBeTruthy()
  expect(container.querySelector("#scene-2")).toBeTruthy()
})

test("activeSceneNo 高亮当前场次胶囊", () => {
  render(<ScriptSceneNav text={SCRIPT} activeSceneNo={2} />)

  const active = screen.getByRole("button", { name: "场2 · 紫竹林 · 清晨" })
  expect(active).toHaveAttribute("aria-pressed", "true")
  expect(active).toHaveAttribute("aria-current", "true")
  expect(active).toHaveClass("border-primary", "bg-primary", "text-primary-foreground")

  const inactive = screen.getByRole("button", { name: "场1 · 古神塔底层 · 夜" })
  expect(inactive).toHaveAttribute("aria-pressed", "false")
  expect(inactive).not.toHaveAttribute("aria-current")
})

test("对照模式点场次回调 onSceneJump，并给出整章比例", () => {
  const onSceneJump = vi.fn()
  render(<ScriptSceneNav text={SCRIPT} activeSceneNo={1} onSceneJump={onSceneJump} />)

  fireEvent.click(screen.getByRole("button", { name: "场2 · 紫竹林 · 清晨" }))
  // 两场章：第 2 场位于整章 100% 处，供左栏原著估算定位
  expect(onSceneJump).toHaveBeenCalledWith(2, 1)
})
