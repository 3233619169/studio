import * as React from "react"
import { Brain, ChevronDown, ChevronUp, Sparkles } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Spinner } from "@/components/ui/spinner"
import { cn } from "@/lib/utils"

export interface ThinkingBlockProps {
  thinking: string
  isThinking: boolean
  elapsedSec?: number
  className?: string
}

export const ThinkingBlock: React.FC<ThinkingBlockProps> = ({
  thinking,
  isThinking,
  elapsedSec = 0,
  className,
}) => {
  // 思考中默认展开；完成后自动收起为胶囊标签
  const [open, setOpen] = React.useState<boolean>(isThinking)
  const scrollRef = React.useRef<HTMLDivElement>(null)

  // 状态切换时自动联动展开/收起
  React.useEffect(() => {
    if (isThinking) {
      setOpen(true)
    } else if (thinking) {
      setOpen(false)
    }
  }, [isThinking, Boolean(thinking)])

  // 思考中打字机流式自动滚到底部
  React.useEffect(() => {
    if (isThinking && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight
    }
  }, [thinking, isThinking])

  if (!isThinking && !thinking) {
    return null
  }

  const charCount = thinking.length
  const timerText = elapsedSec > 0 ? `${elapsedSec}s` : ""

  return (
    <div
      className={cn(
        "rounded-lg border transition-all duration-200 overflow-hidden",
        isThinking
          ? "border-primary/40 bg-primary/5 shadow-2xs"
          : "border-border/60 bg-muted/20",
        className,
      )}
    >
      <Collapsible open={open} onOpenChange={setOpen}>
        <div className="flex items-center justify-between px-3.5 py-2 select-none">
          <div className="flex items-center gap-2 min-w-0">
            {isThinking ? (
              <Spinner className="size-3.5 text-primary shrink-0" />
            ) : (
              <Brain className="size-3.5 text-primary shrink-0" />
            )}

            <div className="flex items-center gap-1.5 text-ui-label font-medium text-foreground truncate">
              <span>{isThinking ? "正在深度思考视听构图" : "深度思考推演完成"}</span>
              {timerText && (
                <span className="text-ui-micro text-muted-foreground font-mono">
                  ({isThinking ? `已思考 ${timerText}` : `耗时 ${timerText}`})
                </span>
              )}
              {!isThinking && charCount > 0 && (
                <span className="text-ui-micro text-muted-foreground">
                  · {charCount} 字
                </span>
              )}
            </div>
          </div>

          <CollapsibleTrigger asChild>
            <Button
              variant="ghost"
              size="xs"
              className="h-6 px-2 gap-1 text-muted-foreground hover:text-foreground cursor-pointer text-ui-micro"
            >
              <span>{open ? "收起思考" : "查看思考过程"}</span>
              {open ? <ChevronUp className="size-3" /> : <ChevronDown className="size-3" />}
            </Button>
          </CollapsibleTrigger>
        </div>

        <CollapsibleContent>
          <div
            ref={scrollRef}
            className="px-3.5 pb-3 max-h-48 overflow-y-auto text-ui-micro font-mono text-muted-foreground leading-relaxed whitespace-pre-wrap border-t border-border/30 pt-2"
          >
            {thinking || (
              <div className="flex items-center gap-2 py-2 text-primary/70 animate-pulse">
                <Sparkles className="size-3" />
                <span>正在分析剧本情节冲突、机位景别、动作神态与运镜节奏...</span>
              </div>
            )}
          </div>
        </CollapsibleContent>
      </Collapsible>
    </div>
  )
}
