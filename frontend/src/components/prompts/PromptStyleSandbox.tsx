import { Copy, Image as ImageIcon, Shield, Sliders, Sparkles, Terminal, Video } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { ColorPaletteBar, TextWithColorChips } from "@/components/prompts/ColorPaletteSwatch"
import { EmptyBlock } from "@/components/prompts/PromptSharedPrimitives"
import { SandboxSection, SANDBOX_CTA_CLASS, SANDBOX_FOOTER_CLASS, SANDBOX_INPUT_CLASS } from "./sandboxSection"
import type { StyleTestRunResponse } from "@/types"

export interface StyleSandboxDraft {
  character: string
  scene: string
  action: string
}

export interface PromptStyleSandboxProps {
  styleSandbox: StyleSandboxDraft
  onStyleSandboxChange: (patch: Partial<StyleSandboxDraft>) => void
  styleTestResult: StyleTestRunResponse | null
  styleTestRunning: boolean
  onRunStyleSandbox: () => void
  onCopyText: (text: string, label: string) => void
}

/** 画风模式右栏：三输入 Mock + 全模态编译产物回显 + 吸底编译 CTA */
export function PromptStyleSandbox({
  styleSandbox,
  onStyleSandboxChange,
  styleTestResult,
  styleTestRunning,
  onRunStyleSandbox,
  onCopyText,
}: PromptStyleSandboxProps) {
  const renderCopyButton = (label: string, value?: string) => (
    <Button
      variant="ghost"
      size="icon-xs"
      onClick={() => onCopyText(value || "", label)}
      aria-label={`复制${label}`}
      className="text-muted-foreground hover:text-foreground shrink-0"
    >
      <Copy className="size-3" />
    </Button>
  )

  return (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <SandboxSection icon={<Sliders className="size-3.5" />} title="视觉沙箱测试输入 (Mock)">
          <div className="space-y-2.5">
            <div className="space-y-1">
              <label className="text-ui-micro text-muted-foreground font-medium" htmlFor="styleSandboxCharacter">
                角色外观特征
              </label>
              <input
                id="styleSandboxCharacter"
                value={styleSandbox.character}
                onChange={(e) => onStyleSandboxChange({ character: e.target.value })}
                placeholder="主角外观与服饰特征..."
                className={SANDBOX_INPUT_CLASS}
              />
            </div>
            <div className="space-y-1">
              <label className="text-ui-micro text-muted-foreground font-medium" htmlFor="styleSandboxScene">
                场景空间与光影
              </label>
              <input
                id="styleSandboxScene"
                value={styleSandbox.scene}
                onChange={(e) => onStyleSandboxChange({ scene: e.target.value })}
                placeholder="故事发生地与光影..."
                className={SANDBOX_INPUT_CLASS}
              />
            </div>
            <div className="space-y-1">
              <label className="text-ui-micro text-muted-foreground font-medium" htmlFor="styleSandboxAction">
                分镜动作与运镜
              </label>
              <input
                id="styleSandboxAction"
                value={styleSandbox.action}
                onChange={(e) => onStyleSandboxChange({ action: e.target.value })}
                placeholder="运镜动线与主体动作..."
                className={SANDBOX_INPUT_CLASS}
              />
            </div>
          </div>
        </SandboxSection>
        <SandboxSection icon={<Terminal className="size-3.5" />} title="编译产物实时回显">
          {styleTestResult && styleTestResult.ok ? (
            <div className="space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <Badge variant="secondary" size="sm" className="text-ui-micro font-mono tabular-nums">
                  ~{styleTestResult.tokens_est} tok
                </Badge>
              </div>
              <div className="border-border bg-card space-y-1.5 rounded-lg border p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-ui-micro text-primary flex min-w-0 items-center gap-1.5 font-semibold">
                    <ImageIcon className="size-3.5 shrink-0" />
                    <span className="truncate">角色资产母图生图 Prompt</span>
                  </span>
                  {renderCopyButton("角色母图 Prompt", styleTestResult.character_master_prompt)}
                </div>
                {styleTestResult.character_master_prompt ? (
                  <ColorPaletteBar text={styleTestResult.character_master_prompt} title="生成色盘" />
                ) : null}
                <div className="bg-canvas max-h-36 overflow-y-auto rounded-lg border border-border p-2 leading-relaxed break-words whitespace-pre-wrap">
                  <TextWithColorChips text={styleTestResult.character_master_prompt || ""} />
                </div>
              </div>

              <div className="border-border bg-card space-y-1.5 rounded-lg border p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-ui-micro text-primary flex min-w-0 items-center gap-1.5 font-semibold">
                    <Video className="size-3.5 shrink-0" />
                    <span className="truncate">H3 英文视频画风句</span>
                  </span>
                  {renderCopyButton("H3 镜头画风句", styleTestResult.h3_compiled_shot)}
                </div>
                <div className="bg-canvas text-ui-body text-body-ink max-h-28 overflow-y-auto rounded-lg border border-border p-2 font-mono leading-relaxed break-words whitespace-pre-wrap">
                  {styleTestResult.h3_compiled_shot}
                </div>
              </div>

              <div className="border-border bg-card space-y-1.5 rounded-lg border p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-ui-micro text-primary flex min-w-0 items-center gap-1.5 font-semibold">
                    <Shield className="size-3.5 shrink-0" />
                    <span className="truncate">Seedance 2.0 中文协议</span>
                  </span>
                  {renderCopyButton("Seedance 协议", styleTestResult.seedance_protocol)}
                </div>
                <div className="bg-canvas text-ui-body text-body-ink max-h-36 overflow-y-auto rounded-lg border border-border p-2 font-mono leading-relaxed break-words whitespace-pre-wrap">
                  {styleTestResult.seedance_protocol}
                </div>
              </div>
            </div>
          ) : styleTestResult && !styleTestResult.ok ? (
            <div className="border-destructive/50 bg-destructive/10 rounded-lg border p-3">
              <p className="text-ui-label text-destructive-strong font-mono break-words">
                编译失败: {styleTestResult.error}
              </p>
            </div>
          ) : (
            <EmptyBlock
              icon={<Sparkles className="size-8 opacity-40" />}
              title="尚未编译"
              hint="填写测试输入后点击下方「沙箱编译全模态提示词」。"
            />
          )}
        </SandboxSection>
      </div>
      <div className={SANDBOX_FOOTER_CLASS}>
        <Button onClick={onRunStyleSandbox} disabled={styleTestRunning} className={SANDBOX_CTA_CLASS}>
          <Sparkles className={cn("size-4", styleTestRunning && "animate-spin")} />
          {styleTestRunning ? "沙箱全模态编译中…" : "沙箱编译全模态提示词"}
        </Button>
      </div>
    </>
  )
}
