import * as React from "react"
import { Eye, RefreshCw, Settings2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { VIDEO_MODEL_OPTIONS, type VideoModel } from "@/lib/videoModel"

/** 画幅预设：与后端 setProjectFormat 支持的枚举一一对应 */
const RATIO_OPTIONS = [
  { value: "16:9", label: "16:9 横" },
  { value: "9:16", label: "9:16 竖" },
  { value: "4:3", label: "4:3 横" },
  { value: "3:4", label: "3:4 竖" },
  { value: "1:1", label: "1:1 方" },
  { value: "21:9", label: "21:9 宽" },
] as const

const RESOLUTION_OPTIONS = ["480p", "720p", "1080p", "4k"] as const

export interface StoryboardConfigDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 当前出片模型 */
  videoModel: VideoModel
  videoModelLocked: boolean
  videoModelHint: string
  onVideoModelChange?: (value: VideoModel) => void
  /** 项目画幅与分辨率 */
  format: { ratio: string; resolution: string }
  formatSaving: boolean
  onFormatChange: (ratio: string, resolution: string) => void
  /** 分镜正在跑：参数与重规划一并锁死 */
  running: boolean
  /** 已有分镜（段或镜）：决定「重新分镜」入口是否出现 */
  hasStoryboard: boolean
  /** 重新分镜当前不可用（跑批中或本章剧本正在写） */
  regenerateDisabled: boolean
  /** 是否挂出「查看推演 / 查看正文」 */
  canViewCanvas: boolean
  /** 当前内容区是否已被推演画布接管 */
  canvasShown: boolean
  /** 关闭弹窗并重新分镜（二次确认由编排层接管） */
  onRequestRegenerate: () => void
  /** 关闭弹窗并切换画布 / 正文 */
  onToggleCanvas: () => void
}

/**
 * 分镜参数与重规划弹窗。
 *
 * 顶栏只留一枚参数摘要按钮，模型 / 画幅 / 分辨率与低频动作全部收进这里；
 * 本组件不持有任何状态，改动一律回传给编排层（ChapterTablePanel）。
 */
export function StoryboardConfigDialog({
  open,
  onOpenChange,
  videoModel,
  videoModelLocked,
  videoModelHint,
  onVideoModelChange,
  format,
  formatSaving,
  onFormatChange,
  running,
  hasStoryboard,
  regenerateDisabled,
  canViewCanvas,
  canvasShown,
  onRequestRegenerate,
  onToggleCanvas,
}: StoryboardConfigDialogProps) {
  const paramsLocked = videoModelLocked || running

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Settings2 className="text-primary size-4" />
            分镜参数与重规划
          </DialogTitle>
          <DialogDescription className="text-ui-label text-muted-foreground mt-2 leading-relaxed">
            模型、画幅与分辨率决定提示词编译与出片参数；重新分镜会基于当前剧本正稿与资产库重拆中文分镜卡。
          </DialogDescription>
        </DialogHeader>
        <div className="mt-3 flex flex-col gap-3">
          <div className="flex items-center justify-between gap-3">
            <span className="text-ui-label text-muted-foreground shrink-0">出片模型</span>
            <Select
              value={videoModel}
              onValueChange={(val) => onVideoModelChange?.(val as VideoModel)}
              disabled={paramsLocked}
            >
              <SelectTrigger size="sm" className="text-ui-micro h-7 w-44 font-medium">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {VIDEO_MODEL_OPTIONS.map((opt) => (
                  <SelectItem key={opt.value} value={opt.value} className="text-ui-micro">
                    {opt.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-ui-label text-muted-foreground shrink-0">画幅</span>
            <div className="flex items-center gap-2">
              <Select
                value={format.ratio}
                onValueChange={(val) => onFormatChange(val, format.resolution)}
                disabled={formatSaving || paramsLocked}
              >
                <SelectTrigger size="sm" className="text-ui-micro h-7 w-28 font-medium">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {RATIO_OPTIONS.map((opt) => (
                    <SelectItem key={opt.value} value={opt.value} className="text-ui-micro">
                      {opt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Select
                value={format.resolution}
                onValueChange={(val) => onFormatChange(format.ratio, val)}
                disabled={formatSaving || paramsLocked}
              >
                <SelectTrigger size="sm" className="text-ui-micro h-7 w-[4.5rem] font-medium">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {RESOLUTION_OPTIONS.map((res) => (
                    <SelectItem key={res} value={res} className="text-ui-micro">
                      {res}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
          {videoModelLocked && videoModelHint ? (
            <p className="text-ui-micro text-muted-foreground leading-relaxed">{videoModelHint}</p>
          ) : null}
          <p className="text-ui-micro text-muted-foreground leading-relaxed">
            切换画幅或分辨率会强制作废并重编译当前章提示词；模型被剧集参数锁定时不可修改。
          </p>
        </div>
        <DialogFooter className="mt-4 flex-wrap gap-2">
          {hasStoryboard ? (
            <Button
              variant="outline"
              size="sm"
              disabled={regenerateDisabled}
              onClick={onRequestRegenerate}
              className="gap-1.5"
            >
              <RefreshCw className="size-3.5" />
              重新分镜
            </Button>
          ) : null}
          {canViewCanvas ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={onToggleCanvas}
              className="text-muted-foreground hover:text-foreground gap-1.5"
            >
              <Eye className="size-3.5" />
              {canvasShown ? "查看正文" : "查看推演"}
            </Button>
          ) : null}
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
