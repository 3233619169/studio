import React from "react"

import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"

interface ErrorBoundaryState {
  error: Error | null
}

/**
 * 全局渲染错误边界：任何未捕获的渲染异常都落在一张可读的兜底页上，
 * 而不是留下整屏空白。
 */
export class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = { error: null }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error }
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error("[Studio] 渲染异常:", error, info.componentStack)
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children

    return (
      <div className="bg-background flex min-h-dvh items-center justify-center p-6">
        <Card className="w-full max-w-xl">
          <CardHeader>
            <CardTitle>工作台渲染出错</CardTitle>
            <CardDescription>
              前端组件抛出未捕获异常。可以先刷新重试；若持续出现，请把下面的信息反馈给开发者。
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <pre className="text-destructive-strong bg-destructive/10 border-destructive/30 max-h-48 overflow-auto rounded-md border p-3 font-mono text-ui-label whitespace-pre-wrap">
              {error.message}
            </pre>
            <div className="flex gap-2">
              <Button onClick={() => window.location.reload()}>刷新页面</Button>
              <Button
                variant="outline"
                onClick={() => this.setState({ error: null })}
              >
                尝试恢复
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    )
  }
}
