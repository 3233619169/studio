import { spawnSync } from "node:child_process"
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { dirname, join } from "node:path"
import { afterEach, describe, expect, test } from "vitest"

const SCRIPT = join(process.cwd(), "scripts/check-palette-tokens.mjs")
const workspaces: string[] = []

function createWorkspace() {
  const root = mkdtempSync(join(tmpdir(), "novel-studio-palette-"))
  workspaces.push(root)
  mkdirSync(join(root, "src"), { recursive: true })
  return root
}

function writeSource(root: string, relativePath: string, source: string) {
  const file = join(root, "src", relativePath)
  mkdirSync(dirname(file), { recursive: true })
  writeFileSync(file, source)
}

function check(root: string) {
  return spawnSync(process.execPath, [SCRIPT], { cwd: root, encoding: "utf8" })
}

afterEach(() => {
  for (const workspace of workspaces.splice(0)) {
    rmSync(workspace, { recursive: true, force: true })
  }
})

describe("色板令牌门禁", () => {
  test("语义表面、媒体槽与状态色通过", () => {
    const root = createWorkspace()
    writeSource(
      root,
      "components/assets/AssetCard.tsx",
      'export const Card = () => <div className="bg-card text-foreground border-border bg-stage text-stage-foreground" />',
    )

    const result = check(root)
    expect(result.status).toBe(0)
    expect(result.stdout).toContain("PASS")
  })

  test.each([
    ["Tailwind 色阶", "bg-blue-500"],
    ["任意 Hex", "bg-[#123456]"],
    ["白色透明度", "text-white/70"],
    ["黑色透明度", "border-black/20"],
    ["白色无透明度", "bg-white"],
    ["RGB 透明度", "shadow-[0_1px_0_rgba(255,255,255,0.1)_inset]"],
  ])("拒绝业务组件中的%s", (_label, className) => {
    const root = createWorkspace()
    writeSource(root, "components/assets/AssetCard.tsx", `export const Card = () => <div className="${className}" />`)

    const result = check(root)
    expect(result.status).toBe(1)
    expect(result.stdout).toContain("src/components/assets/AssetCard.tsx:1")
  })

  test("ui 与 ai-elements 的上游源码保持豁免", () => {
    const root = createWorkspace()
    writeSource(root, "components/ui/dialog.tsx", 'export const Overlay = () => <div className="bg-black/65" />')
    writeSource(root, "components/ai-elements/reasoning.tsx", 'export const Text = () => <div className="text-white/80" />')

    expect(check(root).status).toBe(0)
  })

  test("业务色值数据文件单独豁免，不放行其它业务组件", () => {
    const root = createWorkspace()
    writeSource(root, "components/prompts/ColorPaletteSwatch.tsx", 'export const DEFAULT = "#D4AF37"')
    writeSource(root, "components/onboarding/novel/StyleCardGrid.tsx", 'export const FALLBACK = ["#4f6d8f"]')

    expect(check(root).status).toBe(0)

    writeSource(root, "components/assets/AssetCard.tsx", 'export const DEFAULT = "#D4AF37"')
    expect(check(root).status).toBe(1)
  })

  test("媒体遮罩按文件和精确类名豁免", () => {
    const root = createWorkspace()
    writeSource(
      root,
      "components/onboarding/novel/AssetShowcaseCard.tsx",
      'export const Scrim = () => <div className="from-black/70 via-black/25" />',
    )
    writeSource(
      root,
      "components/onboarding/novel/AssetInspectorDetail.tsx",
      'export const Control = () => <span className="bg-black/40 text-white/60" />',
    )

    expect(check(root).status).toBe(0)

    writeSource(root, "components/assets/AssetCard.tsx", 'export const Scrim = () => <div className="from-black/70" />')
    expect(check(root).status).toBe(1)

    writeSource(
      root,
      "components/onboarding/novel/AssetShowcaseCard.tsx",
      'export const Scrim = () => <div className="from-black/80" />',
    )
    const result = check(root)
    expect(result.status).toBe(1)
    expect(result.stdout).toContain("from-black/80")
  })
})
