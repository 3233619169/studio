// @vitest-environment jsdom
import * as React from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThemeProvider } from '@/components/theme-provider'
import { LoginPage } from '@/components/auth/LoginPage'
import { loginRequest } from '@/api/auth'

vi.mock('@/api/auth', () => ({
  loginRequest: vi.fn(),
  AUTH_QUERY_KEY: ['auth', 'me'],
}))

function renderLogin(ui: React.ReactElement) {
  return render(<ThemeProvider>{ui}</ThemeProvider>)
}

describe('LoginPage', () => {
  beforeEach(() => {
    vi.mocked(loginRequest).mockReset()
  })

  it('空表单被 Zod 拦下，不发登录请求', async () => {
    renderLogin(<LoginPage onSuccess={() => {}} />)
    await userEvent.click(screen.getByRole('button', { name: '登录' }))
    expect(await screen.findByText('请输入用户名')).toBeTruthy()
    expect(await screen.findByText('请输入密码')).toBeTruthy()
    expect(loginRequest).not.toHaveBeenCalled()
  })

  it('提交用户名和密码，成功后回调', async () => {
    vi.mocked(loginRequest).mockResolvedValue({ ok: true, auth_enabled: true, user: 'studio' })
    const onSuccess = vi.fn()
    renderLogin(<LoginPage onSuccess={onSuccess} nextPath="/p/demo/novel" />)
    fireEvent.input(screen.getByLabelText('用户名'), { target: { value: 'studio' } })
    fireEvent.input(screen.getByLabelText('密码'), { target: { value: 'correct-horse' } })
    await userEvent.click(screen.getByRole('button', { name: '登录' }))
    await waitFor(() =>
      expect(loginRequest).toHaveBeenCalledWith('studio', 'correct-horse')
    )
    await waitFor(() => expect(onSuccess).toHaveBeenCalled())
  })

  it('登录页可切换昼夜主题', async () => {
    localStorage.setItem("studio-theme", "light")
    renderLogin(<LoginPage onSuccess={() => {}} />)
    await userEvent.click(screen.getByRole("button", { name: "切换主题" }))
    await waitFor(() => expect(document.documentElement).toHaveClass("dark"))
  })
})
