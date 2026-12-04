import { act, renderHook, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { api } from "@/api/actions"
import { initialFlowState } from "@/lib/novelFlow/shared"
import type { FlowAction, FlowState } from "@/lib/novelFlow/types"
import type { StudioTask } from "@/types"

import { useNovelFlowLedgerPolling } from "@/components/onboarding/novelFlow/useNovelFlowLedgerPolling"
import { useNovelFlowTaskStream } from "@/components/onboarding/novelFlow/useNovelFlowTaskStream"

const { subscribeTaskEvents } = vi.hoisted(() => ({ subscribeTaskEvents: vi.fn() }))
vi.mock("@/api/taskStreamBus", () => ({ subscribeTaskEvents }))

const { connectJobSseMock } = vi.hoisted(() => ({ connectJobSseMock: vi.fn() }))
vi.mock("@/api/streaming", async (orig) => {
  const actual = (await orig()) as Record<string, unknown>
  return { ...actual, connectJobSse: connectJobSseMock }
})

const PROJECT = "/test/proj"

function makeTask(
  meta: Record<string, unknown>,
  overrides: Partial<StudioTask> = {},
): StudioTask {
  return {
    id: "job-x",
    kind: "llm",
    kind_label: "",
    title: "",
    detail: "",
    model: "",
    status: "running",
    status_label: "",
    progress: 0,
    done: 0,
    total: 1,
    note: "",
    error: "",
    elapsed: 0,
    started_at: 0,
    updated_at: 0,
    finished_at: null,
    meta,
    ...overrides,
  } as StudioTask
}

const connections: Array<{
  onEvent: (event: string, data: Record<string, unknown>) => void
  signal: AbortSignal
}> = []

beforeEach(() => {
  vi.clearAllMocks()
  connections.length = 0
  subscribeTaskEvents.mockReturnValue(() => {})
  connectJobSseMock.mockImplementation((_url, onEvent, opts) => {
    connections.push({ onEvent, signal: (opts?.signal ?? new AbortController().signal) as AbortSignal })
    // 不 resolve：保持附着注册表中的 controller，避免 finally 提前摘除导致卸载 abort 断言落空
    return new Promise(() => {})
  })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function renderLedger(options?: { project?: string }) {
  const dispatch = vi.fn((_action: FlowAction) => {})
  const setNotice = vi.fn()
  const flowRef = { current: initialFlowState as FlowState }
  const utils = renderHook(() =>
    useNovelFlowLedgerPolling({
      project: options?.project ?? PROJECT,
      dispatch,
      flowRef,
      setNotice,
    }),
  )
  return { ...utils, dispatch, setNotice, flowRef }
}

function renderTaskStream(options?: {
  jobs?: StudioTask[]
  loadAssetList?: (...args: unknown[]) => Promise<unknown>
  endStream?: ReturnType<typeof vi.fn>
}) {
  const dispatch = vi.fn()
  const beginStream = vi.fn()
  const endStream = options?.endStream ?? vi.fn()
  const loadAssetList = options?.loadAssetList ?? vi.fn(async () => null)
  const utils = renderHook(() =>
    useNovelFlowTaskStream({
      jobs: options?.jobs ?? [],
      dispatch: dispatch as never,
      beginStream: beginStream as never,
      endStream: endStream as never,
      loadAssetList: loadAssetList as never,
    }),
  )
  return { ...utils, dispatch, beginStream, endStream, loadAssetList }
}

describe("useNovelFlowLedgerPolling", () => {
  it("挂载有剧目时首轮拉取台账，并订阅全局任务总线", async () => {
    const getTasks = vi.spyOn(api, "getTasksForProject").mockResolvedValue({ ok: true, tasks: [] } as never)
    const { result } = renderLedger()

    await waitFor(() => expect(getTasks).toHaveBeenCalledWith(PROJECT))
    expect(subscribeTaskEvents).toHaveBeenCalledWith(
      expect.objectContaining({ project: PROJECT }),
    )
    expect(result.current.backgroundStoryboard).toEqual({})
    expect(result.current.liveJobs).toEqual([])
  })

  it("30s 低频对账在间隔到期后再拉一次台账", async () => {
    vi.useFakeTimers()
    const getTasks = vi.spyOn(api, "getTasksForProject").mockResolvedValue({ ok: true, tasks: [] } as never)
    renderLedger()

    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    const callsAfterMount = getTasks.mock.calls.length

    await act(async () => { await vi.advanceTimersByTimeAsync(30_000) })
    expect(getTasks.mock.calls.length).toBeGreaterThan(callsAfterMount)
  })

  it("卸载后退订总线、释放定时器，不再发起台账请求", async () => {
    const unsubscribe = vi.fn()
    subscribeTaskEvents.mockReturnValue(unsubscribe)
    const getTasks = vi.spyOn(api, "getTasksForProject").mockResolvedValue({ ok: true, tasks: [] } as never)
    const { unmount } = renderLedger()

    await act(async () => { await Promise.resolve() })
    getTasks.mockClear()
    unmount()

    expect(unsubscribe).toHaveBeenCalled()
    await act(async () => { await Promise.resolve() })
    expect(getTasks).not.toHaveBeenCalled()
  })

  it("无剧目时不拉台账、不订阅总线、不挂轮询", async () => {
    const getTasks = vi.spyOn(api, "getTasksForProject").mockResolvedValue({ ok: true, tasks: [] } as never)
    renderLedger({ project: "" })

    await act(async () => { await Promise.resolve() })
    expect(getTasks).not.toHaveBeenCalled()
    expect(subscribeTaskEvents).not.toHaveBeenCalled()
  })

  it("总线 snapshot / task_update 经 300ms 防抖后触发一次台账刷新", async () => {
    vi.useFakeTimers()
    const getTasks = vi.spyOn(api, "getTasksForProject").mockResolvedValue({ ok: true, tasks: [] } as never)
    let listener: { onSnapshot?: (data: Record<string, unknown>) => void; onUpdate?: (data: Record<string, unknown>) => void } = {}
    subscribeTaskEvents.mockImplementation((opts) => {
      listener = opts
      return () => {}
    })
    renderLedger()

    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    getTasks.mockClear()

    listener.onSnapshot?.({})
    listener.onUpdate?.({})
    await act(async () => { await vi.advanceTimersByTimeAsync(300) })
    expect(getTasks).toHaveBeenCalled()
  })

  it("章节没有可停止任务时只提示，不调取消接口", async () => {
    vi.spyOn(api, "getTasksForProject").mockResolvedValue({ ok: true, tasks: [] } as never)
    const cancelTask = vi.spyOn(api, "cancelTask").mockResolvedValue({} as never)
    const cancelLlm = vi.spyOn(api, "cancelLLMRequest").mockResolvedValue({} as never)
    const { result, setNotice } = renderLedger()

    await act(async () => { await result.current.stopBackgroundStoryboard(7) })
    expect(setNotice).toHaveBeenCalled()
    expect(cancelTask).not.toHaveBeenCalled()
    expect(cancelLlm).not.toHaveBeenCalled()
  })

  it("停止后台分镜优先按台账 jobId 调 cancelTask", async () => {
    const task = makeTask({ stage: "storyboard", ep: 3, project: PROJECT }, { id: "job-3" })
    vi.spyOn(api, "getTasksForProject").mockResolvedValue({ ok: true, tasks: [task] } as never)
    const cancelTask = vi.spyOn(api, "cancelTask").mockResolvedValue({} as never)
    const { result } = renderLedger()

    await waitFor(() => expect(result.current.backgroundStoryboard).toEqual({ 3: true }))
    await act(async () => { await result.current.stopBackgroundStoryboard(3) })
    expect(cancelTask).toHaveBeenCalledWith("job-3")
  })

  it("没有 jobId 时退回 cancelLLMRequest", async () => {
    const task = makeTask(
      { stage: "storyboard", ep: 4, project: PROJECT, request_id: "req-4" },
      { id: "" },
    )
    vi.spyOn(api, "getTasksForProject").mockResolvedValue({ ok: true, tasks: [task] } as never)
    const cancelLlm = vi.spyOn(api, "cancelLLMRequest").mockResolvedValue({} as never)
    const { result } = renderLedger()

    await waitFor(() => expect(result.current.backgroundStoryboard).toEqual({ 4: true }))
    await act(async () => { await result.current.stopBackgroundStoryboard(4) })
    expect(cancelLlm).toHaveBeenCalledWith("req-4", PROJECT)
  })

  it("有章结束时重读 hub-data 并 dispatch 恢复动作", async () => {
    const running = makeTask({ stage: "storyboard", ep: 3, project: PROJECT }, { id: "job-3" })
    let taskCalls = 0
    vi.spyOn(api, "getTasksForProject").mockImplementation(async () => {
      taskCalls += 1
      // 挂载 effect 与挂载即触发的首轮轮询都先看到运行中任务，手动刷新时才看到结束
      return { ok: true, tasks: taskCalls <= 2 ? [running] : [] } as never
    })
    const getHub = vi.spyOn(api, "getDramaHubData").mockResolvedValue({ chapter_matrix: [], storyboard_shots: {} } as never)
    const { result, dispatch } = renderLedger()

    await waitFor(() => expect(taskCalls).toBeGreaterThanOrEqual(1))
    await act(async () => { await result.current.refreshLedgerSnapshot() })

    await waitFor(() => expect(getHub).toHaveBeenCalledWith(PROJECT))
    expect(dispatch).toHaveBeenCalledWith(expect.objectContaining({ type: "episodes_restored" }))
  })

  it("台账读取失败时保持上一份快照，不向外抛错", async () => {
    vi.spyOn(api, "getTasksForProject").mockRejectedValue(new Error("network"))
    const { result } = renderLedger()

    await act(async () => {
      await expect(result.current.refreshLedgerSnapshot()).resolves.toBeUndefined()
    })
    expect(result.current.backgroundStoryboard).toEqual({})
  })
})

describe("useNovelFlowTaskStream", () => {
  const assetJob = makeTask({ stage: "assets", ep: 3, project: PROJECT }, { id: "asset-1" })

  it("挂载时为可附着资产任务建立一条观察连接", async () => {
    renderTaskStream({ jobs: [assetJob] })

    await waitFor(() => expect(connectJobSseMock).toHaveBeenCalledTimes(1))
    expect(connectJobSseMock.mock.calls[0][0]).toContain("/api/tasks/asset-1/events")
  })

  it("jobs 数组换身份不会重复订阅同一任务", async () => {
    const { rerender } = renderTaskStream({ jobs: [assetJob] })
    await waitFor(() => expect(connectJobSseMock).toHaveBeenCalledTimes(1))

    rerender(() =>
      useNovelFlowTaskStream({
        jobs: [{ ...assetJob }],
        dispatch: vi.fn(),
        beginStream: vi.fn(),
        endStream: vi.fn(),
        loadAssetList: vi.fn(async () => null),
      }),
    )
    expect(connectJobSseMock).toHaveBeenCalledTimes(1)
  })

  it("资产进度帧：置运行章、beginStream、转发资产事件", async () => {
    const { result, dispatch, beginStream } = renderTaskStream({ jobs: [assetJob] })
    await waitFor(() => expect(connections).toHaveLength(1))

    await act(async () => { connections[0].onEvent("progress", { ep: 3, note: "x" }) })
    expect(result.current.assetRunningEp).toBe(3)
    expect(beginStream).toHaveBeenCalled()
    expect(dispatch).toHaveBeenCalledWith(expect.objectContaining({ type: "asset_event" }))
  })

  it("终态帧：释放附着、endStream、静默重读清单", async () => {
    const endStream = vi.fn()
    const loadAssetList = vi.fn(async () => null)
    const { result } = renderTaskStream({ jobs: [assetJob], loadAssetList, endStream })
    await waitFor(() => expect(connections).toHaveLength(1))

    await act(async () => { connections[0].onEvent("done", { ep: 3 }) })
    expect(result.current.assetRunningEp).toBeNull()
    expect(endStream).toHaveBeenCalled()
    expect(loadAssetList).toHaveBeenCalledWith(3, true)
  })

  it("卸载时 abort 全部观察连接", async () => {
    const { unmount } = renderTaskStream({ jobs: [assetJob] })
    await waitFor(() => expect(connections).toHaveLength(1))

    unmount()
    expect(connections[0].signal.aborted).toBe(true)
  })

  it("没有可附着任务时不建立连接", () => {
    renderTaskStream({ jobs: [] })
    expect(connectJobSseMock).not.toHaveBeenCalled()
  })
})
