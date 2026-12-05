import * as React from "react"
import { GitBranch, Layers } from "lucide-react"

import { mediaObjectUrl, type MediaRole } from "@/api/actions"
import { Badge } from "@/components/ui/badge"
import type { AssetMediaIndex, RegistryIdentity, RegistryLook } from "@/types"

/** 与 `asset_media.build_ref_plan` 的槽位顺序一致（读侧展示用，不参与任何写判定） */
const SLOT_ROLE_ORDER: MediaRole[] = [
  "appearance",
  "state_view",
  "full_body_proportion",
  "three_quarter",
  "side",
  "back",
  "location",
  "location_reverse",
  "location_high",
  "prop_form",
  "crowd_uniform",
  "first_frame",
  "last_frame",
  "master_sheet",
]

const ROLE_LABEL: Partial<Record<MediaRole, string>> = {
  appearance: "外观母图",
  state_view: "状态视图",
  full_body_proportion: "全身比例",
  three_quarter: "四分之三侧",
  side: "侧面",
  back: "背面",
  location: "场景",
  location_reverse: "180° 反打",
  location_high: "高位俯瞰",
  prop_form: "道具形态",
  crowd_uniform: "群像制式",
  first_frame: "首帧",
  last_frame: "尾帧",
  master_sheet: "拼版母图",
}

export interface RefPlanPreviewSlot {
  slot: number
  name: string
  look_uid: string
  look_id: string | null
  role: MediaRole
  lineage: "parent" | "face_ref" | null
  costume_look_uid?: string | null
  media_id: string
  version: number
  video_ready: boolean
  file: string
}

export interface RefPlanPreviewDropped {
  look_uid: string
  role: MediaRole
  reason: string
}

export interface RefPlanPreviewData {
  route: "reference" | "frame"
  slots: RefPlanPreviewSlot[]
  /** 出片模型槽位上限；后端未透出时为空，前端不自行编造数字 */
  budget?: number | null
  dropped: RefPlanPreviewDropped[]
}

/**
 * 从 registry + media_index 派生造型的 ref_plan 只读预览。
 * 槽位/血统/角色/丢弃原因都直接读真源条目；video_ready 只透传条目字段。
 */
export function deriveRefPlanPreview(
  look: RegistryLook,
  looks: RegistryLook[],
  mediaIndex: AssetMediaIndex,
): RefPlanPreviewData {
  const chain: Array<{
    uid: string
    name: string
    lookId: string | null
    lineage: "parent" | "face_ref" | null
  }> = [{ uid: look.uid, name: look.label || look.look_id, lookId: look.look_id, lineage: null }]
  const pushLook = (uid: string | null | undefined, lineage: "parent" | "face_ref") => {
    if (!uid || chain.some((item) => item.uid === uid)) return
    const ref = looks.find((item) => item.uid === uid)
    if (!ref) return
    chain.push({ uid: ref.uid, name: ref.label || ref.look_id, lookId: ref.look_id, lineage })
  }
  pushLook(look.parent_uid, "parent")
  pushLook(look.face_ref_uid, "face_ref")

  const slots: RefPlanPreviewSlot[] = []
  const dropped: RefPlanPreviewDropped[] = []
  for (const member of chain) {
    const roleMap = mediaIndex[member.uid] || {}
    for (const role of SLOT_ROLE_ORDER) {
      for (const entry of roleMap[role] || []) {
        if (entry.status === "approved" && entry.integrity === "ok" && entry.file) {
          slots.push({
            slot: slots.length + 1,
            name: member.name,
            look_uid: member.uid,
            look_id: member.lookId,
            role,
            lineage: member.lineage,
            costume_look_uid: look.costume_look_uid ?? null,
            media_id: entry.media_id,
            version: entry.version,
            video_ready: Boolean(entry.video_ready),
            file: entry.file,
          })
          continue
        }
        if (entry.status === "rejected" || entry.status === "stale" || entry.integrity !== "ok") {
          dropped.push({
            look_uid: member.uid,
            role,
            reason:
              entry.integrity !== "ok" ? `完整性 ${entry.integrity}` : `状态 ${entry.status}`,
          })
        }
      }
    }
  }

  const route: RefPlanPreviewData["route"] = slots.some(
    (slot) => slot.role === "first_frame" || slot.role === "last_frame",
  )
    ? "frame"
    : "reference"
  return { route, slots, dropped }
}

export interface RefPlanPreviewProps {
  look: RegistryLook
  looks: RegistryLook[]
  mediaIndex: AssetMediaIndex
  identity?: RegistryIdentity | null
  /** 后端直出 ref_plan 时优先使用；缺省按 registry + media_index 派生 */
  plan?: RefPlanPreviewData
  /** 项目路径：透传给 mediaObjectUrl 生成 /assets/objects 多项目请求参数 */
  project?: string
}

/**
 * 造型详情的 ref_plan 预览：slot / lineage / role / budget / dropped。
 * 纯只读视图，不推导 video_ready，也不生成任何 legacy ref 地址。
 */
export function RefPlanPreview({
  look,
  looks,
  mediaIndex,
  identity,
  plan,
  project,
}: RefPlanPreviewProps) {
  const data = React.useMemo(
    () => plan ?? deriveRefPlanPreview(look, looks, mediaIndex),
    [plan, look, looks, mediaIndex],
  )

  return (
    <div className="rounded-lg border border-border/60 bg-muted/10 p-2.5 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <div className="flex items-center gap-1.5 text-ui-micro font-medium text-foreground">
          <GitBranch className="size-3 text-muted-foreground" />
          <span>ref_plan 预览</span>
          <Badge variant="outline" size="sm" className="font-mono">
            {data.route}
          </Badge>
          {identity ? (
            <Badge variant="secondary" size="sm">
              {identity.canonical_name}
            </Badge>
          ) : null}
        </div>
        <span className="text-ui-micro font-mono text-muted-foreground">
          {`预算 ${data.slots.length}${data.budget != null ? ` / ${data.budget}` : "（上限以出片模型为准）"}`}
        </span>
      </div>

      {data.slots.length === 0 ? (
        <div className="rounded border border-dashed border-border/60 px-2 py-2 text-ui-micro text-muted-foreground">
          暂无可用参考图
        </div>
      ) : (
        <div className="space-y-1">
          {data.slots.map((slot) => (
            <div
              key={`${slot.look_uid}-${slot.role}-${slot.media_id}`}
              className="flex items-center gap-2 rounded border border-border/50 bg-background/70 px-2 py-1 text-ui-micro"
            >
              <Badge variant="outline" size="sm" className="font-mono">
                {`#${slot.slot}`}
              </Badge>
              {slot.file ? (
                <img
                  src={mediaObjectUrl(slot.file, project)}
                  alt={slot.name}
                  className="size-7 rounded object-cover border border-border/60 bg-background shrink-0"
                />
              ) : (
                <span className="size-7 rounded border border-dashed border-border/60 shrink-0" />
              )}
              <span className="truncate min-w-0 flex-1">{slot.name}</span>
              <Badge variant="secondary" size="sm">
                {ROLE_LABEL[slot.role] || slot.role}
              </Badge>
              {slot.lineage ? (
                <Badge variant="info" size="sm">
                  {slot.lineage}
                </Badge>
              ) : null}
              {slot.costume_look_uid ? (
                <Badge variant="outline" size="sm" className="font-mono">
                  {`服饰 ${slot.costume_look_uid}`}
                </Badge>
              ) : null}
              <span className="font-mono text-muted-foreground">{`v${slot.version}`}</span>
              <Badge variant={slot.video_ready ? "success" : "secondary"} size="sm">
                {slot.video_ready ? "已就绪" : "未就绪"}
              </Badge>
            </div>
          ))}
        </div>
      )}

      {data.dropped.length > 0 ? (
        <div className="space-y-1">
          <div className="flex items-center gap-1 text-ui-micro text-muted-foreground">
            <Layers className="size-3" />
            <span>{`未入槽（dropped · ${data.dropped.length}）`}</span>
          </div>
          {data.dropped.map((item, index) => (
            <div
              key={`${item.look_uid}-${item.role}-${index}`}
              className="flex items-center gap-2 rounded border border-destructive/30 bg-destructive/5 px-2 py-1 text-ui-micro text-destructive"
            >
              <span className="font-mono">{item.role}</span>
              <span className="truncate">{item.reason}</span>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  )
}