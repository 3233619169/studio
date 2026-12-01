import * as React from "react"
import { ImageIcon } from "lucide-react"

import { mediaObjectUrl } from "@/api/actions"
import { Badge } from "@/components/ui/badge"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import type {
  AssetListItem,
  AssetMediaIndex,
  RegistryLook,
  ShotCastOverride,
  SubjectSlotModel,
} from "@/types"

export interface CastingErrorFinding {
  code?: string
  level?: string
  message: string
  entity_id?: string | null
  look_uid?: string | null
}

export interface SegmentSubjectsCastingBarProps {
  subjects: SubjectSlotModel[]
  frameMode: "reference" | "first_last"
  registryLooks: RegistryLook[]
  /** 本章资产清单：槽位头像优先取「选了哪张母图」，拿不到再回落到资产封面 */
  assetItems?: AssetListItem[]
  /** 媒体索引（按 look_uid → role），用于取已批准的外观母图与首/尾帧 */
  mediaIndex?: AssetMediaIndex
  errorFindings?: CastingErrorFinding[]
  onSubjectsChange: (next: SubjectSlotModel[]) => void
  onFrameModeChange: (next: "reference" | "first_last") => void
  /** 首尾帧上传：kind 即 role（first_frame / last_frame），绑定本段 frame_key */
  onUploadFrame?: (kind: "first_frame" | "last_frame", file: File) => void
}

/** 取一条可用媒体：拒绝/缺文件的都不算，避免把坏图当头像冒充 */
function usableMedia(entries?: AssetMediaItemResponseLike[]): string | null {
  if (!entries?.length) return null
  const usable = entries.find(
    (entry) => Boolean(entry.file) && entry.integrity !== "missing" && entry.status !== "rejected",
  )
  return usable?.file ? mediaObjectUrl(usable.file) : null
}

type AssetMediaItemResponseLike = {
  file?: string
  integrity?: string
  status?: string
}

/**
 * 槽位头像：先按 look_uid 取「外观母图」，再退到资产卡封面。
 * 都没有就返回 null，由调用方画首字/图标占位——不拿参考图冒充该造型。
 */
function subjectAvatar(
  subj: SubjectSlotModel,
  assetItems: AssetListItem[] | undefined,
  mediaIndex: AssetMediaIndex | undefined,
): string | null {
  const lookMap = subj.look_uid && mediaIndex ? mediaIndex[subj.look_uid] : undefined
  if (lookMap) {
    const fromAppearance = usableMedia(lookMap.appearance)
    if (fromAppearance) return fromAppearance
    const anyRole = Object.values(lookMap).flat()
    const fromAnyRole = usableMedia(anyRole)
    if (fromAnyRole) return fromAnyRole
  }
  const item = assetItems?.find(
    (asset) => asset.code === subj.entity_id || asset.name === (subj.name || subj.entity_id),
  )
  return item?.image_url ? item.image_url : null
}

/**
 * 分镜段默认主体造型条：修改默认造型时保持并更新稳定的 `look_uid`，展示 `look_id · label`。
 *
 * v2（对标可灵 / 即梦）：
 * - 每个 `Image {slot}` 胶囊旁带 20×20 主体头像，视觉上直连「@Image 1」；
 * - `frame_mode = first_last` 时露出首帧 ↔ 尾帧双槽位指示卡，明说按首/尾帧编译。
 */
export function SegmentSubjectsCastingBar({
  subjects,
  frameMode,
  registryLooks,
  assetItems,
  mediaIndex,
  errorFindings = [],
  onSubjectsChange,
  onFrameModeChange,
  onUploadFrame,
}: SegmentSubjectsCastingBarProps) {
  // hooks 必须在任何提前 return 之前：空 subjects 直接 return null 时，
  // 下次有 subjects 就会多调用一个 useMemo，React 会报 hooks 数量变化。
  const looksByEntity = React.useMemo(() => {
    const map = new Map<string, RegistryLook[]>()
    for (const lk of registryLooks) {
      if (lk.status === "retired") continue
      const arr = map.get(lk.entity_id) || []
      arr.push(lk)
      map.set(lk.entity_id, arr)
    }
    return map
  }, [registryLooks])

  const avatars = React.useMemo(() => {
    const map = new Map<string, string | null>()
    for (const subj of subjects) {
      map.set(`${subj.entity_id}-${subj.slot}`, subjectAvatar(subj, assetItems, mediaIndex))
    }
    return map
  }, [subjects, assetItems, mediaIndex])

  /** 首/尾帧从媒体索引里取：有就显示真帧，没有就显示虚线空槽（不假装已备好） */
  const frameSlots = React.useMemo(() => {
    let first: string | null = null
    let last: string | null = null
    if (mediaIndex) {
      for (const subj of subjects) {
        const lookMap = subj.look_uid ? mediaIndex[subj.look_uid] : undefined
        if (!lookMap) continue
        first = first || usableMedia(lookMap.first_frame)
        last = last || usableMedia(lookMap.last_frame)
      }
    }
    return { first, last }
  }, [subjects, mediaIndex])

  if (subjects.length === 0) return null

  return (
    <div className="rounded-md border border-border/70 bg-muted/20 p-2.5 space-y-2 text-ui-micro">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium text-foreground">本段默认出场造型 (subjects)</span>
        <div className="flex items-center gap-1.5">
          <span className="text-muted-foreground">出片路由:</span>
          <Select value={frameMode} onValueChange={(v) => onFrameModeChange(v as "reference" | "first_last")}>
            <SelectTrigger aria-label="本段出片路由" className="h-6 px-2 text-ui-micro w-32">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="reference">reference（参考图）</SelectItem>
              <SelectItem value="first_last">first_last（首尾帧）</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* 首尾帧双槽位：把抽象的 frame_mode 变成一张看得懂的「首帧 ↔ 尾帧」指示卡 */}
      {frameMode === "first_last" ? (
        <div
          aria-label="首尾帧双槽位"
          className="flex flex-wrap items-center gap-2 rounded-md border border-info/30 bg-info/5 px-2 py-1.5"
        >
          <FrameSlot label="首帧" en="First Frame" url={frameSlots.first} kind="first_frame" onUploadFrame={onUploadFrame} />
          <span aria-hidden className="h-px w-6 bg-info/40" />
          <FrameSlot label="尾帧" en="Last Frame" url={frameSlots.last} kind="last_frame" onUploadFrame={onUploadFrame} />
          <span className="min-w-0 flex-1 text-ui-micro leading-relaxed text-muted-foreground">
            尾帧可选：优先用上一段已过审尾帧（frame_key 绑定上一段），没有则单首帧出片；中间镜头仍按参考图约束。
          </span>
        </div>
      ) : null}

      {errorFindings.length > 0 ? (
        <div className="rounded border border-destructive/40 bg-destructive/10 px-2.5 py-1.5 space-y-0.5 text-destructive">
          {errorFindings.map((f, idx) => (
            <div key={idx} className="font-mono">
              {`[${f.code || "casting.error"}]`}
              {f.entity_id ? ` entity=${f.entity_id}` : ""}
              {f.look_uid ? ` look_uid=${f.look_uid}` : ""}
              {` — ${f.message}`}
            </div>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap gap-2">
        {subjects.map((subj, idx) => {
          const entityLooks = looksByEntity.get(subj.entity_id) || []
          const hasErr = errorFindings.some(
            (f) => f.entity_id === subj.entity_id || (subj.look_uid && f.look_uid === subj.look_uid),
          )
          const avatar = avatars.get(`${subj.entity_id}-${subj.slot}`) ?? null
          const displayName = subj.name || subj.entity_id
          const initial = (displayName || "?").trim().slice(0, 1).toUpperCase()
          const entityCode = subj.entity_id.startsWith("ENT-") ? subj.entity_id.slice(4) : subj.entity_id
          const traits = assetItems?.find(
            (asset) => asset.code === entityCode || asset.code === subj.entity_id || asset.name === subj.name,
          )?.traits ?? []
          return (
            <div
              key={`${subj.entity_id}-${subj.slot}`}
              className={`rounded border px-1.5 py-1 flex items-center gap-1.5 ${
                hasErr ? "border-destructive bg-destructive/5" : "border-border/60 bg-card"
              }`}
            >
              {/* @Image 1 的视觉锚点：头像 + 槽位号，读提示词时能一眼对上人 */}
              <span className="relative inline-flex size-5 shrink-0 items-center justify-center overflow-hidden rounded-sm border border-border/60 bg-muted">
                {avatar ? (
                  <img src={avatar} alt={`${displayName} 造型缩略图`} className="size-full object-cover" />
                ) : (
                  <span className="text-ui-micro font-semibold leading-none text-muted-foreground">{initial}</span>
                )}
              </span>
              <Badge variant="outline" size="sm" className="font-mono">
                {`Image ${subj.slot}`}
              </Badge>
              <span className="font-medium text-foreground">{displayName}</span>
              {entityLooks.length > 0 ? (
                <Select
                  value={subj.look_uid || ""}
                  onValueChange={(uid) => {
                    const picked = entityLooks.find((l) => l.uid === uid)
                    const next = subjects.map((item, i) =>
                      i === idx
                        ? {
                            ...item,
                            look_uid: uid,
                            look_id: picked?.look_id ?? item.look_id ?? null,
                          }
                        : item,
                    )
                    onSubjectsChange(next)
                  }}
                >
                  <SelectTrigger
                    aria-label={`槽位 ${subj.slot} 默认 look`}
                    className="h-6 px-2 text-ui-micro min-w-32"
                  >
                    <SelectValue placeholder={subj.look_id || "选择造型"} />
                  </SelectTrigger>
                  <SelectContent>
                    {entityLooks.map((lk) => (
                      <SelectItem key={lk.uid} value={lk.uid}>
                        {`${lk.look_id} · ${lk.label}`}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : (
                <span className="font-mono text-muted-foreground">
                  {subj.look_id || (subj.text_only ? "text_only" : subj.entity_id)}
                </span>
              )}
              {traits.length > 0 ? (
                <span className="inline-flex flex-wrap items-center gap-1">
                  {traits.slice(0, 2).map((trait) => (
                    <Badge key={trait.trait_id} variant="outline" size="sm" className="border-info/30 bg-info/10 text-info-strong">
                      {trait.label_cn}{trait.requires_full_body ? " R2全身" : ""}
                    </Badge>
                  ))}
                  {traits.length > 2 ? <span className="text-muted-foreground">+{traits.length - 2}</span> : null}
                </span>
              ) : null}
            </div>
          )
        })}
      </div>
    </div>
  )
}

/** 首/尾帧槽位：有真帧就铺图（带替换入口），空槽给上传按钮——不假装已备好 */
function FrameSlot({
  label,
  en,
  url,
  kind,
  onUploadFrame,
}: {
  label: string
  en: string
  url: string | null
  kind: "first_frame" | "last_frame"
  onUploadFrame?: (kind: "first_frame" | "last_frame", file: File) => void
}) {
  const inputRef = React.useRef<HTMLInputElement>(null)
  return (
    <span className="flex items-center gap-1.5">
      <span
        className={`relative flex h-7 w-12 shrink-0 items-center justify-center overflow-hidden rounded-sm border ${
          url ? "border-info/40 bg-stage" : "border-dashed border-border bg-background/60"
        }`}
      >
        {url ? (
          <img src={url} alt={`${label}参考图`} className="size-full object-cover" />
        ) : (
          <ImageIcon className="size-3 text-muted-foreground" aria-hidden />
        )}
      </span>
      <span className="flex flex-col leading-tight">
        <span className="text-foreground font-medium">{label}</span>
        {onUploadFrame ? (
          <>
            <input
              ref={inputRef}
              type="file"
              accept="image/*"
              className="hidden"
              aria-label={`上传${label}`}
              onChange={(event) => {
                const file = event.target.files?.[0]
                if (file) onUploadFrame(kind, file)
                event.target.value = ""
              }}
            />
            <button
              type="button"
              onClick={() => inputRef.current?.click()}
              className="font-mono text-ui-micro text-info-strong hover:underline"
            >
              {url ? `${en} · 替换` : `上传${label}`}
            </button>
          </>
        ) : (
          <span className="font-mono text-ui-micro text-muted-foreground">{url ? en : `${en} · 未备图`}</span>
        )}
      </span>
    </span>
  )
}

export interface ShotCastOverridesEditorProps {
  shotNo: number
  subjects: SubjectSlotModel[]
  overrides: ShotCastOverride[]
  registryLooks: RegistryLook[]
  errorFindings?: CastingErrorFinding[]
  onChange: (next: ShotCastOverride[]) => void
}

/**
 * 逐镜 cast_overrides 下拉：清楚区分「默认 look / 本镜覆盖」，请求载荷只用 entity_id + look_uid。
 */
export function ShotCastOverridesEditor({
  shotNo,
  subjects,
  overrides,
  registryLooks,
  errorFindings = [],
  onChange,
}: ShotCastOverridesEditorProps) {
  const looksByEntity = React.useMemo(() => {
    const map = new Map<string, RegistryLook[]>()
    for (const lk of registryLooks) {
      if (lk.status === "retired") continue
      const arr = map.get(lk.entity_id) || []
      arr.push(lk)
      map.set(lk.entity_id, arr)
    }
    return map
  }, [registryLooks])

  const editableSubjects = subjects.filter((s) => (looksByEntity.get(s.entity_id) || []).length > 0)
  if (editableSubjects.length === 0) return null

  return (
    <div className="rounded border border-border/50 bg-muted/15 px-2.5 py-1.5 space-y-1.5 text-ui-micro">
      <div className="flex items-center justify-between text-muted-foreground">
        <span>{`镜 ${shotNo} · 造型覆写 (默认 look / 本镜覆盖)`}</span>
        {overrides.length > 0 ? (
          <Badge variant="secondary" size="sm">
            {`本镜覆盖 ×${overrides.length}`}
          </Badge>
        ) : (
          <span>全部跟随默认 look</span>
        )}
      </div>
      <div className="flex flex-wrap gap-2">
        {editableSubjects.map((subj) => {
          const entityLooks = looksByEntity.get(subj.entity_id) || []
          const currentOv = overrides.find((ov) => ov.entity_id === subj.entity_id)
          const defaultLook = entityLooks.find((l) => l.uid === subj.look_uid)
          const hasErr = errorFindings.some(
            (f) => f.entity_id === subj.entity_id && (currentOv ? f.look_uid === currentOv.look_uid : true),
          )
          return (
            <div
              key={subj.entity_id}
              className={`flex items-center gap-1.5 rounded border px-1.5 py-0.5 ${
                hasErr ? "border-destructive bg-destructive/5" : "border-border/50 bg-background"
              }`}
            >
              <span className="text-foreground font-medium">{subj.name || subj.entity_id}</span>
              <Select
                value={currentOv ? currentOv.look_uid : "__default__"}
                onValueChange={(val) => {
                  const rest = overrides.filter((ov) => ov.entity_id !== subj.entity_id)
                  if (val === "__default__") {
                    onChange(rest)
                  } else {
                    onChange([
                      ...rest,
                      {
                        entity_id: subj.entity_id,
                        look_uid: val,
                        evidence: currentOv?.evidence || `镜 ${shotNo} 指定造型`,
                      },
                    ])
                  }
                }}
              >
                <SelectTrigger
                  aria-label={`镜 ${shotNo} ${subj.name || subj.entity_id} 造型覆盖`}
                  className="h-6 px-2 text-ui-micro min-w-36"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__default__">
                    {`默认 look (${defaultLook ? `${defaultLook.look_id} · ${defaultLook.label}` : subj.look_id || "未指定"})`}
                  </SelectItem>
                  {entityLooks.map((lk) => (
                    <SelectItem key={lk.uid} value={lk.uid}>
                      {`本镜覆盖: ${lk.look_id} · ${lk.label}`}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )
        })}
      </div>
    </div>
  )
}
