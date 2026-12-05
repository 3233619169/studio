import * as React from "react"
import { toast } from "@/components/ui/sonner"

import { api } from "@/api/actions"
import {
  TRAIT_CATEGORY_LABEL,
  TRAIT_TRIGGER_KEYS,
  TRAIT_TRIGGER_LABEL,
  type TraitTriggerKey,
} from "@/components/assets/traitLabels"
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
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Spinner } from "@/components/ui/spinner"
import type {
  AssetBatchMutationRequest,
  RegistryAffiliation,
  RegistryCharacterTrait,
  RegistryIdentity,
  RegistryNameEntry,
  RegistryOrganization,
} from "@/types"

const KIND_OPTIONS: Array<{ value: RegistryIdentity["kind"]; label: string }> = [
  { value: "character", label: "角色 (character)" },
  { value: "scene", label: "场景 (scene)" },
  { value: "prop", label: "道具 (prop)" },
  { value: "group", label: "群像 (group)" },
  { value: "costume", label: "服饰 (costume)" },
  { value: "voice", label: "画外音 (voice)" },
]

const NAME_KIND_OPTIONS: Array<{ value: RegistryNameEntry["kind"]; label: string }> = [
  { value: "alias", label: "专属别名 (alias)" },
  { value: "epithet", label: "泛指称谓 (epithet)" },
  { value: "title", label: "称谓 (title)" },
  { value: "disguise", label: "化名 (disguise)" },
]

const NAME_KIND_BADGE: Record<
  RegistryNameEntry["kind"],
  { label: string; variant: "info" | "secondary" | "outline" }
> = {
  canonical: { label: "规范名 (canonical)", variant: "info" },
  alias: { label: "专属别名 (alias)", variant: "secondary" },
  epithet: { label: "泛指称谓 (epithet)", variant: "outline" },
  title: { label: "称谓 (title)", variant: "outline" },
  disguise: { label: "化名 (disguise)", variant: "outline" },
}

const TRAIT_CATEGORY_OPTIONS: Array<{
  value: RegistryCharacterTrait["category"]
  label: string
}> = Object.entries(TRAIT_CATEGORY_LABEL).map(([value, label]) => ({
  value: value as RegistryCharacterTrait["category"],
  label,
}))

const BASE_CODE_PATTERN = /^(CHR|SCN|PRP|GRP|VOICE|COS)-\d{3}$/

const MEMBERSHIP_OPTIONS: Array<{ value: NonNullable<RegistryAffiliation["membership_status"]>; label: string }> = [
  { value: "member", label: "成员 (member)" },
  { value: "outsider", label: "外来者 (outsider)" },
  { value: "disguised", label: "伪装 (disguised)" },
  { value: "former", label: "前成员 (former)" },
  { value: "unknown", label: "未知 (unknown)" },
]

export interface IdentityEditorDialogProps {
  open: boolean
  project: string
  revision: number
  /** 传入身份进入编辑模式；传 null 进入新增身份模式 */
  identity: RegistryIdentity | null
  identities: RegistryIdentity[]
  organizations?: Record<string, RegistryOrganization>
  onOpenChange: (open: boolean) => void
  onSaved?: (newRevision: number) => Promise<void> | void
}

/**
 * 身份编辑器：改名 / 别名确认与新增 / 合并身份 / 新增身份。
 * 所有写入统一走 `/api/assets/mutate`，主键使用 entity_id。
 */
export function IdentityEditorDialog({
  open,
  project,
  revision,
  identity,
  identities,
  organizations = {},
  onOpenChange,
  onSaved,
}: IdentityEditorDialogProps) {
  const isEditing = identity !== null

  const [canonicalName, setCanonicalName] = React.useState("")
  const [newNameText, setNewNameText] = React.useState("")
  const [newNameKind, setNewNameKind] = React.useState<RegistryNameEntry["kind"]>("alias")
  const [newNameChapter, setNewNameChapter] = React.useState(1)
  const [mergeTargetId, setMergeTargetId] = React.useState("")
  const [createKind, setCreateKind] = React.useState<RegistryIdentity["kind"]>("character")
  const [createBaseCode, setCreateBaseCode] = React.useState("")
  const [createCanonicalName, setCreateCanonicalName] = React.useState("")
  const [currentRevision, setCurrentRevision] = React.useState(revision)
  const [busyAction, setBusyAction] = React.useState("")
  const [errorMsg, setErrorMsg] = React.useState("")

  // 持久特征（traits）编辑态 + 行为锁（behavior_cn/behavior_en）
  const [traitFormOpen, setTraitFormOpen] = React.useState(false)
  const [editingTraitId, setEditingTraitId] = React.useState<string | null>(null)
  const [traitCategory, setTraitCategory] = React.useState<RegistryCharacterTrait["category"]>("gait_disability")
  const [traitLabel, setTraitLabel] = React.useState("")
  const [traitVisualCue, setTraitVisualCue] = React.useState("")
  const [traitKinematicEn, setTraitKinematicEn] = React.useState("")
  const [traitTriggers, setTraitTriggers] = React.useState<TraitTriggerKey[]>(["always"])
  const [traitRequiresFullBody, setTraitRequiresFullBody] = React.useState(false)
  const [traitSinceChapter, setTraitSinceChapter] = React.useState(1)
  const [traitEvidence, setTraitEvidence] = React.useState("")
  const [clearingTraitId, setClearingTraitId] = React.useState<string | null>(null)
  const [clearChapter, setClearChapter] = React.useState(1)
  const [behaviorCn, setBehaviorCn] = React.useState("")
  const [behaviorEn, setBehaviorEn] = React.useState("")
  const [affiliationOrgKey, setAffiliationOrgKey] = React.useState("__none__")
  const [affiliationOrgName, setAffiliationOrgName] = React.useState("")
  const [affiliationRank, setAffiliationRank] = React.useState("")
  const [affiliationStatus, setAffiliationStatus] = React.useState<NonNullable<RegistryAffiliation["membership_status"]>>("unknown")
  const [affiliationEvidence, setAffiliationEvidence] = React.useState("")
  const [distinctCandidateId, setDistinctCandidateId] = React.useState("")

  React.useEffect(() => {
    if (!open) return
    setCanonicalName(identity?.canonical_name ?? "")
    setNewNameText("")
    setNewNameKind("alias")
    setNewNameChapter(1)
    setMergeTargetId("")
    setCreateKind("character")
    setCreateBaseCode("")
    setCreateCanonicalName("")
    setCurrentRevision(revision)
    setBusyAction("")
    setErrorMsg("")
    setTraitFormOpen(false)
    setEditingTraitId(null)
    setTraitCategory("gait_disability")
    setTraitLabel("")
    setTraitVisualCue("")
    setTraitKinematicEn("")
    setTraitTriggers(["always"])
    setTraitRequiresFullBody(false)
    setTraitSinceChapter(1)
    setTraitEvidence("")
    setClearingTraitId(null)
    setClearChapter(1)
    setBehaviorCn(identity?.prompt_locks?.behavior_cn ?? "")
    setBehaviorEn(identity?.prompt_locks?.behavior_en ?? "")
    const affiliation = identity?.affiliation
    const knownOrg = affiliation?.org_id && organizations[affiliation.org_id] ? affiliation.org_id : ""
    setAffiliationOrgKey(knownOrg || (affiliation?.org_name ? "__custom__" : "__none__"))
    setAffiliationOrgName(affiliation?.org_name ?? "")
    setAffiliationRank(affiliation?.rank ?? "")
    setAffiliationStatus(affiliation?.membership_status ?? "unknown")
    setAffiliationEvidence(affiliation?.evidence ?? "")
    setDistinctCandidateId("")
  }, [
    open,
    identity?.entity_id,
    identity?.canonical_name,
    revision,
    identity?.prompt_locks?.behavior_cn,
    identity?.prompt_locks?.behavior_en,
    identity?.affiliation?.org_id,
    identity?.affiliation?.org_name,
    identity?.affiliation?.rank,
    identity?.affiliation?.membership_status,
    identity?.affiliation?.evidence,
  ])

  const mergeTargets = React.useMemo(
    () => identities.filter((id) => id.entity_id !== identity?.entity_id),
    [identities, identity?.entity_id],
  )

  const distinctTargets = React.useMemo(() => {
    const existing = new Set(identity?.distinct_from ?? [])
    return identities.filter(
      (id) => id.entity_id !== identity?.entity_id && !existing.has(id.entity_id),
    )
  }, [identities, identity?.entity_id, identity?.distinct_from])

  const identityById = React.useMemo(() => {
    const map = new Map<string, RegistryIdentity>()
    for (const id of identities) map.set(id.entity_id, id)
    return map
  }, [identities])

  const pendingNames = (identity?.names ?? []).filter((n) => !n.confirmed)

  const runMutation = React.useCallback(
    async (
      action: string,
      ops: AssetBatchMutationRequest["ops"],
      successMessage: string,
      closeAfter: boolean,
    ) => {
      setBusyAction(action)
      setErrorMsg("")
      try {
        const res = await api.mutateAssets(project, {
          expected_revision: currentRevision,
          ops,
        })
        setCurrentRevision(res.revision)
        toast.success(successMessage)
        await onSaved?.(res.revision)
        if (closeAfter) onOpenChange(false)
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err)
        setErrorMsg(msg)
        toast.error(msg)
      } finally {
        setBusyAction("")
      }
    },
    [project, currentRevision, onSaved, onOpenChange],
  )

  const handleSaveName = () => {
    if (!identity) return
    const trimmed = canonicalName.trim()
    if (!trimmed) {
      setErrorMsg("规范名不能为空")
      return
    }
    void runMutation(
      "rename",
      [{ op: "update_identity", entity_id: identity.entity_id, patch: { canonical_name: trimmed } }],
      `已将规范名改为「${trimmed}」`,
      true,
    )
  }

  const handleAddName = () => {
    if (!identity) return
    const text = newNameText.trim()
    if (!text) {
      setErrorMsg("别名不能为空")
      return
    }
    void runMutation(
      "add_name",
      [
        {
          op: "add_name",
          entity_id: identity.entity_id,
          name: {
            text,
            kind: newNameKind,
            chapter: Math.max(1, Number(newNameChapter) || 1),
            source: "manual",
            confirmed: false,
          },
        },
      ],
      `已添加 ${newNameKind}「${text}」`,
      false,
    )
  }

  const handleConfirmName = (name: RegistryNameEntry) => {
    if (!identity) return
    void runMutation(
      "confirm_name",
      [{ op: "confirm_name", entity_id: identity.entity_id, text: name.text }],
      `已确认名称「${name.text}」`,
      false,
    )
  }

  const handleMerge = () => {
    if (!identity) return
    if (!mergeTargetId) {
      setErrorMsg("请选择合并目标身份")
      return
    }
    const target = identities.find((id) => id.entity_id === mergeTargetId)
    void runMutation(
      "merge",
      [
        {
          op: "merge_identity",
          source_entity_id: identity.entity_id,
          target_entity_id: mergeTargetId,
        },
      ],
      `已将「${identity.canonical_name}」合并到「${target?.canonical_name ?? mergeTargetId}」`,
      true,
    )
  }

  const handleAddDistinctFrom = () => {
    if (!identity || !distinctCandidateId) return
    const other = identityById.get(distinctCandidateId)
    void runMutation(
      "distinct_add",
      [
        {
          op: "add_distinct_from",
          entity_id: identity.entity_id,
          other_entity_id: distinctCandidateId,
          reason: "manual_distinct",
        },
      ],
      `已标记与「${other?.canonical_name ?? distinctCandidateId}」为不同人`,
      false,
    )
    setDistinctCandidateId("")
  }

  const handleRemoveDistinctFrom = (otherEntityId: string) => {
    if (!identity) return
    const other = identityById.get(otherEntityId)
    void runMutation(
      "distinct_remove",
      [
        {
          op: "remove_distinct_from",
          entity_id: identity.entity_id,
          other_entity_id: otherEntityId,
        },
      ],
      `已移除与「${other?.canonical_name ?? otherEntityId}」的互斥标记`,
      false,
    )
  }

  const nextTraitId = React.useCallback(() => {
    let maxNo = 0
    for (const t of identity?.traits ?? []) {
      const m = /^T-(\d+)$/.exec(t.trait_id)
      if (m) maxNo = Math.max(maxNo, Number(m[1]))
    }
    return `T-${String(maxNo + 1).padStart(2, "0")}`
  }, [identity?.traits])

  const openNewTrait = () => {
    setEditingTraitId(null)
    setTraitCategory("gait_disability")
    setTraitLabel("")
    setTraitVisualCue("")
    setTraitKinematicEn("")
    setTraitTriggers(["always"])
    setTraitRequiresFullBody(false)
    setTraitSinceChapter(1)
    setTraitEvidence("")
    setTraitFormOpen(true)
  }

  const openEditTrait = (trait: RegistryCharacterTrait) => {
    setEditingTraitId(trait.trait_id)
    setTraitCategory(trait.category)
    setTraitLabel(trait.label_cn)
    setTraitVisualCue(trait.visual_cue_cn ?? "")
    setTraitKinematicEn(trait.kinematic_en ?? "")
    setTraitTriggers(trait.triggers?.length ? trait.triggers : ["always"])
    setTraitRequiresFullBody(Boolean(trait.requires_full_body))
    setTraitSinceChapter(trait.since?.chapter ?? 1)
    setTraitEvidence(trait.evidence ?? "")
    setTraitFormOpen(true)
  }

  const toggleTraitTrigger = (key: TraitTriggerKey) => {
    setTraitTriggers((prev) =>
      prev.includes(key)
        ? prev.filter((item) => item !== key)
        : [...prev, key],
    )
  }

  const buildTraitPayload = (traitId: string) => ({
    trait_id: traitId,
    category: traitCategory,
    label_cn: traitLabel.trim(),
    visual_cue_cn: traitVisualCue.trim(),
    kinematic_en: traitKinematicEn.trim(),
    triggers: traitTriggers.length ? traitTriggers : (["always"] as TraitTriggerKey[]),
    requires_full_body: traitRequiresFullBody,
    since: { chapter: Math.max(1, Number(traitSinceChapter) || 1), segment: null },
    evidence: traitEvidence.trim(),
    fact_status: "confirmed" as const,
  })

  const handleSaveTrait = () => {
    if (!identity) return
    if (!traitLabel.trim()) {
      setErrorMsg("特征标签不能为空")
      return
    }
    if (editingTraitId) {
      const payload = buildTraitPayload(editingTraitId)
      void runMutation(
        "trait_update",
        [{
          op: "update_trait",
          entity_id: identity.entity_id,
          trait_id: editingTraitId,
          category: payload.category,
          label_cn: payload.label_cn,
          visual_cue_cn: payload.visual_cue_cn,
          kinematic_en: payload.kinematic_en,
          triggers: payload.triggers,
          requires_full_body: payload.requires_full_body,
          since: payload.since,
          evidence: payload.evidence,
          fact_status: payload.fact_status,
        }],
        `已更新特征「${payload.label_cn}」`,
        false,
      )
    } else {
      void runMutation(
        "trait_add",
        [{
          op: "add_trait",
          entity_id: identity.entity_id,
          trait: buildTraitPayload(nextTraitId()),
        }],
        `已新增特征「${traitLabel.trim()}」`,
        false,
      )
    }
    setTraitFormOpen(false)
    setEditingTraitId(null)
  }

  const handleRemoveTrait = (trait: RegistryCharacterTrait) => {
    if (!identity) return
    void runMutation(
      "trait_remove",
      [{ op: "remove_trait", entity_id: identity.entity_id, trait_id: trait.trait_id }],
      `已删除特征「${trait.label_cn}」`,
      false,
    )
    if (editingTraitId === trait.trait_id) {
      setTraitFormOpen(false)
      setEditingTraitId(null)
    }
  }

  const handleConfirmClearTrait = () => {
    if (!identity || !clearingTraitId) return
    const chapter = Math.max(1, Number(clearChapter) || 1)
    void runMutation(
      "trait_clear",
      [{
        op: "clear_trait",
        entity_id: identity.entity_id,
        trait_id: clearingTraitId,
        clear: { event: "人工标定康复", chapter, segment: null, evidence: "" },
      }],
      `已标定康复（第 ${chapter} 章起不再生效）`,
      false,
    )
    setClearingTraitId(null)
  }

  const handleSaveBehavior = () => {
    if (!identity) return
    const locks = identity.prompt_locks
      ? { ...identity.prompt_locks, voice: identity.prompt_locks.voice ?? "" }
      : { voice: "" }
    void runMutation(
      "behavior_locks",
      [{
        op: "update_identity",
        entity_id: identity.entity_id,
        patch: {
          prompt_locks: {
            ...locks,
            behavior_cn: behaviorCn.trim(),
            behavior_en: behaviorEn.trim(),
            fact_status: "confirmed" as const,
          },
        },
      }],
      "已保存行为锁（fact_status=confirmed，重跑提取不再覆盖）",
      false,
    )
  }

  const handleAffiliationOrgChange = (key: string) => {
    setAffiliationOrgKey(key)
    if (key === "__none__") {
      setAffiliationOrgName("")
      setAffiliationRank("")
      setAffiliationStatus("unknown")
      setAffiliationEvidence("")
      return
    }
    if (key !== "__custom__") {
      const organization = organizations[key]
      setAffiliationOrgName(organization?.name ?? "")
    }
  }

  const handleSaveAffiliation = () => {
    if (!identity) return
    const organization = affiliationOrgKey !== "__none__" && affiliationOrgKey !== "__custom__"
      ? organizations[affiliationOrgKey]
      : null
    const orgName = organization?.name ?? affiliationOrgName.trim()
    const hasAffiliation = affiliationOrgKey !== "__none__" && Boolean(
      orgName || affiliationRank.trim() || affiliationStatus !== "unknown" || affiliationEvidence.trim(),
    )
    const affiliation: RegistryAffiliation | null = hasAffiliation
      ? {
          org_id: organization?.org_id ?? null,
          org_name: orgName,
          rank: affiliationRank.trim(),
          membership_status: affiliationStatus,
          evidence: affiliationEvidence.trim(),
        }
      : null
    void runMutation(
      "affiliation",
      [{ op: "update_identity", entity_id: identity.entity_id, patch: { affiliation } }],
      affiliation ? "已保存组织归属" : "已清除组织归属",
      false,
    )
  }

  const renderTraitForm = () => (
    <div className="mt-1 space-y-2 rounded border border-border/50 bg-muted/30 p-2">
      <div className="grid grid-cols-[1fr_150px] gap-2">
        <div className="space-y-1">
          <Label htmlFor="trait-label" className="text-ui-micro">特征标签 (label_cn)</Label>
          <Input
            id="trait-label"
            value={traitLabel}
            onChange={(e) => setTraitLabel(e.target.value)}
            placeholder="如：左腿微跛拄木拐"
          />
        </div>
        <div className="space-y-1">
          <Label className="text-ui-micro">类别 (category)</Label>
          <Select
            value={traitCategory}
            onValueChange={(v) => setTraitCategory(v as RegistryCharacterTrait["category"])}
          >
            <SelectTrigger className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {TRAIT_CATEGORY_OPTIONS.map((opt) => (
                <SelectItem key={opt.value} value={opt.value}>
                  {opt.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
      <div className="space-y-1">
        <Label htmlFor="trait-visual-cue" className="text-ui-micro">可视锚 (visual_cue_cn)</Label>
        <Input
          id="trait-visual-cue"
          value={traitVisualCue}
          onChange={(e) => setTraitVisualCue(e.target.value)}
          placeholder="如：左腿发力滞后拖拽、重心压在右手木拐上，步态一深一浅"
        />
      </div>
      <div className="space-y-1">
        <Label htmlFor="trait-kinematic-en" className="text-ui-micro">运动学锁 (kinematic_en)</Label>
        <Input
          id="trait-kinematic-en"
          value={traitKinematicEn}
          onChange={(e) => setTraitKinematicEn(e.target.value)}
          placeholder="limps unevenly dragging stiff left leg, leaning on a wooden cane"
        />
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-ui-micro text-muted-foreground">触发场景：</span>
        {TRAIT_TRIGGER_KEYS.map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => toggleTraitTrigger(key)}
            className={`rounded border px-1.5 py-0.5 text-ui-micro cursor-pointer ${
              traitTriggers.includes(key)
                ? "border-primary bg-primary/10 text-foreground"
                : "border-border/60 bg-background text-muted-foreground"
            }`}
          >
            {TRAIT_TRIGGER_LABEL[key]}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1">
          <Label htmlFor="trait-since-chapter" className="text-ui-micro">起始章</Label>
          <Input
            id="trait-since-chapter"
            type="number"
            min={1}
            value={traitSinceChapter}
            onChange={(e) => setTraitSinceChapter(Number(e.target.value) || 1)}
            className="w-24"
          />
        </div>
        <label className="flex items-center gap-1.5 pb-1 text-ui-micro">
          <input
            type="checkbox"
            checked={traitRequiresFullBody}
            onChange={(e) => setTraitRequiresFullBody(e.target.checked)}
          />
          涉移动/站立镜需 R2 全身图
        </label>
      </div>
      <div className="space-y-1">
        <Label htmlFor="trait-evidence" className="text-ui-micro">原文依据 (evidence)</Label>
        <Input
          id="trait-evidence"
          value={traitEvidence}
          onChange={(e) => setTraitEvidence(e.target.value)}
          placeholder="本章原著出处句"
        />
      </div>
      <div className="flex justify-end gap-2">
        <Button
          size="xs"
          variant="outline"
          onClick={() => { setTraitFormOpen(false); setEditingTraitId(null) }}
          disabled={busy}
          className="h-7 cursor-pointer"
        >
          取消
        </Button>
        <Button size="xs" onClick={handleSaveTrait} disabled={busy} className="h-7 cursor-pointer">
          {busyAction === "trait_add" || busyAction === "trait_update" ? <Spinner className="size-3" /> : null}
          保存特征
        </Button>
      </div>
    </div>
  )

  const handleCreate = () => {
    const baseCode = createBaseCode.trim().toUpperCase()
    const name = createCanonicalName.trim()
    if (!BASE_CODE_PATTERN.test(baseCode)) {
      setErrorMsg("资产代号须形如 CHR-001 / SCN-002 / PRP-003 / GRP-004 / COS-005 / VOICE-006")
      return
    }
    if (!name) {
      setErrorMsg("规范名不能为空")
      return
    }
    void runMutation(
      "create",
      [
        {
          op: "add_identity",
          entity_id: `ENT-${baseCode}`,
          base_code: baseCode,
          kind: createKind,
          canonical_name: name,
        },
      ],
      `已创建身份「${name}」`,
      true,
    )
  }

  const busy = busyAction !== ""

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>
            {isEditing ? `编辑身份 · ${identity?.canonical_name ?? ""}` : "新增身份"}
          </DialogTitle>
          <DialogDescription>
            {isEditing
              ? `主键 entity_id=${identity?.entity_id ?? ""}，改动直接写入资产注册表。`
              : "新身份写入后即可在造型 / 媒体 tab 继续补充内容。"}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-1 text-ui-label">
          {errorMsg ? (
            <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-ui-micro text-destructive">
              {errorMsg}
            </div>
          ) : null}

          {isEditing && identity ? (
            <div className="space-y-4">
              <div className="space-y-1">
                <Label htmlFor="identity-canonical">规范名 (canonical_name)</Label>
                <div className="flex gap-2">
                  <Input
                    id="identity-canonical"
                    value={canonicalName}
                    onChange={(e) => setCanonicalName(e.target.value)}
                    placeholder="角色的正式名称"
                  />
                  <Button
                    onClick={handleSaveName}
                    disabled={busy}
                    className="shrink-0 gap-1.5 cursor-pointer"
                  >
                    {busyAction === "rename" ? <Spinner className="size-3.5" /> : null}
                    保存名称
                  </Button>
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="font-medium text-muted-foreground">名册与别名 (names)</div>
                {(identity.names ?? []).length === 0 ? (
                  <span className="text-muted-foreground">暂无名称记录</span>
                ) : (
                  <div className="space-y-1">
                    {(identity.names ?? []).map((n, i) => {
                      const badgeMeta = NAME_KIND_BADGE[n.kind] ?? { label: n.kind, variant: "outline" as const }
                      return (
                        <div
                          key={`${n.text}-${n.kind}-${i}`}
                          className="flex items-center justify-between gap-2 rounded border border-border/50 bg-muted/15 px-2 py-1"
                        >
                          <span className="flex flex-wrap items-center gap-1.5">
                            <span className="text-foreground">{n.text}</span>
                            <Badge variant={badgeMeta.variant} size="sm">
                              {badgeMeta.label}
                            </Badge>
                            <span className="text-muted-foreground">{n.confirmed ? "已确认" : "待确认"}</span>
                          </span>
                          {!n.confirmed ? (
                            <Button
                              size="xs"
                              variant="outline"
                              onClick={() => handleConfirmName(n)}
                              disabled={busy}
                              className="h-6 cursor-pointer"
                            >
                              确认
                            </Button>
                          ) : null}
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>

              <div className="space-y-1.5 rounded border border-border/50 bg-muted/15 p-2">
                <div className="font-medium text-muted-foreground">添加别名</div>
                <div className="grid grid-cols-[1fr_130px_80px_auto] items-end gap-2">
                  <div className="space-y-1">
                    <Label htmlFor="identity-new-name" className="text-ui-micro">
                      新别名
                    </Label>
                    <Input
                      id="identity-new-name"
                      value={newNameText}
                      onChange={(e) => setNewNameText(e.target.value)}
                      placeholder="例如：小叶子"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="identity-new-name-kind" className="text-ui-micro">
                      类型
                    </Label>
                    <Select
                      value={newNameKind}
                      onValueChange={(v) => setNewNameKind(v as RegistryNameEntry["kind"])}
                    >
                      <SelectTrigger id="identity-new-name-kind" className="w-full">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {NAME_KIND_OPTIONS.map((opt) => (
                          <SelectItem key={opt.value} value={opt.value}>
                            {opt.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="identity-new-name-chapter" className="text-ui-micro">
                      章节
                    </Label>
                    <Input
                      id="identity-new-name-chapter"
                      type="number"
                      min={1}
                      value={newNameChapter}
                      onChange={(e) => setNewNameChapter(Number(e.target.value) || 1)}
                    />
                  </div>
                  <Button
                    variant="outline"
                    onClick={handleAddName}
                    disabled={busy}
                    className="cursor-pointer"
                  >
                    添加别名
                  </Button>
                </div>
                {pendingNames.length > 0 ? (
                  <p className="text-ui-micro text-muted-foreground">
                    {`还有 ${pendingNames.length} 个名称待确认，确认后才能用于脚本固化和造型匹配。`}
                  </p>
                ) : null}
              </div>

              {identity.kind === "character" ? (
                <div className="space-y-1.5 rounded border border-border/50 bg-muted/15 p-2">
                  <div className="font-medium text-muted-foreground">所属组织 / 宗门 / 家族（affiliation）</div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <div className="space-y-1">
                      <Label htmlFor="identity-affiliation-org" className="text-ui-micro">组织</Label>
                      <Select value={affiliationOrgKey} onValueChange={handleAffiliationOrgChange}>
                        <SelectTrigger id="identity-affiliation-org" className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="__none__">无归属</SelectItem>
                          {Object.entries(organizations).map(([orgId, organization]) => (
                            <SelectItem key={orgId} value={orgId}>{organization.name}</SelectItem>
                          ))}
                          <SelectItem value="__custom__">手动填写组织名</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-1">
                      <Label htmlFor="identity-affiliation-rank" className="text-ui-micro">阶层 (rank)</Label>
                      <Input
                        id="identity-affiliation-rank"
                        value={affiliationRank}
                        onChange={(event) => setAffiliationRank(event.target.value)}
                        placeholder="如：杂役弟子"
                      />
                    </div>
                  </div>
                  {affiliationOrgKey === "__custom__" ? (
                    <div className="space-y-1">
                      <Label htmlFor="identity-affiliation-org-name" className="text-ui-micro">组织名称</Label>
                      <Input
                        id="identity-affiliation-org-name"
                        value={affiliationOrgName}
                        onChange={(event) => setAffiliationOrgName(event.target.value)}
                        placeholder="如：玄天宗"
                      />
                    </div>
                  ) : null}
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <div className="space-y-1">
                      <Label className="text-ui-micro">成员身份 (membership_status)</Label>
                      <Select
                        value={affiliationStatus}
                        onValueChange={(value) => setAffiliationStatus(value as NonNullable<RegistryAffiliation["membership_status"]>)}
                      >
                        <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                        <SelectContent>
                          {MEMBERSHIP_OPTIONS.map((option) => (
                            <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-1">
                      <Label htmlFor="identity-affiliation-evidence" className="text-ui-micro">原文依据 (evidence)</Label>
                      <Input
                        id="identity-affiliation-evidence"
                        value={affiliationEvidence}
                        onChange={(event) => setAffiliationEvidence(event.target.value)}
                        placeholder="本章原著出处句"
                      />
                    </div>
                  </div>
                  <div className="flex justify-end">
                    <Button variant="outline" onClick={handleSaveAffiliation} disabled={busy} className="cursor-pointer">
                      {busyAction === "affiliation" ? <Spinner className="size-3.5" /> : null}
                      保存归属
                    </Button>
                  </div>
                </div>
              ) : null}

              {identity.kind === "character" ? (
                <div className="space-y-1.5 rounded border border-border/50 bg-muted/15 p-2">
                  <div className="flex items-center justify-between">
                    <div className="font-medium text-muted-foreground">持久特征 (traits)</div>
                    {!traitFormOpen ? (
                      <Button size="xs" variant="outline" onClick={openNewTrait} disabled={busy} className="h-6 cursor-pointer">
                        新增特征
                      </Button>
                    ) : null}
                  </div>
                  {(identity.traits ?? []).length === 0 && !traitFormOpen ? (
                    <span className="text-muted-foreground">暂无跨章持久特征（步态/体态/微习惯/发声/随身器/感知）</span>
                  ) : null}
                  <div className="space-y-1">
                    {(identity.traits ?? []).map((t) => (
                      <div key={t.trait_id} className="rounded border border-border/50 bg-background px-2 py-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-muted-foreground">{t.trait_id}</span>
                            <span className="rounded bg-accent px-1.5 text-ui-micro">
                              {TRAIT_CATEGORY_LABEL[t.category] ?? t.category}
                            </span>
                            <span className="text-foreground">{t.label_cn}</span>
                            <span className="text-ui-micro text-muted-foreground">
                              第 {t.since?.chapter ?? 1} 章{t.clear ? `–第 ${t.clear.chapter} 章(已康复)` : "起"}
                            </span>
                            {t.requires_full_body ? <span className="text-ui-micro text-primary">R2 全身</span> : null}
                          </span>
                          <span className="flex shrink-0 gap-1">
                            <Button size="xs" variant="ghost" onClick={() => openEditTrait(t)} disabled={busy} className="h-6 cursor-pointer">
                              编辑
                            </Button>
                            {!t.clear ? (
                              <Button size="xs" variant="ghost" onClick={() => { setClearingTraitId(t.trait_id); setClearChapter(1) }} disabled={busy} className="h-6 cursor-pointer">
                                标定康复
                              </Button>
                            ) : null}
                            <Button size="xs" variant="ghost" onClick={() => handleRemoveTrait(t)} disabled={busy} className="h-6 cursor-pointer">
                              删除
                            </Button>
                          </span>
                        </div>
                        {t.visual_cue_cn ? <p className="text-ui-micro text-muted-foreground">{t.visual_cue_cn}</p> : null}
                        {clearingTraitId === t.trait_id ? (
                          <div className="mt-1 flex items-end gap-2 rounded border border-border/50 bg-muted/30 p-2">
                            <div className="space-y-1">
                              <Label htmlFor={`trait-clear-chapter-${t.trait_id}`} className="text-ui-micro">康复章号</Label>
                              <Input
                                id={`trait-clear-chapter-${t.trait_id}`}
                                type="number"
                                min={1}
                                value={clearChapter}
                                onChange={(e) => setClearChapter(Number(e.target.value) || 1)}
                                className="w-24"
                              />
                            </div>
                            <Button size="xs" onClick={handleConfirmClearTrait} disabled={busy} className="h-7 cursor-pointer">确认康复</Button>
                            <Button size="xs" variant="outline" onClick={() => setClearingTraitId(null)} disabled={busy} className="h-7 cursor-pointer">取消</Button>
                          </div>
                        ) : null}
                        {traitFormOpen && editingTraitId === t.trait_id ? renderTraitForm() : null}
                      </div>
                    ))}
                  </div>
                  {traitFormOpen && editingTraitId === null ? renderTraitForm() : null}
                </div>
              ) : null}

              {identity.kind === "character" ? (
                <div className="space-y-1.5 rounded border border-border/50 bg-muted/15 p-2">
                  <div className="font-medium text-muted-foreground">行为锁 (behavior_cn / behavior_en)</div>
                  <textarea
                    aria-label="中文行为锁"
                    value={behaviorCn}
                    onChange={(e) => setBehaviorCn(e.target.value)}
                    placeholder="跨章行为/步态/发声约束（中文），留空则由持久特征自动合成"
                    className="text-ui-body min-h-[56px] w-full resize-y rounded-lg border border-border bg-background px-2.5 py-2 leading-relaxed outline-none focus:border-primary"
                  />
                  <textarea
                    aria-label="英文行为锁"
                    value={behaviorEn}
                    onChange={(e) => setBehaviorEn(e.target.value)}
                    placeholder="English kinematic lock, e.g. limps unevenly dragging stiff left leg"
                    className="text-ui-body min-h-[56px] w-full resize-y rounded-lg border border-border bg-background px-2.5 py-2 leading-relaxed outline-none focus:border-primary"
                  />
                  <div className="flex justify-end">
                    <Button variant="outline" onClick={handleSaveBehavior} disabled={busy} className="cursor-pointer">
                      {busyAction === "behavior_locks" ? <Spinner className="size-3.5" /> : null}
                      保存行为锁
                    </Button>
                  </div>
                </div>
              ) : null}

              <div className="space-y-1.5 rounded border border-border/50 bg-muted/15 p-2">
                <div className="font-medium text-muted-foreground">已排除同名实体 (distinct_from)</div>
                {(identity.distinct_from ?? []).length === 0 ? (
                  <span className="text-muted-foreground">暂无已排除同名实体</span>
                ) : (
                  <div className="space-y-1">
                    {(identity.distinct_from ?? []).map((otherId) => {
                      const other = identityById.get(otherId)
                      return (
                        <div
                          key={otherId}
                          className="flex items-center justify-between gap-2 rounded border border-border/50 bg-background px-2 py-1"
                        >
                          <span className="flex items-center gap-1.5">
                            <span className="text-foreground">{other?.canonical_name ?? otherId}</span>
                            <span className="font-mono text-muted-foreground">
                              {other?.base_code ?? otherId}
                            </span>
                          </span>
                          <Button
                            size="xs"
                            variant="ghost"
                            onClick={() => handleRemoveDistinctFrom(otherId)}
                            disabled={busy}
                            className="h-6 cursor-pointer"
                          >
                            移除
                          </Button>
                        </div>
                      )
                    })}
                  </div>
                )}
                {distinctTargets.length > 0 ? (
                  <div className="flex items-end gap-2 pt-1">
                    <div className="flex-1 space-y-1">
                      <Label htmlFor="identity-distinct-select" className="text-ui-micro">
                        添加排除实体
                      </Label>
                      <Select value={distinctCandidateId} onValueChange={setDistinctCandidateId}>
                        <SelectTrigger id="identity-distinct-select" className="w-full">
                          <SelectValue placeholder="选择确认不是同一人的实体" />
                        </SelectTrigger>
                        <SelectContent>
                          {distinctTargets.map((target) => (
                            <SelectItem key={target.entity_id} value={target.entity_id}>
                              {`${target.canonical_name} (${target.base_code})`}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    <Button
                      variant="outline"
                      onClick={handleAddDistinctFrom}
                      disabled={busy || !distinctCandidateId}
                      className="cursor-pointer"
                    >
                      添加排除
                    </Button>
                  </div>
                ) : null}
              </div>

              <div className="space-y-1.5 rounded border border-border/50 bg-muted/15 p-2">
                <div className="font-medium text-muted-foreground">合并身份</div>
                {mergeTargets.length === 0 ? (
                  <span className="text-muted-foreground">暂无其它身份可合并</span>
                ) : (
                  <>
                    <RadioGroup
                      value={mergeTargetId}
                      onValueChange={setMergeTargetId}
                      className="gap-1 max-h-32 overflow-y-auto pr-1"
                    >
                      {mergeTargets.map((target) => (
                        <label
                          key={target.entity_id}
                          className="flex items-center gap-2 rounded border border-border/50 bg-background px-2 py-1 cursor-pointer"
                        >
                          <RadioGroupItem value={target.entity_id} />
                          <span className="flex items-center gap-1.5">
                            <span className="text-foreground">{target.canonical_name}</span>
                            <span className="font-mono text-muted-foreground">{target.base_code}</span>
                          </span>
                        </label>
                      ))}
                    </RadioGroup>
                    <div className="flex justify-end">
                      <Button
                        variant="outline"
                        onClick={handleMerge}
                        disabled={busy || !mergeTargetId}
                        className="cursor-pointer"
                      >
                        合并身份
                      </Button>
                    </div>
                  </>
                )}
              </div>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <Label htmlFor="identity-create-kind">身份类型 (kind)</Label>
                  <Select
                    value={createKind}
                    onValueChange={(v) => setCreateKind(v as RegistryIdentity["kind"])}
                  >
                    <SelectTrigger id="identity-create-kind" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {KIND_OPTIONS.map((opt) => (
                        <SelectItem key={opt.value} value={opt.value}>
                          {opt.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="identity-create-base-code">资产代号 (base_code)</Label>
                  <Input
                    id="identity-create-base-code"
                    value={createBaseCode}
                    onChange={(e) => setCreateBaseCode(e.target.value)}
                    placeholder="例如：CHR-010"
                  />
                </div>
              </div>
              <div className="space-y-1">
                <Label htmlFor="identity-create-canonical">规范名 (canonical_name)</Label>
                <Input
                  id="identity-create-canonical"
                  value={createCanonicalName}
                  onChange={(e) => setCreateCanonicalName(e.target.value)}
                  placeholder="角色的正式名称"
                />
              </div>
              <div className="text-ui-micro text-muted-foreground font-mono">
                {`entity_id = ${createBaseCode.trim() ? `ENT-${createBaseCode.trim().toUpperCase()}` : "ENT-<base_code>"}`}
              </div>
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
          {!isEditing ? (
            <Button onClick={handleCreate} disabled={busy} className="gap-1.5 cursor-pointer">
              {busyAction === "create" ? <Spinner className="size-3.5" /> : null}
              创建身份
            </Button>
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}