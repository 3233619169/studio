import * as React from "react"
import { CircleCheck, Info, LoaderCircle, OctagonX } from "lucide-react"
import { Toaster as Sonner, type ToasterProps } from "sonner"

import { useTheme } from "@/components/theme-provider"

/**
 * shadcn/ui 官方 sonner 包装件：配色与圆角全部走 --popover / --border / --radius 令牌，
 * theme 必须显式下发，否则 sonner 默认 light，深色模式下提示条会是白底。
 *
 * 不注册 warning 图标：项目已删除琥珀色语义，提示只用 success / info / error 三档，
 * 免得后续有人一句 toast.warning 又把橙色三角带回来。
 */
const Toaster = ({ ...props }: ToasterProps) => {
  const { theme = "system" } = useTheme()

  return (
    <Sonner
      theme={theme as ToasterProps["theme"]}
      className="toaster group"
      icons={{
        success: <CircleCheck className="size-4" />,
        info: <Info className="size-4" />,
        error: <OctagonX className="size-4" />,
        loading: <LoaderCircle className="size-4 animate-spin" />,
      }}
      style={
        {
          "--normal-bg": "var(--popover)",
          "--normal-text": "var(--popover-foreground)",
          "--normal-border": "var(--border)",
          "--border-radius": "var(--radius)",
        } as React.CSSProperties
      }
      {...props}
    />
  )
}

export { Toaster }
// 透传同一个 sonner toast 函数对象：测试里的 vi.spyOn(toast, ...) 必须钉在原函数上。
export { toast } from "sonner"
