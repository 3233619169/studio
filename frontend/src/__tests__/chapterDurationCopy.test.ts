import { readFileSync } from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

/**
 * 按章直出文案与时长口径的回归探针（node 环境，零 DOM、零网络）。
 *
 * 冻结契约 `C-FE-UI@1`：
 * 1) 确认弹窗 description 逐字为「按章直出剧本，每章一份。生成完停在结果页，写剧本要单独点。」；
 * 2) 旧的拆集时长口径（「每集约 90 秒（60~180 秒）」「按 60 秒一集」）在页面与数据层零残留
 *    （R6 时长口径简化：目标时长由后端 target_seconds_for(plan, chapter) 决定）；
 * 3) 章节行零残留：旧的独立章节列表（ChapterRows/SectionCard 分支）已下线，
 *    NovelFlowPage 不再引用它们，章内章节导航由 ChapterTablePanel 唯一承接。
 *
 * 能力边界：node 无法挂载 Radix / 触发交互，「浏览器上的实际渲染」归人工验收；
 * 本文件只冻结可由源码字符串判定的口径。
 */

const PAGE_SOURCE = readFileSync(
  path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
  "utf8",
).replace(/\r\n/g, "\n")

const FLOW_SOURCE = readFileSync(
  path.resolve(import.meta.dirname, "../lib/novelFlow.ts"),
  "utf8",
).replace(/\r\n/g, "\n")

// ───────────────── ① 按章直出说明逐字 ─────────────────

describe("① 按章直出的确认弹窗文案", () => {
  const EXPECTED = "按章直出剧本，每章一份。生成完停在结果页，写剧本要单独点。"

  it("确认弹窗 description 逐字为「按章直出剧本，每章一份。…」", () => {
    expect(PAGE_SOURCE).toContain(EXPECTED)
  })

  it("拆集旧口径在页面源码里零残留", () => {
    expect(PAGE_SOURCE).not.toContain("按剧情自然断点自动拆，每集约 90 秒（60~180 秒）。")
    expect(PAGE_SOURCE).not.toContain("每集约 60 秒")
    expect(PAGE_SOURCE).not.toContain("每约 60 秒")
    expect(PAGE_SOURCE).not.toContain("拆分集")
  })

  it("落库文案里不再出现写死的「按 60 秒一集」", () => {
    expect(FLOW_SOURCE).not.toContain("按 60 秒一集")
  })
})

// ───────────────── ② 章节行零残留 ─────────────────

describe("② 章节行零残留（C-FE-UI@1）", () => {
  it("NovelFlowPage 不再引用独立的 ChapterRows / EpisodeRows 组件", () => {
    expect(PAGE_SOURCE).not.toContain('from "@/components/onboarding/novel/ChapterRows"')
    expect(PAGE_SOURCE).not.toContain("./novel/EpisodeRows")
  })
})