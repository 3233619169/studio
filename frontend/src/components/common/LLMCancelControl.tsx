import { Square } from "lucide-react"
import { Button } from "@/components/ui/button"
import type { LLMOperationStatus } from "@/hooks/useLLMOperation"

type Props = {
  active: boolean
  status: LLMOperationStatus
  statusText: string
  onCancel: () => void
}

export function LLMCancelControl({ active, status, statusText, onCancel }: Props) {
  if (!active && status !== "cancelled" && status !== "unconfirmed") return null
  return (
    <span className="inline-flex items-center gap-2">
      {active && (
        <Button
          type="button"
          variant="outline"
          size="icon"
          aria-label={status === "cancelling" ? "正在取消大模型请求" : "取消大模型请求"}
          title={status === "cancelling" ? "正在取消大模型请求" : "取消大模型请求"}
          disabled={status === "cancelling"}
          onClick={onCancel}
        >
          <Square className="size-3.5" />
        </Button>
      )}
      {statusText && (
        <span role="status" aria-live="polite" className="text-muted-foreground text-ui-label">
          {statusText}
        </span>
      )}
    </span>
  )
}
