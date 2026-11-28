import * as React from "react"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet"
import { PromptExpandEditorDialog } from "./PromptExpandEditorDialog"
import { PromptInspectorView } from "./PromptInspectorView"
import type { PromptEditorField } from "./PromptEditorCanvas"

export interface PromptStudioOverlaysProps {
  // 未保存切换拦截
  pendingGuardDescription: string | null
  onStay: () => void
  onDiscard: () => void
  onSaveAndSwitch: () => void
  // 全屏专注编辑
  expandField: PromptEditorField | null
  expandInitialValue: string
  onExpandConfirm: (next: string) => void
  onExpandOpenChange: (open: boolean) => void
  // 透视镜
  inspectorOpen: boolean
  onInspectorOpenChange: (open: boolean) => void
  inspectorKey: string
  inspectorProps: {
    projectDir: string
    dramaId?: string
    initialStage: "script" | "assets" | "storyboard"
    initialCard: string
    initialGroup: string
  }
  // 左目录抽屉（<1024px）
  catalogDrawerOpen: boolean
  onCatalogDrawerOpenChange: (open: boolean) => void
  catalogSidebar: React.ReactNode
  // 右沙箱抽屉（<1280px）
  sandboxDrawerOpen: boolean
  onSandboxDrawerOpenChange: (open: boolean) => void
  sandboxDrawer: React.ReactNode
}

/** 指令中心全部弹层：拦截 AlertDialog / 专注编辑 / 透视镜 Dialog / 双抽屉 Sheet */
export function PromptStudioOverlays({
  pendingGuardDescription,
  onStay,
  onDiscard,
  onSaveAndSwitch,
  expandField,
  expandInitialValue,
  onExpandConfirm,
  onExpandOpenChange,
  inspectorOpen,
  onInspectorOpenChange,
  inspectorKey,
  inspectorProps,
  catalogDrawerOpen,
  onCatalogDrawerOpenChange,
  catalogSidebar,
  sandboxDrawerOpen,
  onSandboxDrawerOpenChange,
  sandboxDrawer,
}: PromptStudioOverlaysProps) {
  return (
    <>
      <AlertDialog open={pendingGuardDescription !== null} onOpenChange={(open) => !open && onStay()}>
        <AlertDialogContent className="border-border bg-background rounded-2xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="text-ui-heading">当前有未保存修改</AlertDialogTitle>
            <AlertDialogDescription className="text-ui-label">
              {pendingGuardDescription}将丢失当前草稿。你可以先保存，或放弃修改后继续。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter className="gap-2">
            <AlertDialogCancel className="text-ui-label">留在当前</AlertDialogCancel>
            <Button
              variant="outline"
              onClick={onDiscard}
              className="text-ui-label border-destructive/40 text-destructive-strong hover:bg-destructive/10"
            >
              放弃修改
            </Button>
            <AlertDialogAction
              onClick={(e) => {
                e.preventDefault()
                onSaveAndSwitch()
              }}
              className="bg-cta text-cta-foreground text-ui-label hover:bg-cta-hover font-semibold"
            >
              保存并切换
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <PromptExpandEditorDialog
        open={expandField !== null}
        field={expandField || "user"}
        initialValue={expandInitialValue}
        onConfirm={onExpandConfirm}
        onOpenChange={onExpandOpenChange}
      />

      <Dialog open={inspectorOpen} onOpenChange={onInspectorOpenChange}>
        <DialogContent
          showCloseButton={false}
          className="h-[90vh] w-[calc(100vw-2rem)] max-w-[1440px] gap-0 overflow-hidden rounded-2xl bg-background p-0 sm:max-w-[1440px]"
        >
          <DialogTitle className="sr-only">分镜提示词装配透视镜</DialogTitle>
          <DialogDescription className="sr-only">
            查看装配时序流水线、审计小票与最终真实提交 Payload。
          </DialogDescription>
          <PromptInspectorView key={inspectorKey} {...inspectorProps} onClose={() => onInspectorOpenChange(false)} />
        </DialogContent>
      </Dialog>

      <Sheet open={catalogDrawerOpen} onOpenChange={onCatalogDrawerOpenChange}>
        <SheetContent
          side="left"
          showCloseButton={false}
          className="w-[min(88vw,300px)] gap-0 border-r border-border bg-sidebar p-0 sm:max-w-[300px]"
        >
          <SheetTitle className="sr-only">指令与词典库</SheetTitle>
          <div className="flex min-h-0 flex-1 flex-col">{catalogSidebar}</div>
        </SheetContent>
      </Sheet>

      <Sheet open={sandboxDrawerOpen} onOpenChange={onSandboxDrawerOpenChange}>
        <SheetContent
          side="right"
          showCloseButton={false}
          className="w-[min(92vw,380px)] gap-0 border-l border-border bg-sidebar p-0 sm:max-w-[380px]"
        >
          <SheetTitle className="sr-only">沙箱调试</SheetTitle>
          <div className="flex min-h-0 flex-1 flex-col">{sandboxDrawer}</div>
        </SheetContent>
      </Sheet>
    </>
  )
}
