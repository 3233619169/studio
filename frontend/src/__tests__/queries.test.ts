import { describe, expect, it } from "vitest"
import { queryClient } from "@/lib/queryClient"

describe("TanStack Query 客户端配置测试", () => {
  it("默认配置满足桌面工坊纪律（5s staleTime, 禁用 windowFocus 自动重试）", () => {
    const defaultQueryOptions = queryClient.getDefaultOptions().queries
    expect(defaultQueryOptions?.staleTime).toBe(5000)
    expect(defaultQueryOptions?.refetchOnWindowFocus).toBe(false)
    expect(defaultQueryOptions?.retry).toBe(1)
  })

  it("Mutation 默认不自动重试，确保动作确定性", () => {
    const defaultMutationOptions = queryClient.getDefaultOptions().mutations
    expect(defaultMutationOptions?.retry).toBe(0)
  })
})
