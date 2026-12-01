import { Check } from "lucide-react"

import type { H3SegmentPayload } from "@/api/streaming"
import type { AssetListItem } from "@/types"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { cn } from "@/lib/utils"
import {
  segmentEditRuleHint,
  SHOT_DURATION_RANGE,
  sumShotDurations,
  validateSegmentDurations,
} from "@/lib/videoModel"
import {
  SegmentSubjectsCastingBar,
  ShotCastOverridesEditor,
} from "@/components/storyboard/SegmentCastingEditor"
import type {
  StoryboardWorkbenchActions,
  StoryboardWorkbenchConfig,
  StoryboardWorkbenchData,
  StoryboardWorkbenchState,
} from "@/components/onboarding/novel/stages/storyboardWorkbenchTypes"

export interface StoryboardSegmentCardProps {
  segment: H3SegmentPayload
  segmentIndex: number
  config: Pick<StoryboardWorkbenchConfig, "videoModelRule">
  data: Pick<StoryboardWorkbenchData, "segments" | "assetItems" | "looks" | "mediaIndex">
  actions: Pick<StoryboardWorkbenchActions, "onSaveSegmentCard" | "onUploadSegmentFrame">
  state: Pick<
    StoryboardWorkbenchState,
    | "cardDraft"
    | "cardCastingErrors"
    | "savingCard"
    | "setCardDraft"
    | "setEditingCardSeg"
  >
}

/**
 * 分镜卡编辑表单：只在 StoryboardWorkbench 的编辑弹窗内使用。
 * `onStartEditSegmentCard` 打开弹窗时必带 cardDraft，因此本组件只承载表单本体；
 * 卡片展示（段头徽标 / 镜头只读列表 / 成片预览）由导演台与右检查器承接，
 * 不再背着整套卡片渲染逻辑。
 */
export function StoryboardSegmentCard({
  segment: seg,
  segmentIndex,
  config: { videoModelRule },
  data: { segments: storyboardSegments, assetItems, looks, mediaIndex },
  actions: { onSaveSegmentCard: handleSaveSegmentCard, onUploadSegmentFrame },
  state: { cardDraft, cardCastingErrors, savingCard, setCardDraft, setEditingCardSeg },
}: StoryboardSegmentCardProps) {
  if (!cardDraft) return null
  const isFinalSegment = segmentIndex === storyboardSegments.length - 1
  const draftDurations = cardDraft.shots.map((shot) => shot.dur_sec)
  const draftTotalSeconds = sumShotDurations(draftDurations)
  const draftDurationError = validateSegmentDurations(videoModelRule, draftDurations, isFinalSegment)
  const draftTargetSeconds =
    typeof videoModelRule?.target_seconds === "number" &&
    Number.isFinite(videoModelRule.target_seconds)
      ? videoModelRule.target_seconds
      : null
  // 比例条分母：有目标秒数就用目标；尾段按平台上限；都没有才退回当前合计（不谎报 0%）
  const draftBarTarget =
    draftTargetSeconds ??
    (typeof videoModelRule?.max_seconds === "number"
      ? videoModelRule.max_seconds
      : (draftTotalSeconds ?? 0))
  const draftBarPct =
    draftBarTarget > 0
      ? Math.min(100, Math.round(((draftTotalSeconds ?? 0) / draftBarTarget) * 100))
      : 0

  return (
    <div className="flex flex-col gap-3">
      <div
        className={cn(
          "rounded-md border px-3 py-2 text-ui-label space-y-0.5",
          draftDurationError
            ? "border-destructive/40 bg-destructive/5"
            : "border-border bg-muted/30",
        )}
        role="status"
      >
        <p className="font-medium text-foreground">
          本段镜头合计：{draftTotalSeconds ?? "待填写"} 秒 · 目标：
          {draftTargetSeconds === null ? "按平台区间" : `${draftTargetSeconds} 秒`}
        </p>
        {/* 分段比例条：差多少秒不再靠心算，达标绿 / 超限红 */}
        <div className="flex items-center gap-2 pt-0.5" aria-hidden>
          <div className="relative h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-border/60">
            <div
              className={cn(
                "h-full rounded-full transition-[width] duration-200",
                draftDurationError ? "bg-destructive" : "bg-success",
              )}
              style={{ width: `${draftBarPct}%` }}
            />
          </div>
          <span className="text-ui-micro shrink-0 font-mono text-muted-foreground">
            {`${draftTotalSeconds ?? 0}/${draftBarTarget || "—"}s`}
          </span>
        </div>
        <p className="text-muted-foreground">
          {segmentEditRuleHint(videoModelRule, isFinalSegment)}
        </p>
        {draftDurationError ? (
          <p className="text-destructive">{draftDurationError}</p>
        ) : null}
      </div>
      <div className="space-y-1.5">
        <div className="text-ui-micro text-muted-foreground font-medium">本段概括</div>
        <textarea
          value={cardDraft.summary_cn}
          onChange={(e) => setCardDraft({ ...cardDraft, summary_cn: e.target.value })}
          className="w-full min-h-[52px] rounded-md border border-input bg-card px-3 py-2 text-ui-label leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
          placeholder="本段核心情节与视听冲突一句话"
        />
        <div className="grid grid-cols-2 gap-2 pt-1">
          <div className="space-y-1">
            <div className="text-ui-micro text-muted-foreground font-medium">声音（环境音/拟音）</div>
            <textarea
              value={cardDraft.soundscape_cn}
              onChange={(e) => setCardDraft({ ...cardDraft, soundscape_cn: e.target.value })}
              className="w-full min-h-[44px] rounded-md border border-input bg-card px-3 py-2 text-ui-label leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
              placeholder="竹剑破空声、晨间轻风"
            />
          </div>
          <div className="space-y-1">
            <div className="text-ui-micro text-muted-foreground font-medium">配乐</div>
            <textarea
              value={cardDraft.music_cn}
              onChange={(e) => setCardDraft({ ...cardDraft, music_cn: e.target.value })}
              className="w-full min-h-[44px] rounded-md border border-input bg-card px-3 py-2 text-ui-label leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
              placeholder="低张力弦乐缓慢脉冲"
            />
          </div>
        </div>
      </div>

      {cardDraft.subjects && cardDraft.subjects.length > 0 ? (
        <SegmentSubjectsCastingBar
          subjects={cardDraft.subjects}
          frameMode={cardDraft.frame_mode || "reference"}
          registryLooks={looks}
          assetItems={assetItems as AssetListItem[]}
          mediaIndex={mediaIndex}
          errorFindings={cardCastingErrors}
          onSubjectsChange={(nextSubjects) =>
            setCardDraft({ ...cardDraft, subjects: nextSubjects })
          }
          onFrameModeChange={(nextMode) =>
            setCardDraft({ ...cardDraft, frame_mode: nextMode })
          }
          onUploadFrame={(kind, file) => {
            void onUploadSegmentFrame(seg.segment_id, kind, file)
          }}
        />
      ) : null}

      {/* 镜头卡自然舒展：不套内部滚动框，长段由弹窗自身滚动，保存/取消用粘性尾栏兜住。 */}
      <div className="space-y-2.5 pr-0.5">
        {cardDraft.shots.map((sh, sIdx) => (
          <div key={sIdx} className="rounded-md border bg-card/90 p-3 text-ui-label space-y-1.5 shadow-2xs">
            <div className="flex items-center justify-between gap-2">
              <Badge variant="outline" className="px-1.5 py-0 text-ui-micro font-mono">
                镜头 {sh.no}
              </Badge>
              <div className="flex items-center gap-1.5 flex-1 justify-end">
                <input
                  value={sh.size}
                  onChange={(e) => {
                    const next = [...cardDraft.shots]
                    next[sIdx] = { ...sh, size: e.target.value }
                    setCardDraft({ ...cardDraft, shots: next })
                  }}
                  className="w-24 rounded-md border border-input bg-card px-2 py-1 text-ui-micro focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary"
                  placeholder="景别"
                />
                <input
                  value={sh.move}
                  onChange={(e) => {
                    const next = [...cardDraft.shots]
                    next[sIdx] = { ...sh, move: e.target.value }
                    setCardDraft({ ...cardDraft, shots: next })
                  }}
                  className="w-24 rounded-md border border-input bg-card px-2 py-1 text-ui-micro focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary"
                  placeholder="运镜"
                />
                <input
                  type="number"
                  min={SHOT_DURATION_RANGE.min}
                  max={SHOT_DURATION_RANGE.max}
                  step={0.5}
                  value={Number.isFinite(sh.dur_sec) ? sh.dur_sec : ""}
                  onChange={(e) => {
                    const next = [...cardDraft.shots]
                    next[sIdx] = { ...sh, dur_sec: e.target.valueAsNumber }
                    setCardDraft({ ...cardDraft, shots: next })
                  }}
                  className="w-16 rounded-md border border-input bg-card px-2 py-1 text-ui-micro focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary"
                  title={`本镜时长（${SHOT_DURATION_RANGE.min}~${SHOT_DURATION_RANGE.max} 秒）`}
                />
                <span className="text-ui-micro text-muted-foreground">s</span>
              </div>
            </div>
            <textarea
              value={sh.action_cn}
              onChange={(e) => {
                const next = [...cardDraft.shots]
                next[sIdx] = { ...sh, action_cn: e.target.value }
                setCardDraft({ ...cardDraft, shots: next })
              }}
              className="w-full min-h-[56px] rounded-md border border-input bg-card px-3 py-2 text-ui-label leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
              placeholder="画面：角色动作、微表情、环境细节"
            />
            <textarea
              value={sh.dialogue_text}
              onChange={(e) => {
                const next = [...cardDraft.shots]
                next[sIdx] = { ...sh, dialogue_text: e.target.value }
                setCardDraft({ ...cardDraft, shots: next })
              }}
              className="w-full min-h-[40px] rounded-md border border-input bg-primary/5 px-3 py-2 text-ui-label text-primary leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
              placeholder="台词 叶飞（心声）：一个月！只剩一个月！（每行一条，可标心声/画外音）"
            />
            {cardDraft.subjects && cardDraft.subjects.length > 0 ? (
              <ShotCastOverridesEditor
                shotNo={sh.no}
                subjects={cardDraft.subjects}
                overrides={sh.cast_overrides || []}
                registryLooks={looks}
                errorFindings={cardCastingErrors}
                onChange={(nextOverrides) => {
                  const next = [...cardDraft.shots]
                  next[sIdx] = { ...sh, cast_overrides: nextOverrides }
                  setCardDraft({ ...cardDraft, shots: next })
                }}
              />
            ) : null}
          </div>
        ))}
      </div>

      {/* 粘性操作尾栏：镜头再多也不用滚回段首找「保存」 */}
      <div className="sticky bottom-0 z-10 -mx-1 flex flex-wrap items-center justify-between gap-2 rounded-md border-t border-border bg-card/95 px-1 py-2 backdrop-blur">
        <span className="text-ui-micro min-w-0 text-muted-foreground">
          保存后自动重编译本段出片提示词
        </span>
        <div className="flex items-center gap-2">
          <Button
            size="xs"
            variant="outline"
            className="h-7 cursor-pointer"
            onClick={() => {
              setEditingCardSeg(null)
              setCardDraft(null)
            }}
          >
            取消
          </Button>
          <Button
            size="sm"
            variant="default"
            className="gap-1 bg-success hover:bg-success/90 text-success-foreground cursor-pointer"
            disabled={savingCard[seg.segment_id] === true}
            onClick={() => void handleSaveSegmentCard(seg.segment_id)}
          >
            {savingCard[seg.segment_id] ? <Spinner className="size-3" /> : <Check className="size-3" />}
            保存分镜卡（自动更新出片提示词）
          </Button>
        </div>
      </div>
    </div>
  )
}
