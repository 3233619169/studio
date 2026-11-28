import * as React from "react"
import { ChevronDown } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { cn } from "@/lib/utils"

/** 面板统一外框：指令 / 词典 / 画风三套画布共用同一张卡片皮。
 * 卡片必须比 `bg-canvas` 的画布高一层：`bg-card` 负责底色，`surface-inset`
 * 负责顶部 1px 内高光，暗房里才不会和画布糊成同一块黑。 */
export const CARD_CLASS = "rounded-xl border border-border bg-card surface-inset"

/** 画风卡 11 个插槽的中文名：插槽编辑器与透视镜共用同一套命名 */
export const SLOT_NAMES: Record<number, string> = {
  1: "艺术流派与渲染介质",
  2: "角色骨相与头身比",
  3: "光照光比与明暗模式",
  4: "核心色盘与高光配比",
  5: "镜头氛围与环境介质",
  6: "镜头焦段与景深设定",
  7: "材质表现与表面质感",
  8: "镜头动势与节奏规范",
  9: "特效形制与物理反馈",
  10: "资产锁定范围边界",
  11: "风格负向与严禁清单",
}

export interface PanelCardProps {
  icon: React.ReactNode
  code?: string
  title: React.ReactNode
  meta?: React.ReactNode
  actions?: React.ReactNode
  /** 卡头副行的单行说明：不再单独铺一条灰底描述块 */
  description?: React.ReactNode
  /** 紧贴卡头下方的工具条（变量胶囊条 / 词典过滤栏） */
  afterHeader?: React.ReactNode
  bodyClassName?: string
  children: React.ReactNode
}

/** 带编号 / 图标 / 说明头的卡片：所有中台画布的同构骨架 */
export const PanelCard: React.FC<PanelCardProps> = ({
  icon,
  code,
  title,
  meta,
  actions,
  description,
  afterHeader,
  bodyClassName,
  children,
}) => (
  <section className={CARD_CLASS}>
    <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-3">
      <div className="flex min-w-0 flex-1 items-center gap-2">
        {code ? (
          <span className="bg-secondary text-foreground text-ui-micro shrink-0 rounded px-1.5 py-0.5 font-mono font-semibold">
            {code}
          </span>
        ) : null}
        <span className="flex size-4 shrink-0 items-center justify-center">{icon}</span>
        <div className="min-w-0 flex-1">
          <div className="text-ui-title truncate font-semibold text-foreground">{title}</div>
          {description ? (
            <div className="text-ui-label text-muted-foreground mt-0.5 truncate" title={typeof description === "string" ? description : undefined}>
              {description}
            </div>
          ) : null}
        </div>
        {meta ? (
          <div className="text-ui-micro text-muted-foreground shrink-0 font-mono tabular-nums">
            {meta}
          </div>
        ) : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-1.5">{actions}</div> : null}
    </div>
    {afterHeader}
    <div className={cn("p-4", bodyClassName)}>{children}</div>
  </section>
)

export interface WellTextareaProps extends React.ComponentProps<typeof Textarea> {
  wellClassName?: string
}

/** 井式文本域：外圈负责聚焦环，内圈只留排版（提示词 / 系统指令都用它）。
 * 明度走 L3 bg-secondary + border-border-strong，避免 ui/input 的 dark:bg-input/30 覆盖陷阱。 */
export const WellTextarea: React.FC<WellTextareaProps> = ({ wellClassName, className, ...props }) => (
  <div
    className={cn(
      "focus-within:ring-ring/30 rounded-xl border border-border-strong bg-secondary transition-[border-color,box-shadow] focus-within:border-primary focus-within:ring-2",
      wellClassName,
    )}
  >
    <Textarea
      {...props}
      className={cn(
        "text-ui-body min-h-0 resize-y rounded-xl border-0 bg-transparent px-3.5 py-3 font-mono leading-[1.7] text-body-ink shadow-none ring-0 placeholder:text-subtle-foreground focus-visible:ring-0",
        className,
      )}
    />
  </div>
)

/** 一行元信息（键 + 值）：画布抬头的版本 / 模型 / 字数都走这个口径 */
export const MetaItem: React.FC<{
  icon: React.ReactNode
  label: string
  value: React.ReactNode
}> = ({ icon, label, value }) => (
  <span className="text-ui-label text-muted-foreground flex min-w-0 items-center gap-1.5">
    {icon}
    <span className="shrink-0">{label}:</span>
    <strong className="text-foreground truncate font-medium">{value}</strong>
  </span>
)

/** 空态块：目录 / 画布 / 沙箱共用的「没有内容」出口 */
export const EmptyBlock: React.FC<{
  icon: React.ReactNode
  title: string
  hint?: string
  action?: React.ReactNode
}> = ({ icon, title, hint, action }) => (
  <div className="text-muted-foreground flex flex-col items-center justify-center gap-2 py-10 text-center">
    {icon}
    <p className="text-ui-label text-foreground font-medium">{title}</p>
    {hint ? <p className="text-ui-label max-w-sm leading-relaxed">{hint}</p> : null}
    {action}
  </div>
)

export interface DocumentHeroProps {
  /** 主标题上方的胶囊行：分类徽章 + mono id + 状态徽章 */
  kicker: React.ReactNode
  title: string
  description?: string
  meta?: React.ReactNode
}

/** 画布顶部文档头：24px 文档主标题 + 折叠说明 + 规格元数据条（对齐 ScriptStageContent 文档头） */
export const DocumentHero: React.FC<DocumentHeroProps> = ({ kicker, title, description, meta }) => {
  const [expanded, setExpanded] = React.useState(false)
  const clamped = Boolean(description && description.length > 120)

  return (
    <header className="border-border border-b pb-5">
      <div className="flex flex-wrap items-center gap-2">{kicker}</div>
      <h1 className="text-ui-display mt-2 font-semibold tracking-tight text-foreground">{title}</h1>
      {description ? (
        <>
          <p
            className={cn(
              "text-ui-body mt-2 leading-[1.65] whitespace-pre-wrap text-body-ink",
              !expanded && clamped && "line-clamp-3",
            )}
          >
            {description}
          </p>
          {clamped ? (
            <Button
              variant="ghost"
              size="xs"
              onClick={() => setExpanded((v) => !v)}
              className="text-ui-micro text-info-strong mt-1 px-1 hover:text-foreground"
            >
              {expanded ? "收起说明" : "展开说明"}
              <ChevronDown className={cn("size-3 transition-transform", expanded && "rotate-180")} />
            </Button>
          ) : null}
        </>
      ) : null}
      {meta ? (
        <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2">{meta}</div>
      ) : null}
    </header>
  )
}

export interface SegmentedOption<T extends string> {
  id: T
  label: string
}

export interface SegmentedTrackProps<T extends string> {
  options: Array<SegmentedOption<T>>
  value: T
  onChange: (value: T) => void
  ariaLabel?: string
  className?: string
}

/** 高对比分段轨道（aria-pressed 按钮实现）：ui/tabs 的 dark:border-border/40 陷阱禁用，
 * 统一 bg-stage-muted 凹槽 + 激活 bg-primary，与剧目页分段控制器同构。 */
export function SegmentedTrack<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  className,
}: SegmentedTrackProps<T>) {
  return (
    <div
      role="group"
      aria-label={ariaLabel}
      className={cn(
        "border-border-strong bg-stage-muted flex gap-0.5 rounded-xl border p-1",
        className,
      )}
    >
      {options.map((option) => {
        const active = option.id === value
        return (
          <button
            key={option.id}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(option.id)}
            className={cn(
              "text-ui-label flex-1 cursor-pointer truncate rounded-lg px-1 py-1 whitespace-nowrap transition-colors",
              active
                ? "bg-primary text-primary-foreground font-semibold"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {option.label}
          </button>
        )
      })}
    </div>
  )
}
