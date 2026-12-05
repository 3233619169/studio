import * as React from "react"
import { Check, Copy, Palette, Pipette, Plus } from "lucide-react"
import { toast } from "@/components/ui/sonner"

import { cn } from "@/lib/utils"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

export interface ColorSwatchItem {
  name: string
  hex: string
}

/**
 * 从任意提示词或配置文本中智能解析十六进制色彩及中文色名
 */
export function extractColorSwatches(text?: string): ColorSwatchItem[] {
  if (!text) return []

  const pattern = /(?:([\u4e00-\u9fa5a-zA-Z0-9_\-\s]+?))?\s*[:：=]?\s*(#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b)/g
  const results: ColorSwatchItem[] = []
  const seen = new Set<string>()

  let match: RegExpExecArray | null
  while ((match = pattern.exec(text)) !== null) {
    const rawPrefix = match[1] || ""
    let hexCode = match[2].toUpperCase()
    if (hexCode.length === 4) {
      hexCode = "#" + hexCode[1] + hexCode[1] + hexCode[2] + hexCode[2] + hexCode[3] + hexCode[3]
    }

    const cleanPrefix = rawPrefix
      .replace(/^[^\u4e00-\u9fa5a-zA-Z0-9]+|[^\u4e00-\u9fa5a-zA-Z0-9]+$/g, "")
      .trim()
    const parts = cleanPrefix.split(/[\s+；，：:（()\/、]+/).filter(Boolean)
    const lastWord = parts.length > 0 ? parts[parts.length - 1] : ""

    let name = lastWord
    if (/白|无缝背景/.test(cleanPrefix) || hexCode === "#FFFFFF") {
      name = cleanPrefix.includes("月白") ? "月白" : "纯白"
    } else if (/黑/.test(cleanPrefix) || hexCode === "#000000" || hexCode === "#0A060E") {
      name = cleanPrefix.includes("墨黑") ? "墨黑" : "深黑"
    } else if (/灰蓝/.test(cleanPrefix)) {
      name = "灰蓝"
    } else if (/酒红/.test(cleanPrefix)) {
      name = "酒红"
    } else if (/暗金|曜金|金色/.test(cleanPrefix)) {
      name = "暗金"
    } else if (/青碧/.test(cleanPrefix)) {
      name = "青碧"
    } else if (/紫/.test(cleanPrefix)) {
      name = "紫"
    } else if (cleanPrefix.endsWith("红") || lastWord.endsWith("红")) {
      name = "红"
    } else if (cleanPrefix.endsWith("蓝") || lastWord.endsWith("蓝")) {
      name = "蓝"
    }

    if (!name) {
      name = hexCode === "#FFFFFF" ? "纯白" : "色标"
    }

    if (!seen.has(hexCode)) {
      seen.add(hexCode)
      results.push({ name, hex: hexCode })
    }
  }

  return results
}

interface ColorSwatchChipProps {
  item: ColorSwatchItem
  interactive?: boolean
  onColorChange?: (newHex: string) => void
  className?: string
}

/**
 * 单个取色盘色卡胶囊组件（支持带边框色块预览、名称、HEX 代码、一键复制与吸色取色交互）
 */
export const ColorSwatchChip: React.FC<ColorSwatchChipProps> = ({
  item,
  interactive = false,
  onColorChange,
  className,
}) => {
  const [copied, setCopied] = React.useState(false)
  const inputRef = React.useRef<HTMLInputElement>(null)

  const handleCopy = (e: React.MouseEvent) => {
    e.stopPropagation()
    void navigator.clipboard.writeText(item.hex)
    setCopied(true)
    toast.success(`已复制色值: ${item.hex} (${item.name})`)
    setTimeout(() => setCopied(false), 1500)
  }

  const handlePickClick = (e: React.MouseEvent) => {
    if (interactive && inputRef.current) {
      e.stopPropagation()
      inputRef.current.click()
    } else {
      handleCopy(e)
    }
  }

  return (
    <div
      onClick={handlePickClick}
      title={`${item.name} ${item.hex}（点击复制色值${interactive ? "，取色盘调色" : ""}）`}
      className={cn(
        "group relative inline-flex items-center gap-1.5 rounded-md border border-border/70 bg-card px-2 py-1 shadow-2xs transition-all hover:border-primary/50 hover:bg-muted/40 cursor-pointer select-none",
        className,
      )}
    >
      {/* 色样方块/圆角芯片 */}
      <span
        className="relative size-3.5 shrink-0 rounded-full border border-border/80 shadow-2xs transition-transform group-hover:scale-110"
        style={{ backgroundColor: item.hex }}
      >
        {interactive ? (
          <input
            ref={inputRef}
            type="color"
            value={item.hex.length === 7 ? item.hex : "#000000"}
            onChange={(e) => onColorChange?.(e.target.value.toUpperCase())}
            className="absolute inset-0 size-full opacity-0 cursor-pointer"
          />
        ) : null}
      </span>

      {/* 色彩名称 */}
      <span className="text-ui-label font-medium text-foreground">
        {item.name}
      </span>

      {/* HEX 色值 */}
      <span className="font-mono text-ui-micro text-muted-foreground transition-colors group-hover:text-foreground">
        {item.hex}
      </span>

      {/* 复制成功反馈或复制图标 */}
      <span className="ml-0.5 text-muted-foreground opacity-60 transition-opacity group-hover:opacity-100">
        {copied ? (
          <Check className="size-3 text-primary" />
        ) : interactive ? (
          <Pipette className="size-3 text-muted-foreground group-hover:text-primary" />
        ) : (
          <Copy className="size-3" />
        )}
      </span>
    </div>
  )
}

interface ColorPaletteBarProps {
  text?: string
  colors?: ColorSwatchItem[]
  title?: string
  interactive?: boolean
  onColorChange?: (oldHex: string, newHex: string) => void
  onAddColor?: (color: ColorSwatchItem) => void
  className?: string
}

/**
 * 取色盘组合组件：横向聚合展示一组颜色卡片
 */
export const ColorPaletteBar: React.FC<ColorPaletteBarProps> = ({
  text,
  colors: explicitColors,
  title = "视觉取色盘",
  interactive = false,
  onColorChange,
  className,
}) => {
  const items = React.useMemo(() => {
    if (explicitColors && explicitColors.length > 0) return explicitColors
    return extractColorSwatches(text)
  }, [text, explicitColors])

  if (items.length === 0) return null

  return (
    <div
      className={cn(
        "space-y-2 rounded-lg border border-border/70 bg-muted/25 p-2.5",
        className,
      )}
    >
      <div className="flex items-center justify-between">
        <span className="flex items-center gap-1.5 text-ui-label font-semibold text-foreground">
          <Palette className="size-3.5 text-primary" />
          {title}
        </span>
        <Badge variant="muted" size="sm" className="font-mono text-ui-micro tabular-nums">
          {items.length} 组取色样本
        </Badge>
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        {items.map((item, idx) => (
          <ColorSwatchChip
            key={`${item.hex}-${idx}`}
            item={item}
            interactive={interactive}
            onColorChange={(newHex) => onColorChange?.(item.hex, newHex)}
          />
        ))}
      </div>
    </div>
  )
}

interface TextWithColorChipsProps {
  text: string
  className?: string
}

/**
 * 富文本颜色组件：将长文本中的十六进制代码高亮并渲染为实体取色小胶囊
 */
export const TextWithColorChips: React.FC<TextWithColorChipsProps> = ({
  text,
  className,
}) => {
  // 按十六进制颜色切割文本
  const segments = React.useMemo(() => {
    if (!text) return []

    const regex = /(?:([\u4e00-\u9fa5a-zA-Z0-9_\-\s]{1,10}))?\s*[:：=]?\s*(#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b)/g
    const pieces: Array<{ type: "text" | "color"; content: string; name?: string; hex?: string }> = []
    let lastIndex = 0
    let match: RegExpExecArray | null

    while ((match = regex.exec(text)) !== null) {
      const matchStart = match.index
      const rawPrefix = match[1] || ""
      const fullHex = match[2].toUpperCase()

      // 提取前置纯文本
      if (matchStart > lastIndex) {
        pieces.push({
          type: "text",
          content: text.slice(lastIndex, matchStart),
        })
      }

      // 智能识别名称
      const cleanPrefix = rawPrefix.trim()
      let name = cleanPrefix.split(/[\s+；，：:（()\/、]+/).pop() || ""
      if (/白|无缝背景/.test(cleanPrefix) || fullHex === "#FFFFFF") {
        name = cleanPrefix.includes("月白") ? "月白" : "纯白"
      } else if (/黑/.test(cleanPrefix) || fullHex === "#000000" || fullHex === "#0A060E") {
        name = cleanPrefix.includes("墨黑") ? "墨黑" : "深黑"
      } else if (/灰蓝/.test(cleanPrefix)) {
        name = "灰蓝"
      } else if (/酒红/.test(cleanPrefix)) {
        name = "酒红"
      } else if (/暗金|曜金/.test(cleanPrefix)) {
        name = "暗金"
      } else if (/青碧/.test(cleanPrefix)) {
        name = "青碧"
      } else if (/紫/.test(cleanPrefix)) {
        name = "紫"
      } else if (cleanPrefix.endsWith("红") || name.endsWith("红")) {
        name = "红"
      } else if (cleanPrefix.endsWith("蓝") || name.endsWith("蓝")) {
        name = "蓝"
      }

      pieces.push({
        type: "color",
        content: match[0],
        name: name || "色标",
        hex: fullHex,
      })

      lastIndex = matchStart + match[0].length
    }

    if (lastIndex < text.length) {
      pieces.push({
        type: "text",
        content: text.slice(lastIndex),
      })
    }

    return pieces
  }, [text])

  if (!text) return null

  return (
    <span className={cn("font-mono text-ui-label text-foreground whitespace-pre-wrap leading-relaxed", className)}>
      {segments.map((seg, i) => {
        if (seg.type === "text") {
          return <span key={i}>{seg.content}</span>
        }
        return (
          <span key={i} className="inline-block mx-0.5 align-middle">
            <ColorSwatchChip
              item={{ name: seg.name || "色标", hex: seg.hex || "#FFFFFF" }}
              className="py-0.5 px-1.5"
            />
          </span>
        )
      })}
    </span>
  )
}

interface InteractivePaletteEditorProps {
  value: string
  onChange: (nextVal: string) => void
  className?: string
}

/**
 * 槽位 4 专属交互式取色盘编辑器：
 * 可视化展示当前槽位中的所有颜色代码，支持点击吸色调色和添加新色样
 */
export const InteractivePaletteEditor: React.FC<InteractivePaletteEditorProps> = ({
  value,
  onChange,
  className,
}) => {
  const [newColorHex, setNewColorHex] = React.useState("#D4AF37")
  const [newColorName, setNewColorName] = React.useState("鎏金")

  const handleColorChange = (oldHex: string, newHex: string) => {
    if (!oldHex || !newHex || oldHex === newHex) return
    const updated = value.replaceAll(oldHex, newHex).replaceAll(oldHex.toLowerCase(), newHex)
    onChange(updated)
    toast.success(`已将色值 ${oldHex} 更新为 ${newHex}`)
  }

  const handleAddColor = () => {
    if (!newColorHex) return
    const piece = ` + ${newColorName || "色标"} ${newColorHex}`
    const updated = value ? `${value.trimEnd()}${piece}` : `${newColorName || "色标"} ${newColorHex}`
    onChange(updated)
    toast.success(`已添加「${newColorName} ${newColorHex}」到核心色盘`)
  }

  return (
    <div className={cn("space-y-2 pt-1", className)}>
      <ColorPaletteBar
        text={value}
        title="核心取色盘实时预览与吸色微调"
        interactive
        onColorChange={handleColorChange}
      />

      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-dashed border-border/80 bg-muted/35 p-2 text-ui-label">
        <span className="text-muted-foreground flex items-center gap-1 font-medium">
          <Pipette className="size-3.5 text-primary" />
          取色盘拾色器:
        </span>
        <div className="relative inline-flex items-center">
          <input
            type="color"
            value={newColorHex}
            onChange={(e) => setNewColorHex(e.target.value.toUpperCase())}
            className="size-7 rounded-md border border-border/80 bg-card p-0.5 cursor-pointer shadow-2xs"
            title="点击打开取色调色板"
          />
        </div>
        <input
          type="text"
          value={newColorName}
          onChange={(e) => setNewColorName(e.target.value)}
          placeholder="颜色名 (如: 鎏金)"
          className="h-7 w-24 rounded-md border border-border/80 bg-card px-2 font-mono text-ui-label"
        />
        <span className="font-mono text-muted-foreground text-ui-label">
          {newColorHex}
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={handleAddColor}
          className="h-7 px-2 text-ui-label"
        >
          <Plus className="size-3.5 mr-1" />
          追加到色盘
        </Button>
      </div>
    </div>
  )
}
