import { describe, expect, it } from "vitest"

import { plainPromptText } from "@/lib/promptText"

describe("plainPromptText", () => {
  it("剥掉 ```text 代码围栏，只留正文", () => {
    expect(plainPromptText("```text\n角色母图，半身正面居中站姿\n```")).toBe(
      "角色母图，半身正面居中站姿",
    )
    expect(plainPromptText("```\n16:9 电影感场景母版\n```")).toBe("16:9 电影感场景母版")
  })

  it("没有围栏时保留原文，去掉孤立围栏行", () => {
    expect(plainPromptText("1:1 纯白背景单色道具")).toBe("1:1 纯白背景单色道具")
    expect(plainPromptText("第一行\n```text\n第二行\n```\n第三行")).toBe("第一行\n第二行\n第三行")
  })

  it("空值与纯围栏不产生伪正文", () => {
    expect(plainPromptText(null)).toBe("")
    expect(plainPromptText("   ")).toBe("")
    expect(plainPromptText("```text\n```")).toBe("")
  })
})
