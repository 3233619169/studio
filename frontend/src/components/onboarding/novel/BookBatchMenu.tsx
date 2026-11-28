import { BookOpenCheck, ChevronDown, FileInput, RefreshCcw, Square, Upload, Waypoints } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

export interface BookBatchMenuProps {
  chapterCount: number
  pendingCount: number
  busy: boolean
  running: boolean
  writeBlockedReason: string | null
  canRedoAll: boolean
  canRewriteAll: boolean
  onImport: () => void
  onPlan?: () => void
  onWrite: () => void
  onStop: () => void
  onExternal: () => void
  onReplan: () => void
  onRewrite: () => void
}

export function BookBatchMenu({
  chapterCount,
  pendingCount,
  busy,
  running,
  writeBlockedReason,
  canRedoAll,
  canRewriteAll,
  onImport,
  onPlan,
  onWrite,
  onStop,
  onExternal,
  onReplan,
  onRewrite,
}: BookBatchMenuProps) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="sm" className="h-7 w-full justify-between px-2">
          <span className="flex min-w-0 items-center gap-1.5">
            <BookOpenCheck className="size-3.5 shrink-0" />
            <span className="truncate">全书批处理</span>
          </span>
          <ChevronDown className="size-3 shrink-0 opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" side="bottom" className="w-64">
        <DropdownMenuLabel className="text-ui-micro text-muted-foreground">
          {`${chapterCount} 章 · ${pendingCount} 章待写`}
        </DropdownMenuLabel>
        <DropdownMenuItem onSelect={onImport} disabled={running || busy}>
          <Upload />
          导入 / 追加小说
        </DropdownMenuItem>
        {chapterCount === 0 && onPlan ? (
          <DropdownMenuItem onSelect={onPlan} disabled={busy}>
            <RefreshCcw />
            按章生成
          </DropdownMenuItem>
        ) : null}
        {running ? (
          <DropdownMenuItem onSelect={onStop}>
            <Square />
            停止连写
          </DropdownMenuItem>
        ) : (
          <DropdownMenuItem
            onSelect={onWrite}
            disabled={busy || pendingCount === 0 || writeBlockedReason !== null}
            title={writeBlockedReason ?? undefined}
          >
            <FileInput />
            {`批量写剧本（${pendingCount} 章待写）`}
          </DropdownMenuItem>
        )}
        <DropdownMenuItem onSelect={onExternal} disabled={busy}>
          <Waypoints />
          外部模型导出 / 回填
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={onRewrite}
          disabled={!canRewriteAll || busy}
          title={writeBlockedReason ?? undefined}
        >
          <FileInput />
          重写剧本（保留章节计划）
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={onReplan} disabled={!canRedoAll || busy} className="text-destructive focus:text-destructive">
          <RefreshCcw />
          重新生成（会作废全部剧本）
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
