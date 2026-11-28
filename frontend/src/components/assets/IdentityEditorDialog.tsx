import * as React from "react"
import { toast } from "sonner"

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
  RegistryIdentity,
  RegistryNameEntry,
} from "@/types"

const KIND_OPTIONS: Array<{ value: RegistryIdentity["kind"]; label: string }> = [
  { value: "character", label: "角色 (character)" },
  { value: "scene", label: "场景 (scene)" },
  { value: "prop", label: "道具 (prop)" },
  { value: "group", label: "群像 (group)" },
  { value: "voice", label: "画外音 (voice)" },
]

const NAME_KIND_OPTIONS: Array<{ value: RegistryNameEntry["kind"]; label: string }> = [
  { value: "alias", label: "别名 (alias)" },
  { value: "title", label: "称谓 (title)" },
  { value: "disguise", label: "化名 (disguise)" },
]

const BASE_CODE_PATTERN = /^(CHR|SCN|PRP|GRP|VOICE)-\d{3}$/

export interface IdentityEditorDialogProps {
  open: boolean
  project: string
  revision: number
  /** 传入身份进入编辑模式；传 null 进入新增身份模式 */
  identity: RegistryIdentity | null
  identities: RegistryIdentity[]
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
  }, [open, identity?.entity_id, identity?.canonical_name, revision])

  const mergeTargets = React.useMemo(
    () => identities.filter((id) => id.entity_id !== identity?.entity_id),
    [identities, identity?.entity_id],
  )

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

  const handleCreate = () => {
    const baseCode = createBaseCode.trim().toUpperCase()
    const name = createCanonicalName.trim()
    if (!BASE_CODE_PATTERN.test(baseCode)) {
      setErrorMsg("资产代号须形如 CHR-001 / SCN-002 / PRP-003 / GRP-004 / VOICE-005")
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
                    {(identity.names ?? []).map((n, i) => (
                      <div
                        key={`${n.text}-${n.kind}-${i}`}
                        className="flex items-center justify-between gap-2 rounded border border-border/50 bg-muted/15 px-2 py-1"
                      >
                        <span className="flex items-center gap-1.5">
                          <span className="text-foreground">{n.text}</span>
                          <span className="font-mono text-muted-foreground">{n.kind}</span>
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
                    ))}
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