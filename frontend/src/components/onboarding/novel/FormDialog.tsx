import * as React from "react"

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

export interface FormDialogProps {
  open: boolean
  /** 受控关闭回调；VideoBatchDialog 等执行中场景可传 undefined（点击遮罩/Esc 不动作） */
  onOpenChange?: (open: boolean) => void
  /** DialogContent 形态 class：宽度 / 内边距 / 主题差异全部由调用方注入 */
  contentClassName?: string
  /** 标题内容；图标等自定义结构由调用方组装进 ReactNode */
  title: React.ReactNode
  titleClassName?: string
  /** 描述内容；不传则不渲染 DialogDescription */
  description?: React.ReactNode
  descriptionClassName?: string
  /** DialogHeader 外壳 class（传空串表示有外壳、无附加 class）；省略时不渲染外壳，title/description 直排（sr-only 无障碍场景用） */
  headerClassName?: string
  /** 标题与底部动作之间的表单正文 */
  children?: React.ReactNode
  /** DialogFooter 内容；不传则不渲染 footer */
  footer?: React.ReactNode
  footerClassName?: string
}

/**
 * 「标题 + 表单 + 底部动作」弹窗的统一壳。
 * 只收拢 Dialog 三段式结构；宽度、标题图标、footer 按钮组等形态差异
 * 全部由调用方以 className / ReactNode 注入，保证各调用点渲染 DOM 逐字一致。
 */
export function FormDialog({
  open,
  onOpenChange,
  contentClassName,
  title,
  titleClassName,
  description,
  descriptionClassName,
  headerClassName,
  children,
  footer,
  footerClassName,
}: FormDialogProps) {
  const heading = (
    <>
      <DialogTitle className={titleClassName}>{title}</DialogTitle>
      {description ? (
        <DialogDescription className={descriptionClassName}>
          {description}
        </DialogDescription>
      ) : null}
    </>
  )
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={contentClassName}>
        {headerClassName === undefined ? (
          heading
        ) : (
          <DialogHeader className={headerClassName}>{heading}</DialogHeader>
        )}
        {children}
        {footer ? (
          <DialogFooter className={footerClassName}>{footer}</DialogFooter>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}