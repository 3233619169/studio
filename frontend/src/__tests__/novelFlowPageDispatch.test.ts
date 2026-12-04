/**
 * NovelFlowPage 视图状态契约（A1′ 用例 c）。
 *
 * 页面层只渲染 FlowState，所有事件经 reduceFlow 归并。这里按「dispatch 序列 →
 * 视图可读状态」断言：阶段标签、章节书写状态、请求状态条文案/语气，
 * 与页面派生按钮可用性所读的选择器保持一致。
 *
 * 说明：NovelFlowPage 本体 3,167 行，依赖路由 / 资产画廊 / 多个流式 hook，
 * jsdom 内无法在不铺设全套上下文的情况下稳定渲染；按 A1′ 预案降级为
 * reducer + 视图映射的直接断言（导出面允许：reduceFlow / initialFlowState /
 * requestStatusText / requestStatusTone 均为纯导出）。
 */
import { describe, expect, it } from "vitest"

import {
  FLOW_SKILLS,
  initialFlowState,
  reduceFlow,
  requestStatusText,
  requestStatusTone,
  type FlowAction,
  type FlowState,
} from "@/lib/novelFlow"

function run(actions: FlowAction[], base: FlowState = initialFlowState): FlowState {
  return actions.reduce<FlowState>((state, action) => reduceFlow(state, action), base)
}

describe("成功链路：规划 → 写第一章 → 完成等待确认", () => {
  it("阶段、章节书写状态、字数与请求状态条随 dispatch 收敛到完成态", () => {
    let state = run([
      { type: "start", step: "write_script" },
      { type: "script_event", event: "request_started", data: {} },
      { type: "say", skill: FLOW_SKILLS.writer_script, text: "第一章开始撰写" },
      { type: "episode_started", chapter: 1 },
      { type: "script_delta", chars: 120 },
      // 非正数 delta 必须被忽略，不得污染字数
      { type: "script_delta", chars: -5 },
      { type: "episode_done", chapter: 1 },
      { type: "script_event", event: "request_finished", data: { ok: true, elapsed_ms: 3200 } },
      { type: "finished" },
    ])

    expect(state.phase).toBe("awaiting_confirm")
    expect(state.step).toBe("write_script")
    expect(state.messages).toHaveLength(1)
    expect(state.messages[0]?.skill.id).toBe("writer")
    expect(state.messages[0]?.text).toBe("第一章开始撰写")
    expect(state.scriptChars).toBe(120)
    expect(state.scriptStatus[1]).toBe("done")
    // 完成态不残留任何 running 章节
    expect(Object.values(state.scriptStatus)).not.toContain("running")

    expect(state.request.status).toBe("done")
    expect(requestStatusTone(state.request)).toBe("success")
    expect(requestStatusText(state.request)).toContain("本轮完成")
  })
})

describe("失败链路：章节进行中整链失败", () => {
  it("落到 failed 态，错误文案可见，请求条为 error 语气，running 章节被收回", () => {
    const state = run([
      { type: "start", step: "plan_chapters" },
      { type: "script_event", event: "request_started", data: {} },
      { type: "episode_started", chapter: 2 },
      { type: "failed", message: "余额不足，无法继续" },
    ])

    expect(state.phase).toBe("failed")
    expect(state.error).toBe("余额不足，无法继续")
    expect(state.request.status).toBe("failed")
    expect(requestStatusTone(state.request)).toBe("error")
    // 链级失败收回进行中标记：不能让第 2 章永远挂「正在生成」
    expect(state.scriptStatus[2]).toBeUndefined()
  })
})

describe("链外一步失败：不改整链阶段，只落请求失败态", () => {
  it("request_failed 保持 phase=running，请求条展示后端 detail", () => {
    const state = run([
      { type: "start", step: "write_script" },
      { type: "request_failed", detail: "资产清单没返回，稍后重试" },
    ])

    expect(state.phase).toBe("running")
    expect(state.request.status).toBe("failed")
    expect(state.request.detail).toBe("资产清单没返回，稍后重试")
    expect(requestStatusTone(state.request)).toBe("error")
    expect(requestStatusText(state.request)).toBe("资产清单没返回，稍后重试")
  })
})
