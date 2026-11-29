import { describe, expect, it } from "vitest"

import { hasServiceRecovered, hasWorkerRestarted, restartWarningOf, workerStateLabel, type ServiceHealthSnapshot } from "@/lib/serviceRestart"

/**
 * 重启判定纯函数单测（plan.md §3.1 T1 验收口径）。
 *
 * hasServiceRecovered 是「重启完成」的唯一判据：误判提前会 reload 丢未保存内容，
 * 误判延后会卡在重启中状态；restartWarningOf 决定确认弹窗是否强警告。
 */

describe("hasServiceRecovered 恢复判定", () => {
  it("健康 + 不在重启中 + 实例标识已变化 → 判定恢复", () => {
    expect(
      hasServiceRecovered("instance-a", {
        ok: true,
        restarting: false,
        instance_id: "instance-b",
      }),
    ).toBe(true)
  })

  it("重启前未拿到旧实例标识 → 健康 + 不在重启中即兜底恢复（既有兜底，不收紧）", () => {
    expect(hasServiceRecovered(undefined, { ok: true, restarting: false, instance_id: "instance-b" })).toBe(true)
    // 兜底分支对响应缺 instance_id 的情况同样成立
    expect(hasServiceRecovered(undefined, { ok: true, restarting: false })).toBe(true)
  })

  it("restarting: true → 不判定恢复", () => {
    expect(
      hasServiceRecovered("instance-a", {
        ok: true,
        restarting: true,
        instance_id: "instance-b",
      }),
    ).toBe(false)
  })

  it("ok: false → 不判定恢复", () => {
    expect(
      hasServiceRecovered("instance-a", {
        ok: false,
        restarting: false,
        instance_id: "instance-b",
      }),
    ).toBe(false)
  })

  it("恢复后再次读到旧实例标识（服务未真正换实例）→ 不判定恢复", () => {
    expect(
      hasServiceRecovered("instance-a", {
        ok: true,
        restarting: false,
        instance_id: "instance-a",
      }),
    ).toBe(false)
  })

  it("ok 字段缺失（undefined）→ 不判定恢复", () => {
    // 契约失败语义：字段缺失按判定式自然处理（undefined === true 不成立）
    const missingOk = { restarting: false, instance_id: "instance-b" } as unknown as ServiceHealthSnapshot
    expect(hasServiceRecovered("instance-a", missingOk)).toBe(false)
  })
})

describe("hasWorkerRestarted 恢复判定", () => {
  it("新 Worker 标识出现且在线 → 判定恢复", () => {
    expect(hasWorkerRestarted(["worker-a"], {
      ok: true,
      worker_online: true,
      worker_ids: ["worker-a", "worker-b"],
    })).toBe(true)
  })

  it("旧心跳仍在但新 Worker 未出现 → 不判定恢复", () => {
    expect(hasWorkerRestarted(["worker-a"], {
      ok: true,
      worker_online: true,
      worker_ids: ["worker-a"],
    })).toBe(false)
  })

  it("离线或缺少在线标识 → 不判定恢复", () => {
    expect(hasWorkerRestarted([], { ok: true, worker_online: false, worker_ids: [] })).toBe(false)
    expect(hasWorkerRestarted([], { ok: true, worker_online: true, worker_ids: [] })).toBe(false)
  })
})

describe("restartWarningOf 任务强警告判定", () => {
  it("running = 0 → idle（无进行中任务，只保留常规提示）", () => {
    expect(restartWarningOf(0)).toBe("idle")
  })

  it("running = 1 及以上 → busy（有进行中任务，弹强警告）", () => {
    expect(restartWarningOf(1)).toBe("busy")
    expect(restartWarningOf(3)).toBe("busy")
  })

  it("负数 → idle", () => {
    expect(restartWarningOf(-1)).toBe("idle")
  })

  it("NaN → idle", () => {
    expect(restartWarningOf(Number.NaN)).toBe("idle")
  })

  it("Infinity → idle", () => {
    expect(restartWarningOf(Number.POSITIVE_INFINITY)).toBe("idle")
    expect(restartWarningOf(Number.NEGATIVE_INFINITY)).toBe("idle")
  })

  it("正的非整数 → 依契约判定式（有限且 > 0）判 busy", () => {
    // 契约行为语义的「其余一切」枚举中列了「非整数」，但可执行判定式为
    // Number.isFinite(x) && x > 0，正非整数（如 2.5）满足判定式；
    // 以判定式为准：> 0 即「有任务在跑」，强警告更安全
    expect(restartWarningOf(2.5)).toBe("busy")
  })
})
describe("hasWorkerRestarted 状态机优先（v2）", () => {
  it("starting/stopping 一律不判定恢复，即使心跳已出现新 id", () => {
    const health = { ok: true, worker_online: true, worker_ids: ["worker-b"], worker_state: "starting" }
    expect(hasWorkerRestarted(["worker-a"], health)).toBe(false)
    expect(hasWorkerRestarted(["worker-a"], { ...health, worker_state: "stopping" })).toBe(false)
    expect(hasWorkerRestarted(["worker-a"], { ...health, worker_state: "failed" })).toBe(false)
  })

  it("running 且出现新 id → 判定恢复", () => {
    expect(
      hasWorkerRestarted(["worker-a"], {
        ok: true,
        worker_online: true,
        worker_ids: ["worker-b"],
        worker_state: "running",
      }),
    ).toBe(true)
  })

  it("external（外部/容器 worker）同样算可用", () => {
    expect(
      hasWorkerRestarted([], { ok: true, worker_online: true, worker_ids: ["worker-a"], worker_state: "external" }),
    ).toBe(true)
  })

  it("缺少 worker_state 时退回 v1 的 id 判据（老后端兼容）", () => {
    expect(hasWorkerRestarted(["worker-a"], { ok: true, worker_online: true, worker_ids: ["worker-b"] })).toBe(true)
  })
})

describe("workerStateLabel 相位文案", () => {
  it("六个相位与未知值都有中文标签", () => {
    expect(workerStateLabel("starting")).toBe("正在启动")
    expect(workerStateLabel("running")).toBe("已就绪")
    expect(workerStateLabel("stopping")).toBe("正在排空任务")
    expect(workerStateLabel("stopped")).toBe("已停止，等待补位")
    expect(workerStateLabel("failed")).toBe("启动失败，正在按退避重试")
    expect(workerStateLabel("external")).toBe("外部 Worker 运行中")
    expect(workerStateLabel(undefined)).toBe("状态未知")
    expect(workerStateLabel("weird")).toBe("状态未知")
  })
})
