import { queryOptions, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api } from "@/api/actions"
import { studioApi, studioData } from "@/api/studioClient"
import type { LlmTraceDetailResponse, LlmTraceListResponse } from "@/api/actions"
import type { ChapterIndexResponse, DramaInfo, PipelineManifest } from "@/types"

export interface TaskRecord {
  id: string
  type: string
  project: string | null
  ep: number | null
  segment_id: number | null
  status: "queued" | "running" | "done" | "failed" | "cancelled"
  progress: number
  message: string | null
  idempotency_key?: string | null
  payload?: Record<string, unknown> | null
  result?: Record<string, unknown> | null
  error?: string | null
  created_at: number
  updated_at: number
}

export interface TasksListResponse {
  ok: boolean
  total: number
  items: TaskRecord[]
  limit: number
  offset: number
}

export interface TaskDetailResponse {
  ok: boolean
  job: TaskRecord
}

/**
 * 章节目录 Query Hook（单一口径）。
 *
 * 服务端已经把「章节 + 状态」聚合好，并带 ETag；这里只负责
 * 请求去重与跨页面缓存：再次进入章节列表直接读缓存，60 秒内不发请求。
 */
export function chapterIndexQueryKey(project: string | null | undefined) {
  return ["chapter-index", project || ""] as const
}

export function chapterIndexQueryOptions(project: string | null | undefined) {
  return queryOptions<ChapterIndexResponse>({
    queryKey: chapterIndexQueryKey(project),
    queryFn: () => api.getChapterIndex(project || undefined),
    staleTime: 60_000,
    gcTime: 30 * 60_000,
  })
}

export function useChapterIndexQuery(project: string | null | undefined) {
  return useQuery({
    ...chapterIndexQueryOptions(project),
    enabled: Boolean(project),
  })
}

/**
 * 剧目列表 Query Hook
 */
export function useDramasQuery(options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["dramas"],
    queryFn: async ({ signal }) => {
      const res = await studioData<{
        ok: boolean
        dramas: DramaInfo[]
        active?: { path?: string } | null
        error?: string
      }>(studioApi.GET("/api/dramas/list", { signal }), "剧目列表读取失败")
      if (!res.ok) {
        throw new Error(String((res as { error?: string })?.error || "剧目列表读取失败"))
      }
      return {
        dramas: (res.dramas || []) as DramaInfo[],
        active: res.active,
      }
    },
    enabled: options?.enabled ?? true,
    staleTime: 10_000,
  })
}

/**
 * 流水线清单 Query Hook（彻底解决竞态与旧剧目残留）
 */
export function useManifestQuery(activePath: string | null) {
  return useQuery({
    queryKey: ["manifest", activePath?.toLowerCase() ?? ""],
    queryFn: async () => {
      if (!activePath) return null
      const data = await studioData<PipelineManifest>(
        studioApi.GET("/api/pipeline/manifest", {
          params: { query: { project: activePath, ep: 1, chapter: 1 } },
        }),
        "流水线清单读取失败"
      )
      if (!data?.ok) {
        throw new Error(String((data as { error?: string })?.error || "流水线清单读取失败"))
      }
      return data as PipelineManifest
    },
    enabled: Boolean(activePath),
    staleTime: 5_000,
  })
}

/**
 * 任务列表 Query Hook
 */
export function useTasksQuery(params?: {
  project?: string
  ep?: number
  type?: string
  status?: string
}) {
  return useQuery({
    queryKey: ["tasks", params],
    queryFn: async ({ signal }) => {
      return studioData<TasksListResponse>(
        studioApi.GET("/api/tasks", {
          params: {
            query: {
              project: params?.project,
              ep: params?.ep,
              type: params?.type,
              status: params?.status,
            },
          },
          signal,
        }),
        "任务列表读取失败"
      )
    },
    staleTime: 2_000,
  })
}

/**
 * 单个任务详情与智能自动轮询 Query Hook
 * 当任务处于 queued 或 running 状态时，自动以 1.5s 间隔轮询，完成后自动停止。
 */
export function useTaskDetailQuery(jobId: string | null, pollInterval = 1500) {
  return useQuery({
    queryKey: ["task", jobId],
    queryFn: async ({ signal }) => {
      if (!jobId) return null
      return studioData<TaskDetailResponse>(
        studioApi.GET("/api/tasks/{job_id}", {
          params: { path: { job_id: jobId } },
          signal,
        }),
        "任务详情读取失败"
      )
    },
    enabled: Boolean(jobId),
    refetchInterval: (query) => {
      const status = query.state.data?.job?.status
      if (status === "queued" || status === "running") {
        return pollInterval
      }
      return false
    },
  })
}

/**
 * 取消任务 Mutation Hook
 */
export function useCancelTaskMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (jobId: string) => {
      return studioData<{ ok: boolean; cancelled: boolean; message: string }>(
        studioApi.POST("/api/tasks/{job_id}/cancel", {
          params: { path: { job_id: jobId } },
        }),
        "取消任务失败"
      )
    },
    onSuccess: (_, jobId) => {
      queryClient.invalidateQueries({ queryKey: ["tasks"] })
      queryClient.invalidateQueries({ queryKey: ["task", jobId] })
    },
  })
}
/**
 * 任务详情「模型调用」留痕列表 Query Hook（C-TRACE-UI@1）。
 * 运行中或含有进行中 trace 时每 2 秒自动轮询，终态后停止轮询。
 */
export function taskLlmTracesQueryKey(jobId: string) {
  return ["task-llm-traces", jobId] as const
}

export function useTaskLlmTracesQuery(jobId: string | null, isRunning: boolean = false) {
  return useQuery({
    queryKey: taskLlmTracesQueryKey(jobId || ""),
    queryFn: ({ signal }) => {
      if (!jobId) throw new Error("缺少任务 ID")
      return api.getTaskLlmTraces(jobId, signal)
    },
    enabled: Boolean(jobId),
    staleTime: isRunning ? 1_000 : 5_000,
    refetchInterval: (query) => {
      if (isRunning) return 2_000
      const hasRunningTrace = query.state.data?.items?.some((it) => it.status === "running")
      return hasRunningTrace ? 2_000 : false
    },
  })
}

/**
 * 单条留痕全文 Query Hook：详情面板打开时按需拉取
 * （完整提示词 / 模型原始返回 / 门禁结果）。
 */
export function llmTraceDetailQueryKey(traceId: string) {
  return ["llm-trace-detail", traceId] as const
}

export function useLlmTraceDetailQuery(traceId: string | null) {
  return useQuery({
    queryKey: llmTraceDetailQueryKey(traceId || ""),
    queryFn: ({ signal }) => {
      if (!traceId) throw new Error("缺少留痕 ID")
      return api.getLlmTraceDetail(traceId, signal)
    },
    enabled: Boolean(traceId),
    // 单条全文较大且完成态不变，读一次缓存 5 分钟
    staleTime: 5 * 60_000,
  })
}
