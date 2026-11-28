import * as React from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useRouterState } from '@tanstack/react-router'

import { AUTH_QUERY_KEY, useAuthMe } from '@/api/auth'
import { LoginPage } from '@/components/auth/LoginPage'

/**
 * Blocks the studio until a valid session exists.
 *
 * `/api/auth/me` is intentionally public: it tells the gate whether auth is
 * enabled at all, so a default local install without auth never shows a login
 * screen. Deep links keep their path; only the outlet is replaced by the form.
 */
export function AuthGate({ children }: { children: React.ReactNode }) {
  const routerState = useRouterState()
  const queryClient = useQueryClient()
  const { data, isLoading, error } = useAuthMe()

  const handleSuccess = React.useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY })
  }, [queryClient])

  if (isLoading) {
    return (
      <div className="text-muted-foreground flex min-h-dvh items-center justify-center text-ui-body">
        正在校验登录状态…
      </div>
    )
  }

  if (error && !data) {
    return (
      <div className="flex min-h-dvh flex-col items-center justify-center gap-2 p-6 text-center">
        <p className="text-ui-title font-semibold">无法连接服务</p>
        <p className="text-ui-label text-muted-foreground max-w-md break-words">
          {error instanceof Error ? error.message : '登录状态读取失败'}
        </p>
      </div>
    )
  }

  const requiresLogin = Boolean(data?.auth_enabled) && !data?.user
  if (requiresLogin) {
    return <LoginPage onSuccess={handleSuccess} nextPath={routerState.location.pathname} />
  }

  return <>{children}</>
}
