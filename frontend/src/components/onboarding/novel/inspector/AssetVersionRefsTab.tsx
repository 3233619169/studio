import * as React from "react"
import { Download, Maximize2, Star } from "lucide-react"

import type { H3SegmentPayload } from "@/api/streaming"
import { mediaObjectUrl, type MediaRole } from "@/api/actions"
import { Button } from "@/components/ui/button"
import { ROLE_ASPECT_RATIO, ROLE_LABEL_MAP } from "@/lib/novelFlow/storyboard"
import { absoluteTimeLabel, relativeTimeLabel } from "@/lib/relativeTime"
import type { AssetListItem, AssetMediaIndex } from "@/types"

import { collectVersionEntries, type MediaEntryWithHero } from "./mediaSelection"

export interface AssetVersionRefsTabProps {
  asset: AssetListItem
  project?: string
  activeRoleMap: AssetMediaIndex[string]
  /** PRIMARY + OPTIONAL + UPSTREAM 视角全集（版本栈的统计范围）。 */
  allRoles: readonly MediaRole[]
  heroRole: MediaRole
  heroBusy: boolean
  referencedSegments: H3SegmentPayload[]
  onSelectRole: (role: MediaRole) => void
  onSetHero?: (entry: MediaEntryWithHero, role: MediaRole) => void
  onJumpSegment?: (segmentId: number) => void
  onJumpChapter?: (chapter: number) => void
  onLightbox?: (payload: { url: string; name: string; subtitle?: string }) => void
}

export function AssetVersionRefsTab({
  asset,
  project,
  activeRoleMap,
  allRoles,
  heroRole,
  heroBusy,
  referencedSegments,
  onSelectRole,
  onSetHero,
  onJumpSegment,
  onJumpChapter,
  onLightbox,
}: AssetVersionRefsTabProps) {
  const versionEntries = React.useMemo(
    () => collectVersionEntries(activeRoleMap, allRoles),
    [activeRoleMap, allRoles],
  )

  return (
    <div className="space-y-4">
      <section className="space-y-2">
        <h3 className="text-ui-label font-semibold text-foreground">版本记录</h3>
        {versionEntries.length === 0 ? (
          <p className="text-ui-micro text-muted-foreground">当前造型尚未生成或上传图片</p>
        ) : (
          <div className="space-y-2">
            {versionEntries.map(({ role, entry }) => {
              const url = mediaObjectUrl(entry.file, project)
              return (
                <article key={entry.media_id} className="flex items-center gap-3 rounded-xl border border-border bg-card p-2.5">
                  <button
                    type="button"
                    aria-label={`查看大图 ${ROLE_LABEL_MAP[role]} v${entry.version}`}
                    disabled={!onLightbox}
                    onClick={() => onLightbox?.({ url, name: asset.name, subtitle: ROLE_LABEL_MAP[role] })}
                    className="size-12 shrink-0 cursor-zoom-in overflow-hidden rounded-lg border border-border bg-stage focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-default"
                  >
                    <img
                      src={url}
                      alt={`${ROLE_LABEL_MAP[role]} v${entry.version} 缩略图`}
                      className="size-full object-cover transition-transform duration-200 hover:scale-105"
                    />
                  </button>
                  <button
                    type="button"
                    onClick={() => onSelectRole(role)}
                    title="切换到此视角"
                    className="min-w-0 flex-1 cursor-pointer text-left"
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-ui-label font-medium text-foreground">{ROLE_LABEL_MAP[role]}</span>
                      <span className="font-mono text-ui-micro text-muted-foreground">{`v${entry.version}`}</span>
                      <span className="text-ui-micro text-muted-foreground">{ROLE_ASPECT_RATIO[role]}</span>
                      {entry.integrity !== "ok" ? (
                        <span className="rounded bg-warning/10 px-1 text-ui-micro text-warning-strong">文件异常</span>
                      ) : null}
                    </div>
                    <div className="text-ui-micro text-muted-foreground" title={absoluteTimeLabel(entry.created_at ?? "")}>
                      {relativeTimeLabel(entry.created_at ?? "")}
                    </div>
                  </button>
                  <div className="flex shrink-0 items-center gap-1">
                    {entry.is_hero ? (
                      <span className="rounded-full bg-success/15 px-2 py-0.5 text-ui-micro font-medium text-success-strong">当前主图</span>
                    ) : role === heroRole && entry.integrity === "ok" && onSetHero ? (
                      <Button size="xs" variant="outline" className="h-6 gap-1" disabled={heroBusy} onClick={() => onSetHero(entry, role)}>
                        <Star className="size-3" />设为主图
                      </Button>
                    ) : null}
                    {onLightbox ? (
                      <Button
                        size="icon-xs"
                        variant="ghost"
                        className="size-7"
                        aria-label="放大预览"
                        onClick={() => onLightbox({ url, name: asset.name, subtitle: ROLE_LABEL_MAP[role] })}
                      >
                        <Maximize2 className="size-3" />
                      </Button>
                    ) : null}
                    <a
                      href={url}
                      download
                      aria-label="下载原图"
                      className="flex size-7 cursor-pointer items-center justify-center rounded-md text-muted-foreground hover:text-foreground"
                    >
                      <Download className="size-3" />
                    </a>
                  </div>
                </article>
              )
            })}
          </div>
        )}
      </section>

      <section className="space-y-2 border-t border-border pt-3">
        <h3 className="text-ui-label font-semibold text-foreground">引用分镜</h3>
        {referencedSegments.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {referencedSegments.map((segment) => (
              <Button
                key={segment.segment_id}
                size="xs"
                variant="outline"
                className="h-6"
                onClick={() => onJumpSegment?.(segment.segment_id)}
                disabled={!onJumpSegment}
              >
                {`段 ${segment.segment_id}`}
              </Button>
            ))}
          </div>
        ) : (
          <p className="text-ui-micro text-muted-foreground">暂未被分镜引用</p>
        )}
      </section>

      {asset.chapters?.length ? (
        <section className="space-y-2 border-t border-border pt-3">
          <h3 className="text-ui-label font-semibold text-foreground">引用章节</h3>
          <div className="flex flex-wrap gap-1.5">
            {asset.chapters.map((chapter) => (
              <Button
                key={chapter}
                size="xs"
                variant="outline"
                className="h-6"
                onClick={() => onJumpChapter?.(chapter)}
                disabled={!onJumpChapter}
              >
                {`第 ${chapter} 章`}
              </Button>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  )
}