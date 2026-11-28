import * as React from "react"
import { AlertTriangle, Check, ShieldCheck, X } from "lucide-react"
import { toast } from "sonner"

import { api, mediaObjectUrl, type MediaRole } from "@/api/actions"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Spinner } from "@/components/ui/spinner"
import { Textarea } from "@/components/ui/textarea"
import type { AssetMediaItemResponse } from "@/types"

const PROVIDER_POLICY_HINT: Record<string, { tone: "info" | "warning" | "destructive"; text: string }> = {
  unknown: { tone: "warning", text: "provider_policy=unknown：审图时需确认版权/真人脸来源" },
  anime: { tone: "info", text: "anime：二次元生成，可直接作为视频参考" },
  real_face_authorized: { tone: "info", text: "real_face_authorized：已授权真人脸" },
  real_face_unauthorized: { tone: "destructive", text: "real_face_unauthorized：未授权真人脸，禁止入参考槽" },
  trusted_model_output: { tone: "info", text: "trusted_model_output：来自受信模型输出" },
}

type Decision = "approve" | "reject"

export interface MediaReviewDialogProps {
  open: boolean
  project: string
  lookUid: string
  role: MediaRole
  entry: AssetMediaItemResponse | null
  expectedRegistryRevision?: number
  onOpenChange: (open: boolean) => void
  onReviewed?: () => Promise<void> | void
}

/**
 * 审图弹窗：原图 / 元数据 / provider_policy 提示 / dHash 比对结果；
 * 通过或驳回都只调 `POST /api/assets/review`，写判定全在服务端。
 */
export function MediaReviewDialog({
  open,
  project,
  lookUid,
  role,
  entry,
  expectedRegistryRevision,
  onOpenChange,
  onReviewed,
}: MediaReviewDialogProps) {
  const [reason, setReason] = React.useState("")
  const [pending, setPending] = React.useState<Decision | null>(null)
  const [error, setError] = React.useState("")

  React.useEffect(() => {
    if (!open) {
      setReason("")
      setPending(null)
      setError("")
    }
  }, [open])

  if (!entry) return null

  const policy = PROVIDER_POLICY_HINT[entry.provider_policy || "unknown"]
  const dhashNote = reviewComparisonNote(entry)

  const submit = async (decision: Decision) => {
    setPending(decision)
    setError("")
    try {
      await api.reviewAssetMedia(project, {
        lookUid,
        mediaId: entry.media_id,
        decision,
        role,
        reason: reason.trim(),
        expectedSha256: entry.sha256,
        expectedRegistryRevision,
      })
      toast.success(decision === "approve" ? "已通过该媒体" : "已驳回该媒体")
      await onReviewed?.()
      onOpenChange(false)
    } catch (err) {
      const message = err instanceof Error ? err.message : "审图失败"
      setError(message)
      toast.error(message)
    } finally {
      setPending(null)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span>审图</span>
            <Badge variant="outline" size="sm" className="font-mono">
              {entry.media_id}
            </Badge>
            <Badge variant="secondary" size="sm">
              {role}
            </Badge>
          </DialogTitle>
          <DialogDescription>原图与内容寻址元数据；通过/驳回只走 v2 媒体 API。</DialogDescription>
        </DialogHeader>

        <div className="grid grid-cols-1 md:grid-cols-[240px_1fr] gap-4">
          <div className="rounded-lg border border-border/70 bg-muted/20 overflow-hidden">
            {entry.file ? (
              <img
                src={mediaObjectUrl(entry.file)}
                alt={`${lookUid}-${role}`}
                className="w-full aspect-square object-cover"
              />
            ) : (
              <div className="aspect-square flex items-center justify-center text-ui-micro text-muted-foreground">
                对象文件缺失
              </div>
            )}
          </div>

          <div className="space-y-2 text-ui-micro">
            <div className="grid grid-cols-2 gap-x-3 gap-y-1">
              <MetaRow label="look_uid" value={lookUid} mono />
              <MetaRow label="版本" value={`v${entry.version}`} />
              <MetaRow label="状态" value={entry.status} />
              <MetaRow label="完整性" value={entry.integrity} tone={entry.integrity === "ok" ? "success" : "destructive"} />
              <MetaRow label="画幅" value={entry.aspect_ratio || "—"} />
              <MetaRow label="video_ready" value={entry.video_ready ? "true" : "false"} tone={entry.video_ready ? "success" : "secondary"} />
            </div>
            <div className="rounded border border-border/50 bg-muted/15 p-2 space-y-1">
              <div className="text-muted-foreground">sha256</div>
              <div className="font-mono break-all">{entry.sha256}</div>
            </div>
            {policy ? (
              <div
                className={`flex items-start gap-1.5 rounded border p-2 ${
                  policy.tone === "destructive"
                    ? "border-destructive/40 bg-destructive/5 text-destructive"
                    : policy.tone === "warning"
                      ? "border-destructive/25 bg-destructive/5 text-destructive-strong"
                      : "border-border/50 bg-muted/15 text-muted-foreground"
                }`}
              >
                {policy.tone === "destructive" || policy.tone === "warning" ? (
                  <AlertTriangle className="size-3 shrink-0 mt-0.5" />
                ) : (
                  <ShieldCheck className="size-3 shrink-0 mt-0.5" />
                )}
                <span>{policy.text}</span>
              </div>
            ) : null}
            <div className="rounded border border-border/50 bg-muted/15 p-2 text-muted-foreground">
              {`dHash 比对：${dhashNote}`}
            </div>
            {entry.integrity === "ok" ? null : (
              <div className="rounded border border-destructive/40 bg-destructive/5 p-2 text-destructive">
                对象文件完整性异常，必须先 repair 或重新上传。
              </div>
            )}
          </div>
        </div>

        <Textarea
          aria-label="审图理由"
          placeholder="驳回理由（可空）"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          className="min-h-16 text-ui-micro"
        />

        {error ? <div className="text-ui-micro text-destructive">{error}</div> : null}

        <DialogFooter className="gap-2">
          <Button
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={pending !== null}
            className="cursor-pointer gap-1"
          >
            <X className="size-3.5" />
            <span>关闭</span>
          </Button>
          <Button
            variant="destructive"
            onClick={() => void submit("reject")}
            disabled={pending !== null}
            className="cursor-pointer gap-1"
          >
            {pending === "reject" ? <Spinner className="size-3.5" /> : <X className="size-3.5" />}
            <span>驳回</span>
          </Button>
          <Button
            onClick={() => void submit("approve")}
            disabled={pending !== null}
            className="cursor-pointer gap-1"
          >
            {pending === "approve" ? <Spinner className="size-3.5" /> : <Check className="size-3.5" />}
            <span>通过</span>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function MetaRow({
  label,
  value,
  mono,
  tone,
}: {
  label: string
  value: string
  mono?: boolean
  tone?: "success" | "secondary" | "destructive"
}) {
  return (
    <div className="flex items-center justify-between gap-2 border-b border-border/40 py-0.5">
      <span className="text-muted-foreground">{label}</span>
      {tone ? (
        <Badge variant={tone} size="sm" className={mono ? "font-mono" : undefined}>
          {value}
        </Badge>
      ) : (
        <span className={mono ? "font-mono text-foreground break-all text-right" : "text-foreground"}>
          {value}
        </span>
      )}
    </div>
  )
}

/** AR5 dHash 结果只透传后端字段；没有对比数据就明说，不在前端算相似度。 */
function reviewComparisonNote(entry: AssetMediaItemResponse): string {
  const extra = entry as AssetMediaItemResponse & {
    dhash_distance?: number | null
    dhash_duplicate?: boolean | null
  }
  if (typeof extra.dhash_distance === "number") {
    return `dHash 距离 ${extra.dhash_distance}${extra.dhash_duplicate ? "（疑似重复）" : ""}`
  }
  if (extra.dhash_duplicate === true) return "疑似重复对象"
  return "无对比数据（当前响应未带 dHash 结果）"
}