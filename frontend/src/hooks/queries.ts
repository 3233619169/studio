import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api } from "@/api/client"
import { requestJson } from "@/api/http"
import type { DramaInfo, PipelineManifest } from "@/types"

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
 * 剧目列表 Query Hook
 */
export function useDramasQuery(options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["dramas"],
    queryFn: async ({ signal }) => {
      const res = await api.getDramas(signal)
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
      const data = await api.getManifest(activePath, 1, 1)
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
      const sp = new URLSearchParams()
      if (params?.project) sp.set("project", params.project)
      if (typeof params?.ep === "number") sp.set("ep", String(params.ep))
      if (params?.type) sp.set("type", params.type)
      if (params?.status) sp.set("status", params.status)
      const url = `/api/tasks?${sp.toString()}`
      return requestJson<TasksListResponse>(url, { signal })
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
      return requestJson<TaskDetailResponse>(`/api/tasks/${jobId}`, { signal })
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
      return requestJson<{ ok: boolean; cancelled: boolean; message: string }>(
        `/api/tasks/${jobId}/cancel`,
        { method: "POST" }
      )
    },
    onSuccess: (_, jobId) => {
      queryClient.invalidateQueries({ queryKey: ["tasks"] })
      queryClient.invalidateQueries({ queryKey: ["task", jobId] })
    },
  })
}
