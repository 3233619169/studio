import type { ReactNode } from "react"
import {
  Clapperboard,
  FolderOpen,
  Moon,
  Settings,
  Sparkles,
  Sun,
} from "lucide-react"

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

export type WorkbenchView = "pick" | "novel" | "prompts"

export interface WorkbenchStats {
  chapters: number
  scriptDone: number
  storyboardDone: number
}

export interface WorkbenchSidebarProps {
  view: WorkbenchView
  /** 剧目页的流程统计；首页为 null */
  stats: WorkbenchStats | null
  onNavigate: (view: WorkbenchView) => void
  /** 可选：图标栏底部动作；单独渲染组件（测试/故事）时不传也能工作 */
  themeResolved?: "light" | "dark"
  onToggleTheme?: () => void
  onOpenSettings?: () => void
}

function RailButton({
  label,
  active = false,
  onClick,
  className,
  children,
}: {
  label: string
  active?: boolean
  onClick?: () => void
  className?: string
  children: ReactNode
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          data-active={active || undefined}
          onClick={onClick}
          className={cn(
            "relative flex cursor-pointer items-center justify-center rounded-xl transition-colors",
            active
              ? "bg-primary text-primary-foreground shadow-sm"
              : "text-muted-foreground hover:bg-accent hover:text-foreground",
            className,
          )}
        >
          {children}
        </button>
      </TooltipTrigger>
      <TooltipContent side="right">{label}</TooltipContent>
    </Tooltip>
  )
}

/**
 * 全局图标栏（演示页 rail）：56px 宽，把一级模块收成图标，
 * 岗位统计交给左侧大纲底部（不再占一整列 16rem）。
 *
 * 章节工作台是剧目内部路径，不是一级模块：进入剧目后由「我的剧目」承接模块高亮，
 * 不再单独放「原著与章节」入口。
 */
export function WorkbenchSidebar({
  view,
  stats,
  onNavigate,
  themeResolved = "light",
  onToggleTheme,
  onOpenSettings,
}: WorkbenchSidebarProps) {
  const inDramaModule = view === "pick" || view === "novel"

  return (
    <nav
      aria-label="主导航"
      className="flex w-16 shrink-0 flex-col items-center gap-2 rounded-2xl bg-background surface-island py-3 px-1.5"
    >
      <div
        className="flex size-10 items-center justify-center rounded-xl border border-border-strong bg-card"
        title="短剧工坊"
      >
        <Clapperboard className="size-4 text-foreground" />
        <span className="sr-only">短剧工坊</span>
      </div>

      <RailButton
        label="我的剧目"
        active={inDramaModule}
        onClick={() => onNavigate("pick")}
        className="h-12 w-12 flex-col gap-1"
      >
        <span className="sr-only">我的剧目</span>
        <FolderOpen className="size-4.5" />
        <span aria-hidden className="text-ui-micro font-medium leading-none">剧目</span>
      </RailButton>
      <RailButton
        label="指令与词典中心"
        active={view === "prompts"}
        onClick={() => onNavigate("prompts")}
        className="h-12 w-12 flex-col gap-1"
      >
        <span className="sr-only">指令与词典中心</span>
        <Sparkles className="size-4.5" />
        <span aria-hidden className="text-ui-micro font-medium leading-none">指令</span>
      </RailButton>

      <div className="mt-auto flex flex-col items-center gap-2">
        {onToggleTheme ? (
          <RailButton
            label={themeResolved === "dark" ? "切换到浅色主题" : "切换到深色主题"}
            onClick={onToggleTheme}
            className="size-11 flex-col gap-0.5"
          >
            {themeResolved === "dark" ? <Sun className="size-4" /> : <Moon className="size-4" />}
            <span aria-hidden className="text-ui-micro font-medium leading-none">主题</span>
          </RailButton>
        ) : null}
        {onOpenSettings ? (
          <RailButton label="设置" onClick={onOpenSettings} className="size-11 flex-col gap-0.5">
            <Settings className="size-4" />
            <span aria-hidden className="text-ui-micro font-medium leading-none">设置</span>
          </RailButton>
        ) : null}
      </div>

      {/* 演示页把岗位统计移到章节列表底部；这里保留一份只读的无障碍摘要 */}
      {view === "novel" && stats ? (
        <div className="sr-only">
          {`章节 ${stats.chapters} 剧本 ${stats.scriptDone}/${stats.chapters} 分镜 ${stats.storyboardDone}/${stats.chapters}`}
        </div>
      ) : null}
    </nav>
  )
}
