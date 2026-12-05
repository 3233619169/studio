import * as React from "react"
import { toast } from "@/components/ui/sonner"

import { api } from "@/api/actions"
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Spinner } from "@/components/ui/spinner"
import { Textarea } from "@/components/ui/textarea"
import type { RegistryIdentity, RegistryLook } from "@/types"

const VARIANT_OPTIONS: Array<{ value: RegistryLook["variant_type"]; label: string }> = [
  { value: "base", label: "基础造型 (base)" },
  { value: "outfit", label: "服饰造型 (outfit)" },
  { value: "state", label: "状态造型 (state)" },
  { value: "disguise", label: "伪装造型 (disguise)" },
  { value: "form", label: "形态变身 (form)" },
]

const ERA_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "__none__", label: "不指定时代 (none)" },
  { value: "child", label: "幼年 (child)" },
  { value: "teen", label: "少年 (teen)" },
  { value: "adult", label: "成年 (adult)" },
  { value: "elder", label: "老年 (elder)" },
  { value: "past_life", label: "前世/回忆 (past_life)" },
  { value: "other", label: "其他 (other)" },
]

export interface LookEditorDialogProps {
  open: boolean
  project: string
  revision: number
  identity: RegistryIdentity | null
  look: RegistryLook | null
  entityLooks: RegistryLook[]
  allLooks?: RegistryLook[]
  identities?: RegistryIdentity[]
  onOpenChange: (open: boolean) => void
  onSaved?: (newRevision: number) => Promise<void> | void
}

/**
 * 造型编辑器：编辑或新增造型（保存直走 `/api/assets/mutate`，主键使用 look_uid / entity_id，不用 look_id）。
 */
export function LookEditorDialog({
  open,
  project,
  revision,
  identity,
  look,
  entityLooks,
  allLooks = [],
  identities = [],
  onOpenChange,
  onSaved,
}: LookEditorDialogProps) {
  const isEditing = look !== null
  const isBase = look?.variant_type === "base"

  const [variantType, setVariantType] = React.useState<RegistryLook["variant_type"]>("state")
  const [label, setLabel] = React.useState("")
  const [parentUid, setParentUid] = React.useState<string>("__none__")
  const [faceRefUid, setFaceRefUid] = React.useState<string>("__none__")
  const [costumeLookUid, setCostumeLookUid] = React.useState<string>("__none__")
  const [fromChapter, setFromChapter] = React.useState<number>(1)
  const [fromSegment, setFromSegment] = React.useState<string>("")
  const [designText, setDesignText] = React.useState("")
  const [variationText, setVariationText] = React.useState("")
  const [era, setEra] = React.useState<string>("__none__")
  const [saving, setSaving] = React.useState(false)
  const [errorMsg, setErrorMsg] = React.useState("")

  React.useEffect(() => {
    if (!open) return
    setErrorMsg("")
    if (look) {
      setVariantType(look.variant_type)
      setLabel(look.label || "")
      setParentUid(look.parent_uid || "__none__")
      setFaceRefUid(look.face_ref_uid || "__none__")
      setCostumeLookUid(look.costume_look_uid || "__none__")
      setFromChapter(look.from?.chapter ?? 1)
      setFromSegment(look.from?.segment != null ? String(look.from.segment) : "")
      setDesignText(look.design_text || "")
      setVariationText(look.variation_text || "")
      setEra(look.era || "__none__")
    } else {
      const baseLook = entityLooks.find((l) => l.variant_type === "base") || entityLooks[0]
      setVariantType(entityLooks.length === 0 ? "base" : "outfit")
      setLabel("")
      setParentUid(baseLook ? baseLook.uid : "__none__")
      setFaceRefUid(baseLook ? baseLook.uid : "__none__")
      setCostumeLookUid("__none__")
      setFromChapter(1)
      setFromSegment("1")
      setDesignText(baseLook?.design_text || "")
      setVariationText("")
      setEra("__none__")
    }
  }, [open, look, entityLooks])

  const candidateParents = React.useMemo(
    () => entityLooks.filter((l) => !look || l.uid !== look.uid),
    [entityLooks, look],
  )

  const costumeOptions = React.useMemo(() => {
    const costumeEntityIds = new Set(
      identities.filter((id) => id.kind === "costume" && id.status !== "retired").map((id) => id.entity_id),
    )
    const identityById = new Map(identities.map((id) => [id.entity_id, id]))
    const pool = allLooks.length > 0 ? allLooks : entityLooks
    return pool
      .filter(
        (l) =>
          l.status !== "retired" &&
          (costumeEntityIds.has(l.entity_id) || l.look_id.startsWith("COS-")),
      )
      .map((l) => ({
        uid: l.uid,
        label: `${l.look_id} · ${identityById.get(l.entity_id)?.canonical_name ?? l.label}`,
      }))
  }, [allLooks, entityLooks, identities])

  const handleSave = async () => {
    if (!identity) return
    const trimmedLabel = label.trim()
    if (!trimmedLabel) {
      setErrorMsg("造型名称不能为空")
      return
    }
    const ch = Math.max(1, Number(fromChapter) || 1)
    const segNum = fromSegment.trim() ? Math.max(1, Number(fromSegment) || 1) : null
    const nextEra = era === "__none__" ? null : (era as RegistryLook["era"])
    const nextParent = variantType === "base" ? null : parentUid === "__none__" ? null : parentUid
    const nextFaceRef = variantType === "base" ? null : faceRefUid === "__none__" ? null : faceRefUid
    const nextCostume = costumeLookUid === "__none__" ? null : costumeLookUid

    setSaving(true)
    setErrorMsg("")
    try {
      const res = await api.mutateAssets(project, {
        expected_revision: revision,
        ops: isEditing && look
          ? [
              {
                op: "update_look",
                look_uid: look.uid,
                patch: {
                  label: trimmedLabel,
                  parent_uid: nextParent,
                  face_ref_uid: nextFaceRef,
                  costume_look_uid: nextCostume,
                  from: { chapter: ch, segment: segNum },
                  design_text: designText,
                  variation_text: variationText,
                  era: nextEra,
                },
              },
            ]
          : [
              {
                op: "add_look",
                entity_id: identity.entity_id,
                variant_type: variantType,
                label: trimmedLabel,
                parent_uid: nextParent,
                face_ref_uid: nextFaceRef,
                costume_look_uid: nextCostume,
                from: { chapter: ch, segment: segNum },
                design_text: designText,
                variation_text: variationText,
                era: nextEra,
              },
            ],
      })
      toast.success(isEditing ? `造型 ${look?.label || ""} 已保存` : `新造型「${trimmedLabel}」已创建`)
      await onSaved?.(res.revision)
      onOpenChange(false)
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err)
      setErrorMsg(msg)
      toast.error(msg)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>
            {isEditing ? `编辑造型 · ${look?.look_id || ""}` : `新增造型 · ${identity?.canonical_name || ""}`}
          </DialogTitle>
          <DialogDescription>
            使用稳定主键（{isEditing ? `look_uid=${look?.uid}` : `entity_id=${identity?.entity_id || ""}`}）写入资产注册表。
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3 py-1 text-ui-label">
          {errorMsg ? (
            <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-ui-micro text-destructive">
              {errorMsg}
            </div>
          ) : null}

          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <Label htmlFor="look-variant">造型类型 (variant)</Label>
              <Select
                value={variantType}
                disabled={isEditing}
                onValueChange={(v) => setVariantType(v as RegistryLook["variant_type"])}
              >
                <SelectTrigger id="look-variant">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {VARIANT_OPTIONS.filter((opt) => isBase || entityLooks.length === 0 || opt.value !== "base").map((opt) => (
                    <SelectItem key={opt.value} value={opt.value}>
                      {opt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="look-label">造型名称</Label>
              <Input
                id="look-label"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="例如：夜行黑袍 / 战损状态"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <Label htmlFor="look-parent">继承母型 (parent_uid)</Label>
              <Select value={parentUid} disabled={variantType === "base"} onValueChange={setParentUid}>
                <SelectTrigger id="look-parent">
                  <SelectValue placeholder="选择 parent 造型" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__none__">无（独立基型）</SelectItem>
                  {candidateParents.map((l) => (
                    <SelectItem key={l.uid} value={l.uid}>
                      {`${l.look_id} · ${l.label}`}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="look-face-ref">脸部参考 (face_ref_uid)</Label>
              <Select value={faceRefUid} disabled={variantType === "base"} onValueChange={setFaceRefUid}>
                <SelectTrigger id="look-face-ref">
                  <SelectValue placeholder="选择 face_ref 造型" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__none__">随 parent / 不指定</SelectItem>
                  {candidateParents.map((l) => (
                    <SelectItem key={l.uid} value={l.uid}>
                      {`${l.look_id} · ${l.label}`}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <div className="space-y-1">
              <Label htmlFor="look-from-ch">生效章节 (from.chapter)</Label>
              <Input
                id="look-from-ch"
                type="number"
                min={1}
                value={fromChapter}
                onChange={(e) => setFromChapter(Number(e.target.value) || 1)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="look-from-seg">生效段落 (segment)</Label>
              <Input
                id="look-from-seg"
                type="number"
                min={1}
                value={fromSegment}
                onChange={(e) => setFromSegment(e.target.value)}
                placeholder="可选"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="look-era">年代/时期 (era)</Label>
              <Select value={era} onValueChange={setEra}>
                <SelectTrigger id="look-era">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {ERA_OPTIONS.map((opt) => (
                    <SelectItem key={opt.value} value={opt.value}>
                      {opt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          <div className="space-y-1">
            <Label htmlFor="look-costume">绑定制式服饰 (costume_look_uid)</Label>
            <Select
              value={costumeLookUid}
              disabled={identity?.kind === "costume"}
              onValueChange={setCostumeLookUid}
            >
              <SelectTrigger id="look-costume">
                <SelectValue placeholder="不绑定（独立服饰）" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__none__">不绑定（独立服饰）</SelectItem>
                {costumeOptions.map((opt) => (
                  <SelectItem key={opt.uid} value={opt.uid}>
                    {opt.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1">
            <Label htmlFor="look-design">设计描述 (design_text)</Label>
            <Textarea
              id="look-design"
              rows={2}
              value={designText}
              onChange={(e) => setDesignText(e.target.value)}
              placeholder="核心外貌、体态、五官或空间结构特征"
            />
          </div>

          <div className="space-y-1">
            <Label htmlFor="look-variation">变化细节 (variation_text)</Label>
            <Textarea
              id="look-variation"
              rows={2}
              value={variationText}
              onChange={(e) => setVariationText(e.target.value)}
              placeholder="相对 base 的服饰、伤痕、状态差异"
            />
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button onClick={() => void handleSave()} disabled={saving} className="gap-1.5 cursor-pointer">
            {saving ? <Spinner className="size-3.5" /> : null}
            保存到注册表
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
