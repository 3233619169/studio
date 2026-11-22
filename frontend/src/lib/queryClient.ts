import { QueryClient } from "@tanstack/react-query"

/**
 * 全局 TanStack Query 客户端实例。
 * 针对桌面端工坊场景优化：
 * - 默认 5 秒内数据视为新鲜（避免组件重复挂载时的重复请求）
 * - 关闭窗口聚焦时自动重新获取（避免用户切回窗口时造成界面闪烁）
 * - 失败默认重试 1 次
 */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5000,
      gcTime: 10 * 60 * 1000,
      refetchOnWindowFocus: false,
      retry: 1,
    },
    mutations: {
      retry: 0,
    },
  },
})
