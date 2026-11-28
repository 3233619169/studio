import * as React from 'react'
import { z } from 'zod'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { LockKeyhole, LogIn, Moon, Sun } from 'lucide-react'
import { toast } from 'sonner'

import { loginRequest } from '@/api/auth'
import { describeRequestError } from '@/api/http'
import { Button } from '@/components/ui/button'
import { Field, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { Toaster } from '@/components/ui/sonner'
import { useTheme } from '@/components/theme-provider'

const loginSchema = z.object({
  username: z.string().trim().min(1, '请输入用户名'),
  password: z.string().min(1, '请输入密码'),
})
type LoginForm = z.infer<typeof loginSchema>

export interface LoginPageProps {
  onSuccess: () => void
  /** Where the gate found the user; shown so deep links are not surprising. */
  nextPath?: string
}

export const LoginPage: React.FC<LoginPageProps> = ({ onSuccess, nextPath }) => {
  const [submitting, setSubmitting] = React.useState(false)
  const { resolved, toggle } = useTheme()
  const form = useForm<LoginForm>({
    resolver: zodResolver(loginSchema),
    defaultValues: { username: '', password: '' },
  })
  const usernameError = form.formState.errors.username
  const passwordError = form.formState.errors.password

  const handleLogin = form.handleSubmit(async (values) => {
    setSubmitting(true)
    try {
      const result = await loginRequest(values.username.trim(), values.password)
      if (!result.ok) {
        toast.error('登录失败')
        return
      }
      toast.success('已登录')
      onSuccess()
    } catch (error) {
      toast.error(describeRequestError(error))
    } finally {
      setSubmitting(false)
    }
  })

  return (
    <div className="bg-canvas dot-grid relative flex min-h-dvh items-center justify-center overflow-hidden p-6">
      <Toaster position="top-right" closeButton />
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        aria-label="切换主题"
        onClick={toggle}
        className="absolute top-4 right-4"
      >
        {resolved === "dark" ? <Sun className="size-4" /> : <Moon className="size-4" />}
      </Button>
      <div className="border-border bg-card relative w-full max-w-sm rounded-2xl border p-6 shadow-xl">
        <div className="mb-5 flex items-center gap-3">
          <span className="bg-primary/10 text-primary flex size-10 items-center justify-center rounded-xl">
            <LockKeyhole className="size-5" />
          </span>
          <div>
            <h1 className="text-ui-title font-semibold">登录短剧工坊</h1>
            <p className="text-ui-micro text-primary">短剧工业流水线 · Studio</p>
            <p className="text-ui-label text-muted-foreground">
              {nextPath && nextPath !== '/' ? `登录后继续访问 ${nextPath}` : '单用户工作区，请输入口令'}
            </p>
          </div>
        </div>

        <FieldGroup className="gap-3">
          <Field>
            <FieldLabel htmlFor="login-username" className="text-ui-label font-medium">
              用户名
            </FieldLabel>
            <Input
              id="login-username"
              {...form.register('username')}
              autoComplete="username"
              autoFocus
              aria-invalid={usernameError ? true : undefined}
              placeholder="studio"
              className="mt-1"
            />
            {usernameError ? (
              <p className="text-destructive-strong text-ui-label mt-1">{usernameError.message}</p>
            ) : null}
          </Field>
          <Field>
            <FieldLabel htmlFor="login-password" className="text-ui-label font-medium">
              密码
            </FieldLabel>
            <Input
              id="login-password"
              type="password"
              {...form.register('password')}
              autoComplete="current-password"
              aria-invalid={passwordError ? true : undefined}
              placeholder="至少 8 位"
              className="mt-1"
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !submitting) void handleLogin()
              }}
            />
            {passwordError ? (
              <p className="text-destructive-strong text-ui-label mt-1">{passwordError.message}</p>
            ) : null}
          </Field>
        </FieldGroup>

        <Button
          type="button"
          className="mt-5 w-full gap-2"
          disabled={submitting}
          onClick={() => void handleLogin()}
        >
          {submitting ? <Spinner className="size-4" /> : <LogIn className="size-4" />}
          {submitting ? '登录中…' : '登录'}
        </Button>
      </div>
    </div>
  )
}
