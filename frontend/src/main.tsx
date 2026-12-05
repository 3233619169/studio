import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { toast } from "@/components/ui/sonner"
import { QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from '@tanstack/react-router'
import '@fontsource-variable/inter'
import './index.css'
import { router } from './router'
import { ErrorBoundary } from './components/ErrorBoundary'
import { ThemeProvider } from './components/theme-provider'
import { describeRequestError, isAbortError } from './api/http'
import { queryClient } from './lib/queryClient'

// 请求失败统一抛出后，漏写 catch 的调用点不能静默死在控制台里
let lastRejectionNotice = ''
window.addEventListener('unhandledrejection', (event) => {
  if (isAbortError(event.reason)) return
  const message = describeRequestError(event.reason)
  if (message === lastRejectionNotice) return
  lastRejectionNotice = message
  toast.error(message)
  event.preventDefault()
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <ErrorBoundary>
          <RouterProvider router={router} />
        </ErrorBoundary>
      </ThemeProvider>
    </QueryClientProvider>
  </StrictMode>,
)
