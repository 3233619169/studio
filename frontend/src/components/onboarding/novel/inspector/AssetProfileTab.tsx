import * as React from "react"
import { Check, Copy, Fingerprint } from "lucide-react"

import { Button } from "@/components/ui/button"
import { TRAIT_CATEGORY_LABEL, traitLifecycleText } from "@/components/assets/traitLabels"
import { notify } from "@/components/onboarding/novel/useAssetMediaActions"
import { plainPromptText } from "@/lib/promptText"
import type { AssetListItem, RegistryIdentity, RegistryOrganization } from "@/types"

type RankUniform = NonNullable<RegistryOrganization["rank_uniforms"]>[number]

export interface AssetProfileTabProps {
  asset: AssetListItem
  identity?: RegistryIdentity | null
  organization?: RegistryOrganization
  rankUniform?: RankUniform | null
  canEditIdentity: boolean
  onEditIdentity: () => void
}

export function AssetProfileTab({
  asset,
  identity,
  organization,
  rankUniform,
  canEditIdentity,
  onEditIdentity,
}: AssetProfileTabProps) {
  const affiliation = asset.affiliation ?? identity?.affiliation ?? null
  const traits = asset.traits ?? identity?.traits ?? []
  const marks = asset.marks ?? identity?.marks ?? []
  const voice = asset.voice || identity?.prompt_locks?.voice || ""
  const behaviorCn = asset.behavior_cn || identity?.prompt_locks?.behavior_cn || ""
  const behaviorEn = asset.behavior_en || identity?.prompt_locks?.behavior_en || ""
  const description = (asset.description || asset.purpose || "").trim()
  const identityNames = identity?.names?.filter((name) => name.text) ?? []
  const aliases = [...(asset.aliases ?? []), ...identityNames.map((name) => name.text)].filter(
    (name, index, all) => all.indexOf(name) === index,
  )
  // 提示词结构拆解：只保留结构化字段，four_panel_prompt 已收口到生成链路，不再呈现
  const promptLocks = [
    ["服装 6 项", plainPromptText(asset.costume_text ?? (asset.kind === "character" ? identity?.prompt_locks?.outfit_form : ""))],
    ["外观 10 项", String(asset.appearance_text ?? identity?.prompt_locks?.face ?? "").trim()],
    ["英文外观锁（Appearance Lock）", String(asset.appearance_lock ?? identity?.prompt_locks?.outfit_detail ?? "").trim()],
    ["短锁", String(asset.short_lock ?? identity?.prompt_locks?.silhouette ?? "").trim()],
  ].filter((entry): entry is [string, string] => Boolean(entry[1]))
  const showTraitsCard =
    asset.kind === "character" ||
    Boolean(traits.length > 0 || marks.length > 0 || voice || behaviorCn || behaviorEn)
  const [copiedLabel, setCopiedLabel] = React.useState("")

  const copyLock = (label: string, text: string) => {
    if (!navigator.clipboard) return
    void navigator.clipboard.writeText(text).then(
      () => {
        setCopiedLabel(label)
        window.setTimeout(() => setCopiedLabel(""), 1500)
      },
      () => notify({ type: "error", msg: "复制失败，请手动选择文本" }),
    )
  }

  return (
    <div className="space-y-4">
      <section className="space-y-2 rounded-xl border border-border bg-card p-3">
        <h3 className="text-ui-label font-semibold text-foreground">基础设定</h3>
        <p className="text-ui-label leading-relaxed text-body-ink">{description || "（暂无设定描述）"}</p>
        {aliases.length > 0 ? <p className="text-ui-micro text-muted-foreground">别名：{aliases.join(" / ")}</p> : null}
        {identity?.entity_id ? <p className="font-mono text-ui-micro text-muted-foreground">{identity.entity_id}</p> : null}
      </section>

      {affiliation ? (
        <section className="space-y-2 rounded-xl border border-border bg-card p-3 text-ui-micro">
          <h3 className="text-ui-label font-semibold text-foreground">势力归属与阶层制式</h3>
          <div className="text-muted-foreground">
            {`${organization?.name || affiliation.org_name || "未知组织"} · ${affiliation.rank || "阶层未定"} · ${affiliation.membership_status || "unknown"}`}
          </div>
          {organization ? (
            <div className="space-y-1 text-muted-foreground">
              <div>组织主色：{organization.visual_palette || "—"}</div>
              <div>宗门徽记：{organization.insignia || "—"}</div>
              <div>外来者排异：{organization.outsider_contrast_rule || "—"}</div>
              {rankUniform ? (
                <div>
                  {`本阶制式：${rankUniform.palette || "—"} · ${rankUniform.fabric || "—"} · ${rankUniform.silhouette || "—"} · ${rankUniform.accessories || "无配饰"}`}
                </div>
              ) : null}
            </div>
          ) : null}
          {affiliation.evidence ? <div className="text-muted-foreground">原文依据：{affiliation.evidence}</div> : null}
        </section>
      ) : null}

      {showTraitsCard ? (
        <section className="space-y-2 rounded-xl border border-border bg-card p-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-ui-label font-semibold text-foreground">角色特征与声音档案</h3>
            {canEditIdentity ? (
              <Button size="xs" variant="outline" className="h-6" onClick={onEditIdentity}>
                <Fingerprint className="size-3" />编辑特征 / 身份
              </Button>
            ) : null}
          </div>
          <div className="space-y-2 rounded-md border border-border bg-stage-muted p-2.5 text-ui-micro">
            <div>
              <span className="text-muted-foreground">H3 音色句：</span>
              <span className="text-body-ink">{voice || "（暂无音色句）"}</span>
            </div>
            <div className="space-y-1">
              <span className="text-muted-foreground">持久特征</span>
              {traits.length > 0 ? traits.map((trait) => (
                <div key={trait.trait_id} className="rounded border border-border bg-background px-2 py-1">
                  <div className="flex flex-wrap items-center gap-1">
                    <span className="rounded bg-accent px-1">{TRAIT_CATEGORY_LABEL[trait.category] ?? trait.category}</span>
                    <span className="font-medium text-foreground">{trait.label_cn}</span>
                    <span className="text-muted-foreground">{traitLifecycleText(trait)}</span>
                    {trait.requires_full_body ? <span className="text-primary">R2 全身</span> : null}
                  </div>
                  {trait.visual_cue_cn ? <p className="text-muted-foreground">{trait.visual_cue_cn}</p> : null}
                  {trait.kinematic_en ? <p className="font-mono text-muted-foreground">{trait.kinematic_en}</p> : null}
                </div>
              )) : <p className="text-muted-foreground">暂无持久特征</p>}
            </div>
            {behaviorCn || behaviorEn ? (
              <div>
                <span className="text-muted-foreground">行为动作锁：</span>
                <span className="text-body-ink">{behaviorCn || "—"}</span>
                {behaviorEn ? <p className="font-mono text-muted-foreground">{behaviorEn}</p> : null}
              </div>
            ) : null}
            {marks.some((mark) => !mark.clear) ? (
              <div className="flex flex-wrap items-center gap-1">
                <span className="text-muted-foreground">外伤 / 状态标记：</span>
                {marks.filter((mark) => !mark.clear).map((mark) => (
                  <span key={mark.mark_id} className="rounded bg-warning/10 px-1.5 py-0.5 text-warning-strong">{mark.label}</span>
                ))}
              </div>
            ) : null}
          </div>
        </section>
      ) : null}

      {promptLocks.length > 0 ? (
        <details className="rounded-xl border border-border bg-stage-muted">
          <summary className="cursor-pointer px-3 py-2 text-ui-label font-semibold text-foreground">提示词结构拆解</summary>
          <div className="space-y-2 border-t border-border p-3">
            {promptLocks.map(([label, text]) => (
              <div key={label} className="space-y-1 rounded border border-border bg-background p-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-ui-micro font-medium text-foreground">{label}</span>
                  <Button size="icon-xs" variant="ghost" className="size-6" aria-label={`复制${label}`} onClick={() => copyLock(label, text)}>
                    {copiedLabel === label ? <Check className="size-3 text-success-strong" /> : <Copy className="size-3" />}
                  </Button>
                </div>
                <p className="line-clamp-4 select-text whitespace-pre-wrap break-words text-ui-micro leading-relaxed text-muted-foreground">{text}</p>
              </div>
            ))}
          </div>
        </details>
      ) : null}
    </div>
  )
}