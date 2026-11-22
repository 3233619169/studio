import { FolderOpen, Sparkles } from "lucide-react"

import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuBadge,
  SidebarMenuSub,
  SidebarMenuSubButton,
  SidebarMenuSubItem,
} from "@/components/ui/sidebar"

export type WorkbenchView = "pick" | "novel" | "prompts"

export interface WorkbenchStats {
  episodes: number
  scriptDone: number
  storyboardDone: number
}

export interface WorkbenchSidebarProps {
  view: WorkbenchView
  /** 当前剧目名；首页没有选中剧目时为空 */
  dramaName: string
  /** 是否已经选中一本剧：没选时「原著与分集」不可点 */
  hasDrama: boolean
  /** 剧目页的流程统计；首页为 null，不渲染底部统计 */
  stats: WorkbenchStats | null
  onNavigate: (view: WorkbenchView) => void
}

/**
 * 全局侧栏：首页与剧目页常驻、同一份实现。
 *
 * 遵循行业最佳实践：
 * 「原著与分集」归属于「我的剧目」的二级页面，不再作为一级独立导航。
 * 一级导航仅保留：我的剧目、指令与词典中心。
 * 选中剧目后，在「我的剧目」项下展示二级「原著与分集」入口，且状态完备保留。
 */
export function WorkbenchSidebar({
  view,
  dramaName,
  hasDrama,
  stats,
  onNavigate,
}: WorkbenchSidebarProps) {
  return (
    <Sidebar collapsible="offcanvas">
      <SidebarHeader className="flex h-14 justify-center px-3">
        <span className="text-ui-body min-w-0 truncate font-semibold">
          {dramaName || "短剧工坊"}
        </span>
      </SidebarHeader>

      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupLabel>导航</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={view === "pick"}
                  tooltip="我的剧目"
                  onClick={() => onNavigate("pick")}
                >
                  <FolderOpen />
                  <span className="min-w-0 truncate">我的剧目</span>
                </SidebarMenuButton>
                {hasDrama ? (
                  <SidebarMenuSub>
                    <SidebarMenuSubItem>
                      <SidebarMenuSubButton
                        isActive={view === "novel"}
                        className="cursor-pointer"
                        onClick={() => onNavigate("novel")}
                      >
                        <span className="min-w-0 truncate">
                          {dramaName ? `${dramaName} · 原著与分集` : "原著与分集"}
                        </span>
                      </SidebarMenuSubButton>
                    </SidebarMenuSubItem>
                  </SidebarMenuSub>
                ) : null}
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton
                  isActive={view === "prompts"}
                  tooltip="指令与词典中心"
                  onClick={() => onNavigate("prompts")}
                >
                  <Sparkles />
                  <span className="min-w-0 truncate">指令与词典中心</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>

      <SidebarFooter>
        {view === "novel" && stats ? (
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton className="cursor-default hover:bg-transparent">
                <span className="text-ui-label min-w-0 flex-1 truncate text-muted-foreground">
                  分集
                </span>
                <SidebarMenuBadge>{stats.episodes}</SidebarMenuBadge>
              </SidebarMenuButton>
            </SidebarMenuItem>
            <SidebarMenuItem>
              <SidebarMenuButton className="cursor-default hover:bg-transparent">
                <span className="text-ui-label min-w-0 flex-1 truncate text-muted-foreground">
                  剧本
                </span>
                <SidebarMenuBadge>{`${stats.scriptDone}/${stats.episodes}`}</SidebarMenuBadge>
              </SidebarMenuButton>
            </SidebarMenuItem>
            <SidebarMenuItem>
              <SidebarMenuButton className="cursor-default hover:bg-transparent">
                <span className="text-ui-label min-w-0 flex-1 truncate text-muted-foreground">
                  分镜
                </span>
                <SidebarMenuBadge>{`${stats.storyboardDone}/${stats.episodes}`}</SidebarMenuBadge>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        ) : (
          <div className="text-ui-label min-w-0 truncate px-2 py-1 text-muted-foreground">
            读原著 · 拆分集 · 写剧本 · 理资产 · 出分镜
          </div>
        )}
      </SidebarFooter>
    </Sidebar>
  )
}