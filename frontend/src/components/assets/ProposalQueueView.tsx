import * as React from "react"
import { toast } from "@/components/ui/sonner"

import { api } from "@/api/actions"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import type { RegistryProposal } from "@/types"

const KIND_LABEL: Record<RegistryProposal["kind"], string> = {
  new_identity: "新身份",
  new_look: "新造型",
  merge: "身份合并",
  name: "别名/称号",
  kind_change: "类别变更",
}

export interface ProposalQueueViewProps {
  project: string
  revision: number
  proposals: RegistryProposal[]
  onResolved?: (newRevision: number) => Promise<void> | void
}

interface ProposalGroupBucket {
  key: string
  groupId: string | null
  items: RegistryProposal[]
}

/**
 * 提取提案队列：支持按 `group_id` 整组采纳；`kind_change` 显式标记「仅人工」并禁用自动通过。
 */
export function ProposalQueueView({
  project,
  revision,
  proposals,
  onResolved,
}: ProposalQueueViewProps) {
  const [busyKey, setBusyKey] = React.useState<string | null>(null)

  const groups = React.useMemo<ProposalGroupBucket[]>(() => {
    const byGroup = new Map<string, ProposalGroupBucket>()
    for (const p of proposals) {
      const bucketKey = p.group_id ? `grp:${p.group_id}` : `single:${p.proposal_key}`
      let bucket = byGroup.get(bucketKey)
      if (!bucket) {
        bucket = { key: bucketKey, groupId: p.group_id ?? null, items: [] }
        byGroup.set(bucketKey, bucket)
      }
      bucket.items.push(p)
    }
    return Array.from(byGroup.values())
  }, [proposals])

  const handleResolveGroup = async (bucket: ProposalGroupBucket, decision: "accepted" | "rejected") => {
    const actionable = bucket.items.filter((p) => p.status === "proposed" && p.kind !== "kind_change")
    if (actionable.length === 0) return
    setBusyKey(bucket.key)
    try {
      const res = await api.resolveAssetProposals(project, {
        expected_revision: revision,
        proposal_keys: actionable.map((p) => p.proposal_key),
        decision,
      })
      toast.success(decision === "accepted" ? "已整组采纳提案" : "已拒绝提案")
      await onResolved?.(res.revision)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err))
    } finally {
      setBusyKey(null)
    }
  }

  const handleMarkDistinct = async (proposal: RegistryProposal) => {
    const payload = proposal.payload || {}
    const sourceId = String(payload.source_entity_id || "")
    const targetId = String(payload.target_entity_id || "")
    if (!sourceId || !targetId) {
      toast.error("提案缺少待对比实体编号")
      return
    }
    setBusyKey(proposal.proposal_key)
    try {
      const res = await api.mutateAssets(project, {
        expected_revision: revision,
        ops: [
          {
            op: "add_distinct_from",
            entity_id: sourceId,
            other_entity_id: targetId,
            reason: "proposal_marked_distinct",
          },
          {
            op: "set_proposal",
            proposal_key: proposal.proposal_key,
            status: "rejected",
          },
        ],
      })
      toast.success("已标记为不同人并写入 distinct_from")
      await onResolved?.(res.revision)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err))
    } finally {
      setBusyKey(null)
    }
  }

  if (proposals.length === 0) {
    return (
      <div className="rounded-xl border border-dashed p-8 text-center text-ui-label text-muted-foreground">
        暂无待处理的增量提取提案
      </div>
    )
  }

  return (
    <div className="space-y-3">
      {groups.map((bucket) => {
        const hasKindChange = bucket.items.some((p) => p.kind === "kind_change")
        const hasProposed = bucket.items.some((p) => p.status === "proposed")
        const isGroupBusy = busyKey === bucket.key
        return (
          <div
            key={bucket.key}
            className="rounded-xl border border-border/80 bg-card p-4 space-y-2.5 shadow-2xs"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/40 pb-2">
              <div className="flex items-center gap-2 text-ui-label font-medium">
                <span>{bucket.groupId ? `提案组 · ${bucket.groupId}` : "单条提案"}</span>
                <Badge variant="secondary" size="sm" className="text-ui-micro">
                  {bucket.items.length} 条
                </Badge>
                {hasKindChange ? (
                  <Badge variant="destructive" size="sm" className="text-ui-micro">
                    仅人工
                  </Badge>
                ) : null}
              </div>

              {hasProposed && !hasKindChange ? (
                <div className="flex items-center gap-1.5">
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={isGroupBusy}
                    onClick={() => void handleResolveGroup(bucket, "rejected")}
                    className="h-7 cursor-pointer"
                  >
                    拒绝
                  </Button>
                  <Button
                    size="xs"
                    variant="default"
                    disabled={isGroupBusy}
                    onClick={() => void handleResolveGroup(bucket, "accepted")}
                    className="h-7 gap-1 cursor-pointer"
                  >
                    {isGroupBusy ? <Spinner className="size-3" /> : null}
                    {bucket.items.length > 1 ? "整组采纳" : "采纳提案"}
                  </Button>
                </div>
              ) : null}
            </div>

            <div className="space-y-2">
              {bucket.items.map((p) => {
                const payload = p.payload || {}
                const title =
                  String(
                    payload.canonical_name ||
                      payload.label ||
                      payload.text ||
                      payload.entity_id ||
                      p.proposal_key,
                  )
                return (
                  <div
                    key={p.proposal_key}
                    className="rounded-lg border border-border/50 bg-muted/15 px-3 py-2 flex flex-col gap-1 text-ui-micro"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 font-medium text-foreground">
                        <Badge variant="outline" size="sm" className="font-mono">
                          {KIND_LABEL[p.kind]}
                        </Badge>
                        <span>{title}</span>
                        {p.kind === "kind_change" ? (
                          <Badge variant="destructive" size="sm">
                            仅人工
                          </Badge>
                        ) : null}
                      </div>
                      <Badge
                        variant={
                          p.status === "accepted"
                            ? "success"
                            : p.status === "rejected"
                              ? "destructive"
                              : "secondary"
                        }
                        size="sm"
                      >
                        {p.status}
                      </Badge>
                    </div>
                    {p.evidence ? (
                      <p className="text-muted-foreground">依据：{p.evidence}</p>
                    ) : null}
                    {p.kind === "merge" &&
                    p.status === "proposed" &&
                    payload.source_entity_id &&
                    payload.target_entity_id ? (
                      <div className="flex items-center justify-end pt-1">
                        <Button
                          size="xs"
                          variant="outline"
                          disabled={isGroupBusy || busyKey === p.proposal_key}
                          onClick={() => void handleMarkDistinct(p)}
                          className="h-6 cursor-pointer"
                        >
                          {busyKey === p.proposal_key ? <Spinner className="size-3" /> : null}
                          标记为不同人
                        </Button>
                      </div>
                    ) : null}
                    {p.kind === "kind_change" ? (
                      <p className="text-destructive">
                        类别变更涉及跨模态/媒体结构，仅支持迁移脚本或人工在注册表处理。
                      </p>
                    ) : null}
                  </div>
                )
              })}
            </div>
          </div>
        )
      })}
    </div>
  )
}
