import * as React from "react"
import { Crown, Film, ImagePlus, Sparkles, Star, Upload } from "lucide-react"
import { toast } from "sonner"

import { api, mediaObjectUrl, type MediaRole } from "@/api/actions"
import { MediaReviewDialog } from "@/components/assets/MediaReviewDialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { assetViewRolesForKind } from "@/lib/novelFlow"
import { absoluteTimeLabel, relativeTimeLabel } from "@/lib/relativeTime"
import type {
  AssetMediaIndex,
  AssetMediaItemResponse,
  RegistryIdentity,
  RegistryLook,
} from "@/types"

const ROLE_LABEL: Record<MediaRole, string> = {
  appearance: "外观母图",
  state_view: "状态视图",
  location: "场景",
  location_reverse: "反向场景",
  full_body_proportion: "全身正面",
  three_quarter: "四分之三侧",
  back: "全身背面",
  side: "特征侧颜 (按需)",
  prop_form: "道具形态",
  crowd_uniform: "群像制式",
  first_frame: "首帧",
  last_frame: "尾帧",
  master_sheet: "拼版母图",
}

interface RoleGroup {
  key: string
  label: string
  roles: MediaRole[]
}

/** R2 固定分组：外观/状态、多视图参考、首尾帧、拼版母图；场景与道具单列一组避免不可见 */
const ROLE_GROUPS: RoleGroup[] = [
  { key: "body", label: "外观与状态", roles: ["appearance", "state_view"] },
  {
    key: "refs",
    label: "多视图参考",
    roles: ["full_body_proportion", "three_quarter", "side", "back", "location_reverse"],
  },
  { key: "frames", label: "首尾帧", roles: ["first_frame", "last_frame"] },
  { key: "sheet", label: "拼版母图", roles: ["master_sheet"] },
  { key: "scene_prop", label: "场景与道具", roles: ["location", "prop_form", "crowd_uniform"] },
]

/** 每个固定分组逐视角操作的顺序；首尾帧仍只保留既有媒体卡片，不新增生成入口。 */
const VIEW_ROLES_BY_GROUP_ORDER: Record<string, readonly MediaRole[]> = {
  body: ["appearance", "state_view"],
  refs: ["full_body_proportion", "three_quarter", "side", "back", "location_reverse"],
  sheet: ["master_sheet"],
  scene_prop: ["location", "prop_form", "crowd_uniform"],
}

const STATUS_VARIANT: Record<
  AssetMediaItemResponse["status"],
  "success" | "destructive" | "secondary" | "info"
> = {
  approved: "success",
  rejected: "destructive",
  stale: "destructive",
  superseded: "secondary",
  needs_review: "info",
}

type MediaEntryWithHero = AssetMediaItemResponse & { is_hero?: boolean }

export interface MediaGridProps {
  project: string
  identities: RegistryIdentity[]
  looks: RegistryLook[]
  mediaIndex: AssetMediaIndex
  onRefresh?: () => Promise<void> | void
  /** 造型详情附件（ref_plan 预览），由调用方注入，保持本组件只管媒体卡片 */
  renderPreview?: (look: RegistryLook) => React.ReactNode
  compact?: boolean
  initialLookUid?: string
  /** 按精确视角触发付费生成；未传时不渲染 AI 生成入口。 */
  onGenerateRole?: (look: RegistryLook, role: MediaRole) => Promise<void> | void
  generatingKey?: string | null
}

/**
 * v2 媒体工作台：按 role 分组展示内容寻址媒体，支持审图 / hero / 上传替换。
 * 所有写动作都走媒体 API，成功后重新拉 `/api/assets/list` 刷新 media_index。
 */
export function MediaGrid({
  project,
  identities,
  looks,
  mediaIndex,
  onRefresh,
  renderPreview,
  compact = false,
  initialLookUid,
  onGenerateRole,
  generatingKey = null,
}: MediaGridProps) {
  const [selectedUid, setSelectedUid] = React.useState<string>(initialLookUid ?? "")
  const [reviewTarget, setReviewTarget] = React.useState<{
    lookUid: string
    role: MediaRole
    entry: AssetMediaItemResponse
  } | null>(null)
  const [busyKey, setBusyKey] = React.useState<string | null>(null)
  const fileInputRef = React.useRef<HTMLInputElement | null>(null)
  const uploadTargetRef = React.useRef<{ lookUid: string; role: MediaRole } | null>(null)

  const selectedLook =
    looks.find((look) => look.uid === selectedUid) || looks[0] || null
  const identityOf = (look: RegistryLook) =>
    identities.find((identity) => identity.entity_id === look.entity_id) || null

  const mediaCountOf = (look: RegistryLook) => {
    const roleMap = mediaIndex[look.uid] || {}
    return Object.values(roleMap).reduce((total, entries) => total + (entries?.length || 0), 0)
  }

  const beginUpload = (lookUid: string, role: MediaRole) => {
    uploadTargetRef.current = { lookUid, role }
    fileInputRef.current?.click()
  }

  const handleUploadPicked = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    const target = uploadTargetRef.current
    event.target.value = ""
    uploadTargetRef.current = null
    if (!file || !target) return
    const key = `upload:${target.lookUid}:${target.role}`
    setBusyKey(key)
    try {
      await api.uploadAssetMedia(project, {
        file,
        lookUid: target.lookUid,
        role: target.role,
      })
      toast.success("已上传并入库，等待审图")
      await onRefresh?.()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "上传资产媒体失败")
    } finally {
      setBusyKey(null)
    }
  }

  const handleSetHero = async (lookUid: string, entry: AssetMediaItemResponse) => {
    const key = `hero:${entry.media_id}`
    setBusyKey(key)
    try {
      await api.setAssetHero(project, { lookUid, mediaId: entry.media_id })
      toast.success("已设为 hero")
      await onRefresh?.()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "设置 hero 失败")
    } finally {
      setBusyKey(null)
    }
  }

  if (looks.length === 0) {
    return (
      <div className="rounded-xl border border-dashed p-8 text-center text-ui-label text-muted-foreground">
        暂无 v2 内容寻址媒体记录
      </div>
    )
  }

  return (
    <div className={cn("flex gap-3", compact ? "flex-col" : "flex-col lg:flex-row")}>
      <input
        ref={fileInputRef}
        type="file"
        accept="image/*"
        className="hidden"
        data-testid="asset-media-upload-input"
        onChange={(event) => void handleUploadPicked(event)}
      />

      {/* 左栏：造型选择 */}
      {!compact ? (
      <div className="lg:w-56 shrink-0 rounded-xl border border-border/70 bg-card p-2 space-y-1 max-h-64 lg:max-h-none overflow-y-auto">
        {looks.map((look) => {
          const active = selectedLook?.uid === look.uid
          const count = mediaCountOf(look)
          return (
            <button
              key={look.uid}
              type="button"
              onClick={() => setSelectedUid(look.uid)}
              className={`w-full text-left px-2.5 py-1.5 rounded-lg border text-ui-micro transition cursor-pointer flex items-center justify-between gap-2 ${
                active
                  ? "border-primary bg-primary/10 text-foreground font-medium"
                  : "border-border/60 bg-card hover:bg-muted/40 text-muted-foreground"
              }`}
            >
              <span className="truncate">{`${look.look_id} · ${look.label}`}</span>
              <Badge variant="secondary" size="sm" className="font-mono shrink-0">
                {count}
              </Badge>
            </button>
          )
        })}
      </div>
      ) : null}

      {/* 右栏：选中造型的媒体分组 */}
      <div className="flex-1 min-w-0 space-y-2">
        {selectedLook ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <Film className="size-3.5 text-muted-foreground shrink-0" />
                <span className="text-ui-label font-semibold text-foreground truncate">
                  {`${selectedLook.look_id} · ${selectedLook.label}`}
                </span>
                <span className="font-mono text-ui-micro text-muted-foreground">
                  {selectedLook.uid}
                </span>
                {identityOf(selectedLook) ? (
                  <Badge variant="secondary" size="sm">
                    {identityOf(selectedLook)?.canonical_name}
                  </Badge>
                ) : null}
              </div>
              <span className="text-ui-micro text-muted-foreground">
                {`共 ${mediaCountOf(selectedLook)} 条媒体`}
              </span>
            </div>

            <div className="space-y-2">
              {ROLE_GROUPS.map((group) => {
                const roleMap = mediaIndex[selectedLook.uid] || {}
                const rows = group.roles.flatMap((role) =>
                  (roleMap[role] || []).map((entry) => ({ role, entry })),
                )
                const kind = identityOf(selectedLook)?.kind
                const groupRoleOrder = VIEW_ROLES_BY_GROUP_ORDER[group.key] ?? group.roles
                const allowedRoles = kind && kind !== "voice"
                  ? assetViewRolesForKind(kind).filter((role) => groupRoleOrder.includes(role))
                  : []
                // 新视角真源只收口可操作空槽；下方 rows 仍读取历史分组，旧视角有媒体时照常展示与审图。
                const primaryRole: MediaRole =
                  group.key === "scene_prop"
                    ? kind === "scene"
                      ? "location"
                      : kind === "prop"
                        ? "prop_form"
                        : "crowd_uniform"
                    : group.roles[0]
                const uploadKey = `upload:${selectedLook.uid}:${primaryRole}`
                return (
                  <section
                    key={group.key}
                    aria-label={group.label}
                    className="rounded-lg border border-border/60 bg-muted/10 p-2 space-y-1.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-ui-micro font-medium text-muted-foreground">
                        <span>{group.label}</span>
                        <span className="font-mono">{rows.length}</span>
                      </div>
                      <Button
                        size="xs"
                        variant="outline"
                        disabled={busyKey === uploadKey}
                        onClick={() => beginUpload(selectedLook.uid, primaryRole)}
                        className="h-6 gap-1 text-ui-micro cursor-pointer"
                      >
                        <Upload className="size-3" />
                        <span>{`上传 ${ROLE_LABEL[primaryRole]}`}</span>
                      </Button>
                    </div>

                    {group.key !== "frames" && allowedRoles.length > 0 ? (
                      <div className="space-y-1">
                        {allowedRoles.map((role) => {
                          const entries = roleMap[role] || []
                          const latest = entries[entries.length - 1]
                          const roleUploadKey = `upload:${selectedLook.uid}:${role}`
                          const roleGenerateKey = `generate:${selectedLook.uid}:${role}`
                          return (
                            <div
                              key={role}
                              className="flex flex-wrap items-center gap-1.5 rounded border border-border/50 bg-background/70 px-2 py-1 text-ui-micro"
                            >
                              <span className="min-w-0 flex-1 truncate font-medium text-foreground">
                                {`视角 · ${ROLE_LABEL[role]}`}
                              </span>
                              {role === "master_sheet" ? (
                                <Badge variant="outline" size="sm">slot_eligible=false · 只做审校不投视频</Badge>
                              ) : null}
                              <Badge variant={latest ? STATUS_VARIANT[latest.status] : "secondary"} size="sm">
                                {latest?.status ?? "未上传"}
                              </Badge>
                              <Button
                                size="xs"
                                variant="outline"
                                disabled={busyKey === roleUploadKey}
                                onClick={() => beginUpload(selectedLook.uid, role)}
                                className="h-6 cursor-pointer"
                              >
                                上传
                              </Button>
                              {onGenerateRole ? (
                                <Button
                                  size="xs"
                                  variant="ghost"
                                  disabled={generatingKey === roleGenerateKey}
                                  onClick={() => void onGenerateRole(selectedLook, role)}
                                  className="h-6 gap-1 cursor-pointer"
                                  aria-label={`AI 生成 ${ROLE_LABEL[role]}`}
                                >
                                  <Sparkles className="size-3" />
                                  AI 生成
                                </Button>
                              ) : null}
                            </div>
                          )
                        })}
                      </div>
                    ) : null}

                    {rows.length === 0 ? (
                      <div className="rounded border border-dashed border-border/50 px-2 py-2 text-ui-micro text-muted-foreground flex items-center gap-1.5">
                        <ImagePlus className="size-3" />
                        <span>暂无媒体</span>
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-1.5">
                        {rows.map(({ role, entry }) => {
                          const hero = Boolean((entry as MediaEntryWithHero).is_hero)
                          const heroBusy = busyKey === `hero:${entry.media_id}`
                          const uploadBusy = busyKey === `upload:${selectedLook.uid}:${role}`
                          return (
                            <div
                              key={entry.media_id}
                              className="rounded-lg border border-border/50 bg-background p-2 flex gap-2 text-ui-micro"
                            >
                              {entry.file ? (
                                <img
                                  src={mediaObjectUrl(entry.file)}
                                  alt={`${selectedLook.label}-${role}`}
                                  className="size-14 rounded object-cover border border-border/60 bg-muted/30 shrink-0"
                                />
                              ) : (
                                <div className="size-14 rounded border border-dashed border-destructive/40 bg-destructive/5 shrink-0" />
                              )}
                              <div className="min-w-0 flex-1 space-y-0.5">
                                <div className="flex items-center justify-between gap-1">
                                  <span className="font-medium truncate">
                                    {ROLE_LABEL[role] || role}
                                  </span>
                                  <span className="font-mono text-muted-foreground">
                                    {`v${entry.version}`}
                                  </span>
                                </div>
                                <div className="flex flex-wrap items-center gap-1">
                                  <Badge variant={STATUS_VARIANT[entry.status]} size="sm">
                                    {entry.status}
                                  </Badge>
                                  {entry.integrity === "ok" ? null : (
                                    <Badge variant="destructive" size="sm">
                                      {entry.integrity}
                                    </Badge>
                                  )}
                                  {entry.video_ready ? (
                                    <Badge variant="success" size="sm">
                                      video_ready
                                    </Badge>
                                  ) : null}
                                  {hero ? (
                                    <Badge variant="info" size="sm" className="gap-0.5">
                                      <Crown className="size-2.5" />
                                      <span>hero</span>
                                    </Badge>
                                  ) : null}
                                </div>
                                {entry.created_at && relativeTimeLabel(entry.created_at) ? (
                                  <div
                                    title={absoluteTimeLabel(entry.created_at)}
                                    className="text-ui-micro text-muted-foreground"
                                  >
                                    {`生成于 ${relativeTimeLabel(entry.created_at)}`}
                                  </div>
                                ) : null}
                                <div className="flex items-center gap-1 pt-0.5">
                                  <Button
                                    size="xs"
                                    variant="outline"
                                    onClick={() => setReviewTarget({ lookUid: selectedLook.uid, role, entry })}
                                    className="h-5.5 px-1.5 text-ui-micro cursor-pointer"
                                  >
                                    审图
                                  </Button>
                                  <Button
                                    size="xs"
                                    variant="ghost"
                                    disabled={heroBusy || hero}
                                    onClick={() => void handleSetHero(selectedLook.uid, entry)}
                                    className="h-5.5 px-1.5 text-ui-micro gap-0.5 cursor-pointer"
                                  >
                                    <Star className="size-2.5" />
                                    <span>Hero</span>
                                  </Button>
                                  <Button
                                    size="icon-xs"
                                    variant="ghost"
                                    disabled={uploadBusy}
                                    onClick={() => beginUpload(selectedLook.uid, role)}
                                    className="size-5.5 cursor-pointer"
                                    aria-label={`替换 ${role}`}
                                  >
                                    <Upload className="size-2.5" />
                                  </Button>
                                </div>
                              </div>
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </section>
                )
              })}
            </div>

            {renderPreview ? renderPreview(selectedLook) : null}
          </>
        ) : null}
      </div>

      <MediaReviewDialog
        open={reviewTarget !== null}
        project={project}
        lookUid={reviewTarget?.lookUid || ""}
        role={reviewTarget?.role || "appearance"}
        entry={reviewTarget?.entry || null}
        onOpenChange={(open) => {
          if (!open) setReviewTarget(null)
        }}
        onReviewed={onRefresh}
      />
    </div>
  )
}