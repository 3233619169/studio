import { Database, Eye, Shield } from "lucide-react"

import { Button } from "@/components/ui/button"
import { SandboxSection, SANDBOX_CTA_CLASS, SANDBOX_FOOTER_CLASS } from "./sandboxSection"
import type { DictionaryItem } from "@/types"
import type { DryRunSegment } from "./promptDiff"

/** 词典试套区的盾牌图标（与摘要区 Database 区分） */
const ShieldDot = () => <Shield className="size-3.5" />

export interface PromptDictSandboxProps {
  dict?: DictionaryItem
  dictItemCount: number
  dryRunInput: string
  onDryRunInputChange: (value: string) => void
  dryRunSegments: DryRunSegment[]
  onOpenInspector: () => void
}

/** 词典模式右栏：本地规则 Dry-Run 快检器 + 词典摘要 */
export function PromptDictSandbox({
  dict,
  dictItemCount,
  dryRunInput,
  onDryRunInputChange,
  dryRunSegments,
  onOpenInspector,
}: PromptDictSandboxProps) {
  return (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <SandboxSection icon={<ShieldDot />} title="规则即时试套">
          <p className="text-ui-label text-muted-foreground mb-2.5 leading-relaxed">
            输入示例台词或动作描述，实时预览当前词典草稿的命中与替换结果。
          </p>
          <textarea
            value={dryRunInput}
            onChange={(e) => onDryRunInputChange(e.target.value)}
            aria-label="规则即时试套输入"
            spellCheck={false}
            className="border-border-strong bg-secondary dark:bg-secondary text-ui-body text-body-ink placeholder:text-subtle-foreground h-[110px] w-full resize-y rounded-lg border p-2.5 font-sans leading-[1.6] outline-none focus:border-primary"
          />
          <div
            data-testid="dictDryRunOutput"
            className="border-border bg-canvas mt-2.5 min-h-[80px] rounded-lg border p-2.5"
          >
            {dryRunSegments.length === 0 ? (
              <span className="text-ui-label text-subtle-foreground">输入示例文本后即时比对</span>
            ) : (
              <span className="text-ui-body text-body-ink leading-[1.7] break-words whitespace-pre-wrap">
                {dryRunSegments.map((seg, i) =>
                  seg.status === "hit" ? (
                    <span
                      key={i}
                      title={`原词「${seg.source}」→「${seg.target}」`}
                      className="border-success/50 bg-success/15 text-success-strong rounded-sm border-b px-0.5"
                    >
                      {seg.text}
                    </span>
                  ) : (
                    <span key={i}>{seg.text}</span>
                  ),
                )}
              </span>
            )}
          </div>
        </SandboxSection>
        <SandboxSection icon={<Database className="size-3.5" />} title="词典摘要">
          <div className="space-y-2">
            <div className="text-ui-label flex items-center justify-between gap-2">
              <span className="text-muted-foreground">词典类型</span>
              <strong className="text-foreground font-medium">
                {dict?.type === "mapping" ? "键值替换映射表" : "词汇白/黑名单"}
              </strong>
            </div>
            <div className="text-ui-label flex items-center justify-between gap-2">
              <span className="text-muted-foreground">当前词条</span>
              <strong className="text-foreground font-mono font-medium tabular-nums">
                {dictItemCount} 条
              </strong>
            </div>
            <div className="text-ui-label flex items-center justify-between gap-2">
              <span className="text-muted-foreground">覆写状态</span>
              <strong className="text-foreground font-medium">
                {dict?.is_override ? "剧目覆写" : "出厂标准"}
              </strong>
            </div>
          </div>
        </SandboxSection>
      </div>
      <div className={SANDBOX_FOOTER_CLASS}>
        <Button onClick={onOpenInspector} className={SANDBOX_CTA_CLASS}>
          <Eye className="size-4" />
          在透视镜中查看管线注入
        </Button>
      </div>
    </>
  )
}
