/** Single-user session helpers shared by the auth gate, login page and shell. */
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { studioApi, studioData } from './studioClient'

export type AuthMe = {
  ok: boolean
  auth_enabled: boolean
  user?: string | null
}

export async function fetchAuthMe(): Promise<AuthMe> {
  return studioData<AuthMe>(studioApi.GET('/api/auth/me'), '登录状态读取失败')
}

export async function loginRequest(username: string, password: string): Promise<AuthMe> {
  return studioData<AuthMe>(
    studioApi.POST('/api/auth/login', { body: { username, password } }),
    '登录失败',
  )
}

export async function logoutRequest(): Promise<void> {
  await studioData<{ ok: boolean }>(studioApi.POST('/api/auth/logout'), '退出登录失败')
}

export const AUTH_QUERY_KEY = ['auth', 'me'] as const

export function useAuthMe() {
  return useQuery({
    queryKey: AUTH_QUERY_KEY,
    queryFn: fetchAuthMe,
    staleTime: 60_000,
    retry: false,
  })
}

export function useLogout() {
  const queryClient = useQueryClient()
  return async () => {
    await logoutRequest()
    await queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY })
  }
}
