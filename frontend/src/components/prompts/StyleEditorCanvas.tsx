import * as React from "react"
import {
  Building2,
  CheckCircle2,
  Copy,
  Info,
  Layers,
  Lock,
  Palette,
  ShieldAlert,
  Sword,
  User,
  Video,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { InteractivePaletteEditor, ColorPaletteBar, TextWithColorChips } from "./ColorPaletteSwatch"
import type { StyleCardItem, StyleDetailResponse, StyleGroup } from "@/types"
import { DocumentHero, MetaItem, PanelCard, SLOT_NAMES, WellTextarea } from "./PromptSharedPrimitives"

export interface StyleEditorCanvasProps {
  card: StyleCardItem
  groups: StyleGroup[]
  selectedGroupCode: string
  onSelectGroup: (code: string) => void
  styleDetail: StyleDetailResponse["style"] | null
  editSlots: Record<string, string>
  onSlotChange: (slotNo: number, value: string) => void
  editH3Opening: string
  onH3Change: (value: string) => void
  editAssetCoreZh: string
  onAssetCoreChange: (value: string) => void
  /** 全局 /prompts 模式：画风基准只读，禁改并明示「只读预览」 */
  readOnly: boolean
  lockedCardCode?: string | null
  lockedGroupCode?: string | null
  onCopyText: (text: string, label: string) => void
}

/** 三大视觉分组：11 个槽位按组铺开，降低一块铁板的压迫感 */
const SLOT_GROUPS: Array<{ title: string; range: string; slots: number[] }> = [
  { title: "组一 · 流派、人物骨相、光影与核心色盘", range: "槽位 1–4", slots: [1, 2, 3, 4] },
  { title: "组二 · 空间氛围、焦段、材质与运镜", range: "槽位 5–8", slots: [5, 6, 7, 8] },
  { title: "组三 · 特效、边界锁与负向严禁项", range: "槽位 9–11", slots: [9, 10, 11] },
]

const STYLE_HERO_DESCRIPTION =
  "剧目级 11 维视觉参数矩阵：锁定全集的流派基底、人物骨相、光影法则与核心色盘，并为分镜与出片提供统一视觉契约。进入具体剧目后可保存剧目微调。"

const GROUP_ICON = [Palette, Video, ShieldAlert] as const

/** 画风画布：文档头 + 参数组预设 + 三组 11 槽矩阵 + 全端规范 + Seedance 约束 */
export function StyleEditorCanvas({
  card,
  groups,
  selectedGroupCode,
  onSelectGroup,
  styleDetail,
  editSlots,
  onSlotChange,
  editH3Opening,
  onH3Change,
  editAssetCoreZh,
  onAssetCoreChange,
  readOnly,
  lockedCardCode,
  lockedGroupCode,
  onCopyText,
}: StyleEditorCanvasProps) {
  const renderSlot = (slotNo: number) => {
    const value = editSlots[String(slotNo)] || ""
    return (
      <div
        key={slotNo}
        className={cn(
          "border-border-strong bg-secondary rounded-[10px] border p-3 transition-[border-color,box-shadow] focus-within:border-primary focus-within:ring-2 focus-within:ring-ring/30",
          slotNo === 11 && "border-l-destructive border-l-[3px]",
        )}
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <span className="text-ui-micro text-muted-foreground shrink-0 font-mono tabular-nums">
              {String(slotNo).padStart(2, "0")}
            </span>
            <span className="text-ui-label text-foreground truncate font-medium">
              {SLOT_NAMES[slotNo]}
            </span>
          </div>
          {slotNo === 11 ? (
            <Badge variant="destructive" size="sm" className="shrink-0 text-ui-micro">
              严禁项
            </Badge>
          ) : (
            <span className="text-ui-micro text-muted-foreground shrink-0 font-mono tabular-nums">
              {value.length} 字符
            </span>
          )}
        </div>
        {slotNo === 4 ? (
          readOnly ? (
            <div className="mt-2 pointer-events-none opacity-70" aria-hidden>
              <InteractivePaletteEditor value={value} onChange={() => undefined} />
            </div>
          ) : (
            <div className="mt-2">
              <InteractivePaletteEditor
                value={value}
                onChange={(nextVal) => onSlotChange(slotNo, nextVal)}
              />
            </div>
          )
        ) : null}
        <WellTextarea
          value={value}
          disabled={readOnly}
          onChange={(e) => onSlotChange(slotNo, e.target.value)}
          className="min-h-[68px] border-0 bg-transparent font-sans text-ui-body leading-[1.6] text-body-ink shadow-none"
          wellClassName="rounded-[10px] border-0 bg-transparent p-0 shadow-none focus-within:ring-0 focus-within:border-0"
          placeholder={`请输入槽位 ${slotNo} 规范...`}
        />
      </div>
    )
  }

  const renderAssetBlock = (
    icon: React.ReactNode,
    title: string,
    copyLabel: string,
    paletteTitle: string,
    text?: string,
  ) => {
    if (!text) return null
    return (
      <div className="border-border bg-card space-y-2.5 rounded-xl border p-3.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-ui-label text-primary flex min-w-0 items-center gap-1.5 font-medium">
            {icon}
            <span className="truncate">{title}</span>
          </span>
          <Button
            variant="ghost"
            size="icon-xs"
            onClick={() => onCopyText(text, copyLabel)}
            title={`复制${copyLabel}`}
            aria-label={`复制${copyLabel}`}
            className="text-muted-foreground hover:text-foreground shrink-0"
          >
            <Copy className="size-3.5" />
          </Button>
        </div>
        <ColorPaletteBar text={text} title={paletteTitle} />
        <div className="border-border bg-canvas rounded-lg border p-2.5">
          <TextWithColorChips text={text} />
        </div>
      </div>
    )
  }

  return (
    <div className="flex w-full flex-col gap-5">
      <DocumentHero
        kicker={
          <>
            {card.base ? (
              <Badge variant="outline" size="sm" className="text-ui-micro">
                影像基底 {card.base}
              </Badge>
            ) : null}
            {card.prototype ? (
              <Badge variant="outline" size="sm" className="text-ui-micro">
                视觉原型 {card.prototype}
              </Badge>
            ) : null}
            {card.combat ? (
              <Badge variant="outline" size="sm" className="text-ui-micro">
                战斗风格 {card.combat}
              </Badge>
            ) : null}
            {card.vfx ? (
              <Badge variant="outline" size="sm" className="text-ui-micro">
                特效质感 {card.vfx}
              </Badge>
            ) : null}
            <span className="text-ui-micro text-muted-foreground font-mono">{card.code}</span>
            {styleDetail?.is_locked ? (
              <Badge variant="secondary" size="sm" className="shrink-0 gap-1 text-ui-micro">
                <Lock className="size-3" />
                本剧已生效画风锁
              </Badge>
            ) : (
              <Badge variant="outline" size="sm" className="shrink-0 text-ui-micro">
                未锁定
              </Badge>
            )}
            {styleDetail?.is_override ? (
              <Badge variant="info" size="sm" className="shrink-0 text-ui-micro">
                剧目自定义微调
              </Badge>
            ) : null}
          </>
        }
        title={`${card.code} · ${card.name}`}
        description={STYLE_HERO_DESCRIPTION}
        meta={
          <>
            <MetaItem
              icon={<Layers className="size-3.5 text-muted-foreground" />}
              label="当前预设"
              value={selectedGroupCode}
            />
            <MetaItem
              icon={<Palette className="size-3.5 text-muted-foreground" />}
              label="细分参数组"
              value={`${groups.length} 组`}
            />
            <MetaItem
              icon={<Lock className="size-3.5 text-muted-foreground" />}
              label="本剧画风锁"
              value={styleDetail?.is_locked ? "已锁定" : "未锁定"}
            />
          </>
        }
      />

      {readOnly ? (
        <div className="border-info/30 bg-info/10 text-info-strong text-ui-label flex items-start gap-2 rounded-xl border px-4 py-3 leading-relaxed">
          <Info className="mt-0.5 size-3.5 shrink-0" />
          <span>当前为全局基准画风的只读预览，槽位与文本不可修改；进入具体剧目后可保存剧目微调。</span>
        </div>
      ) : null}

      <PanelCard
        icon={<Palette className="size-4 text-primary" />}
        code={card.code}
        title={`${card.name} · 细分参数组预设 (Preset Variations)`}
        description="选择一组视觉基调作为编辑底稿；带锁标记的是本剧当前生效组。"
        meta={`共 ${groups.length} 组`}
        bodyClassName="p-4 pt-3"
      >
        <div className="flex flex-wrap gap-1.5">
          {groups.map((g) => {
            const active = selectedGroupCode === g.code
            const isLocked = lockedCardCode === card.code && lockedGroupCode === g.code
            return (
              <button
                key={g.code}
                type="button"
                onClick={() => onSelectGroup(g.code)}
                className={cn(
                  "text-ui-label flex h-7 cursor-pointer items-center gap-1.5 rounded-md border px-2 transition-colors",
                  active
                    ? "border-border-strong bg-card-elevated text-foreground font-semibold"
                    : "border-transparent text-muted-foreground hover:bg-accent hover:text-foreground",
                )}
              >
                <span className="text-ui-micro font-mono tabular-nums">{g.code}</span>
                <span className="truncate">{g.label}</span>
                {g.baseline ? (
                  <Badge variant="outline" size="sm" className="shrink-0 px-1 text-ui-micro">
                    基线
                  </Badge>
                ) : null}
                {isLocked ? <Lock className="size-3 shrink-0 text-primary" /> : null}
              </button>
            )
          })}
          {groups.length === 0 ? (
            <span className="text-ui-micro text-muted-foreground">未读取到该画风的细分参数组。</span>
          ) : null}
        </div>
      </PanelCard>

      {SLOT_GROUPS.map((group, groupIdx) => {
        const Icon = GROUP_ICON[groupIdx]
        return (
          <PanelCard
            key={group.title}
            icon={<Icon className="size-4 text-primary" />}
            title={`${card.name} · ${group.title}`}
            meta={group.range}
            bodyClassName="p-4"
          >
            <div className="grid grid-cols-1 gap-2.5 lg:grid-cols-2">{group.slots.map(renderSlot)}</div>
          </PanelCard>
        )
      })}

      <PanelCard
        icon={<Video className="size-4 text-primary" />}
        title="全端生成规范 (Prompt Rules)"
        description="H3 段首画风句拼接在英文分镜提示词最前端；资产风格核心用于角色 / 场景 / 道具母图。"
      >
        <div className="flex flex-col gap-4">
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-ui-label text-foreground flex min-w-0 items-center gap-1.5 font-medium">
                <Video className="text-primary size-3.5 shrink-0" />
                <span className="truncate">H3 英文镜头段首画风句 (h3_opening)</span>
              </span>
              <Button
                variant="ghost"
                size="icon-xs"
                onClick={() => onCopyText(editH3Opening, "H3 段首画风句")}
                aria-label="复制 H3 段首画风句"
                className="text-muted-foreground hover:text-foreground shrink-0"
              >
                <Copy className="size-3.5" />
              </Button>
            </div>
            <WellTextarea
              value={editH3Opening}
              disabled={readOnly}
              onChange={(e) => onH3Change(e.target.value)}
              className="min-h-[84px]"
              placeholder="英文 H3 段首画风句..."
            />
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-ui-label text-foreground flex min-w-0 items-center gap-1.5 font-medium">
                <Palette className="text-primary size-3.5 shrink-0" />
                <span className="truncate">中文资产风格核心 (asset_core_zh)</span>
              </span>
              <Button
                variant="ghost"
                size="icon-xs"
                onClick={() => onCopyText(editAssetCoreZh, "中文资产风格核心")}
                aria-label="复制中文资产风格核心"
                className="text-muted-foreground hover:text-foreground shrink-0"
              >
                <Copy className="size-3.5" />
              </Button>
            </div>
            <WellTextarea
              value={editAssetCoreZh}
              disabled={readOnly}
              onChange={(e) => onAssetCoreChange(e.target.value)}
              className="min-h-[64px]"
              placeholder="中文资产风格核心..."
            />
          </div>

          {styleDetail?.asset_prompts ? (
            <div className="space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-ui-body text-foreground font-semibold">多端资产分类编译产物示例</span>
                <Badge variant="outline" size="sm" className="shrink-0 font-mono text-ui-micro">
                  3D 国漫半写实视觉母本
                </Badge>
              </div>
              {renderAssetBlock(
                <User className="size-3.5 shrink-0" />,
                "角色资产白底母图标准 Prompt",
                "角色标准 Prompt",
                "角色基底与高光取色盘",
                styleDetail.asset_prompts.character,
              )}
              {renderAssetBlock(
                <Building2 className="size-3.5 shrink-0" />,
                "场景空间材质与纵深标准 Prompt",
                "场景标准 Prompt",
                "场景环境与光比取色盘",
                styleDetail.asset_prompts.scene,
              )}
              {renderAssetBlock(
                <Sword className="size-3.5 shrink-0" />,
                "道具独立白底呈现标准 Prompt",
                "道具标准 Prompt",
                "道具材质与反光取色盘",
                styleDetail.asset_prompts.prop,
              )}
            </div>
          ) : null}
        </div>
      </PanelCard>

      <PanelCard
        icon={<ShieldAlert className="size-4 text-primary" />}
        title="Seedance 2.0 视听整合与约束"
        description="官方三大负向硬约束随出片提示词强制注入；Slot 11 派生本画风特定禁忌清单。"
      >
        <div className="flex flex-col gap-4">
          <div className="space-y-1.5">
            <span className="text-ui-label text-foreground font-medium">
              Seedance 2.0 官方三大负向硬约束（出片提示词强制注入）：
            </span>
            {(styleDetail?.seedance_constraints || []).map((c, i) => (
              <div
                key={i}
                className="border-border bg-canvas flex items-start gap-2 rounded-lg border p-2 font-mono text-ui-micro leading-relaxed text-body-ink"
              >
                <CheckCircle2 className="text-primary mt-0.5 size-3.5 shrink-0" />
                <span className="break-words">{c}</span>
              </div>
            ))}
            {(styleDetail?.seedance_constraints || []).length === 0 ? (
              <p className="text-ui-micro text-muted-foreground">当前画风未配置负向硬约束。</p>
            ) : null}
          </div>

          <div className="space-y-1.5">
            <span className="text-ui-label text-foreground font-medium">
              本画风特定禁忌表现清单 (Slot 11 派生)：
            </span>
            <div className="flex flex-wrap gap-1.5 pt-1">
              {(styleDetail?.negative_rules || []).map((r, i) => (
                <Badge key={i} variant="destructive" size="sm" className="font-mono text-ui-micro">
                  {r}
                </Badge>
              ))}
              {(styleDetail?.negative_rules || []).length === 0 ? (
                <p className="text-ui-micro text-muted-foreground">当前画风未配置禁忌项。</p>
              ) : null}
            </div>
          </div>
        </div>
      </PanelCard>
    </div>
  )
}
