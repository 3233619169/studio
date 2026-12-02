import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { RATIO_OPTIONS, RESOLUTION_OPTIONS } from "@/lib/projectFormat"
import { cn } from "@/lib/utils"
import { VIDEO_MODEL_OPTIONS, type VideoModel } from "@/lib/videoModel"

export interface StoryboardParamsControlsProps {
  /** 当前出片模型 */
  videoModel: VideoModel
  /** 剧集参数锁死模型：只读并给出原因 */
  videoModelLocked?: boolean
  videoModelHint?: string
  onVideoModelChange?: (value: VideoModel) => void
  /** 项目画幅与分辨率 */
  format: { ratio: string; resolution: string }
  formatSaving?: boolean
  onFormatChange: (ratio: string, resolution: string) => void
  /** 分镜跑批中：与「重新分镜」同口径，参数一并锁死 */
  locked?: boolean
  /** 段时长徽标（检查器内展示）；生成前空态不传 */
  seconds?: number
  className?: string
}

/**
 * 生成参数的行内编辑控件：模型 / 画幅 / 分辨率三段直接下拉。
 *
 * 曾经收在一枚「分镜参数与重规划」弹窗里——改一个参数要开窗、关窗，弹窗还顺手
 * 夹带了「重新分镜 / 查看推演」两个动作。现在参数就地可改，动作各回各的工具条。
 * 本组件不持有状态，改动一律回传给编排层。
 */
export function StoryboardParamsControls({
  videoModel,
  videoModelLocked = false,
  videoModelHint,
  onVideoModelChange,
  format,
  formatSaving = false,
  onFormatChange,
  locked = false,
  seconds,
  className,
}: StoryboardParamsControlsProps) {
  const paramsLocked = videoModelLocked || locked
  const formatLocked = formatSaving || paramsLocked

  return (
    <div className={cn("space-y-1.5", className)}>
      <div className="flex flex-wrap items-center gap-1.5">
        <Select
          value={videoModel}
          onValueChange={(value) => onVideoModelChange?.(value as VideoModel)}
          disabled={paramsLocked || !onVideoModelChange}
        >
          <SelectTrigger
            size="sm"
            aria-label="出片模型"
            title={videoModelLocked ? videoModelHint || "出片模型被剧集参数锁定" : "切换出片模型"}
            className="text-ui-micro border-border-strong bg-secondary h-8 min-w-0 flex-1 basis-44 font-medium"
          >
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
        <Select
          value={format.ratio}
          onValueChange={(value) => onFormatChange(value, format.resolution)}
          disabled={formatLocked}
        >
          <SelectTrigger
            size="sm"
            aria-label="画幅比例"
            title="切换画幅会强制作废并重编译本章提示词"
            className="text-ui-micro border-border-strong bg-secondary h-8 w-[5.25rem] font-medium"
          >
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
          onValueChange={(value) => onFormatChange(format.ratio, value)}
          disabled={formatLocked}
        >
          <SelectTrigger
            size="sm"
            aria-label="分辨率"
            title="切换分辨率会强制作废并重编译本章提示词"
            className="text-ui-micro border-border-strong bg-secondary h-8 w-[4.5rem] font-medium"
          >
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
        {typeof seconds === "number" && seconds > 0 ? (
          <span className="border-border-strong bg-secondary text-body-ink flex h-8 items-center justify-center rounded-lg border px-2.5 font-mono text-ui-micro font-medium">
            {seconds}s
          </span>
        ) : null}
      </div>
      {videoModelLocked && videoModelHint ? (
        <p className="text-ui-micro text-muted-foreground leading-relaxed">{videoModelHint}</p>
      ) : null}
    </div>
  )
}
