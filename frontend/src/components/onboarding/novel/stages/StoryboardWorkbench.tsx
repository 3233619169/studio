import * as React from "react"
import {
  ArrowLeft,
  ArrowRight,
  Clapperboard,
  Copy,
  Download,
  Eye,
  Film,
  Pencil,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Square,
  Volume2,
} from "lucide-react"

import { ChapterScriptLiveCanvas } from "@/components/onboarding/novel/ChapterScriptLiveCanvas"
import { StoryboardParamsControls } from "@/components/onboarding/novel/StoryboardParamsControls"
import { StoryboardBoard } from "@/components/onboarding/novel/StoryboardBoard"
import { StoryboardFilmStrip } from "@/components/onboarding/novel/StoryboardFilmStrip"
import { ConfirmDialog } from "@/components/onboarding/novel/ConfirmDialog"
import { StageEmpty } from "@/components/common/StageEmpty"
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
import { Spinner } from "@/components/ui/spinner"
import { StoryboardReelDialog } from "@/components/onboarding/novel/stages/StoryboardReelDialog"
import { StoryboardSegmentCard } from "@/components/onboarding/novel/stages/StoryboardSegmentCard"
import { StoryboardShotList } from "@/components/onboarding/novel/stages/StoryboardShotList"
import { VideoBatchDialog } from "@/components/onboarding/novel/stages/VideoBatchDialog"
import { cn } from "@/lib/utils"
import { promptTrackOf } from "@/lib/videoModel"
import type { StoryboardWorkbenchProps } from "@/components/onboarding/novel/stages/storyboardWorkbenchTypes"

function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds))
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`
}

/** ref_images 投影里 role=first_frame 的槽位图 URL；没有返回空串 */
function firstFrameRefUrl(segment: { ref_images?: ReadonlyArray<{ role?: string; image_url?: string }> } | null): string {
  const ref = segment?.ref_images?.find((image) => image.role === "first_frame" && image.image_url)
  return ref?.image_url || ""
}

export function StoryboardWorkbench({
  config,
  data,
  actions,
  state,
}: StoryboardWorkbenchProps) {
  const {
    currentEp,
    segments,
    shots,
    staleSegments,
    focusedSegment,
    assetItems,
    promptBusy,
    promptPreflight,
    promptBadge,
    chapter,
    streamMessages,
    streamRequest,
  } = data
  const {
    videoModelLabel,
    projectFormat,
    onFormatChange,
  } = config
  const {
    setDetailTab,
    onShowCanvas,
    onHideCanvas,
    onStop,
    onStartStoryboard,
    onEnsurePrompts,
    onRegenerateAllStoryboard,
    onConfirmVideoBatch,
    onDownloadSegmentAssets,
    onFocusSegment,
  } = actions
  const {
    scriptDone,
    runningChapter,
    isCurrentChapterStoryboardRunning,
    currentStoryboardStatus,
    streamingActive,
    isCancelling,
    canvasStoryboardShown,
    storyboardLoading,
    storyboardSettled,
    backgroundStoryboard,
    storyboardViewMode,
    copiedSegment,
    copiedSeedance,
    reconfirmRegenOpen,
    overrideConfirmSegId,
    reelOpen,
    videoBatchOpen,

    editingCardSeg,
    setStoryboardViewMode,
    setFocusSegmentId,
    setReconfirmRegenOpen,
    setOverrideConfirmSegId,
    setReelOpen,
    setVideoBatchOpen,
  } = state

  const totalSeconds = segments.reduce((sum, segment) => sum + (segment.duration_sec || 0), 0)
  const videoBatchSelectableCount = segments.filter((segment) => !segment.video_url && segment.prompt_state !== "stale").length
  const focusedIndex = focusedSegment ? segments.findIndex((segment) => segment.segment_id === focusedSegment.segment_id) : -1
  const focusedFrame = focusedSegment ? firstFrameRefUrl(focusedSegment) : ""
  // 编辑分镜卡只对真源段（shots 带中文 size 字段）开放；legacy 英文解析段不给编辑入口
  const hasCardSource = focusedSegment
    ? Boolean(focusedSegment.shots && focusedSegment.shots.length > 0 && (focusedSegment.shots[0] as any).size !== undefined)
    : false
  const isSeedance = promptTrackOf(config.videoModel) === "seedance"
  const copied = focusedSegment ? (isSeedance ? copiedSeedance : copiedSegment) === focusedSegment.segment_id : false
  /** 「重新分镜」入口：已有分镜才出现；跑批中或本章剧本正在写时禁用 */
  const hasStoryboard = Boolean(onStartStoryboard) && (segments.length > 0 || shots.length > 0)
  const regenerateDisabled = isCurrentChapterStoryboardRunning || runningChapter === currentEp
  /** 推演画布手动入口：有流式正文或有落账结果才挂出 */
  const canViewCanvas =
    currentEp !== null &&
    (isCurrentChapterStoryboardRunning ||
      currentStoryboardStatus === "done" ||
      currentStoryboardStatus === "failed" ||
      segments.length > 0 ||
      shots.length > 0)

  const reelSegments = React.useMemo(
    () => segments.map((segment) => {
      const firstShot = segment.shots?.[0]
      const dialogue = typeof firstShot?.dialogue === "string" ? firstShot.dialogue : ""
      const description = typeof firstShot?.description === "string" ? firstShot.description : ""
      return {
        segment_id: segment.segment_id,
        duration_sec: segment.duration_sec,
        video_url: segment.video_url,
        summary: segment.summary,
        subtitle: dialogue || description || segment.summary,
        prompt_state: segment.prompt_state,
      }
    }),
    [segments],
  )

  const videoBatchCandidates = React.useMemo(
    () => segments.map((segment) => ({
      segmentId: segment.segment_id,
      durationLabel: segment.duration_label || `${segment.duration_sec}s`,
      modelLabel: videoModelLabel,
      promptState: segment.prompt_state,
      hasVideo: Boolean(segment.video_url),
      staleReason: segment.prompt_note,
    })),
    [segments, videoModelLabel],
  )

  const navigateSegment = (delta: number) => {
    if (segments.length === 0) return
    const nextIndex = (focusedIndex + delta + segments.length) % segments.length
    const next = segments[nextIndex]
    setStoryboardViewMode("segments")
    setFocusSegmentId(next.segment_id)
    onFocusSegment(next.segment_id)
  }

  const copyFocusedPrompt = () => {
    if (!focusedSegment) return
    if (isSeedance) void actions.onCopySeedancePrompt(focusedSegment)
    else void actions.onCopySegmentPrompt(focusedSegment)
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5 bg-canvas">
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl bg-background surface-island">
      <div className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-border bg-background px-4 rounded-t-2xl">
        <div className="flex min-w-0 items-center gap-3">
          <h2 className="text-ui-heading shrink-0 font-semibold tracking-tight text-foreground">分镜导演台</h2>
          <span className="shrink-0 rounded-full border border-border bg-card px-2.5 py-0.5 text-ui-label font-mono text-body-ink tabular-nums">
            {segments.length > 0 ? `${segments.length} 段 · ${formatDuration(totalSeconds)}` : shots.length > 0 ? `${shots.length} 镜` : "尚未规划分镜"}
          </span>
          <div className="flex h-9 shrink-0 items-center gap-1 rounded-xl border border-border-strong bg-stage-muted p-1" role="group" aria-label="分镜视图">
            <button type="button" aria-pressed={storyboardViewMode !== "board"} onClick={() => setStoryboardViewMode("segments")} className={cn("h-7 cursor-pointer rounded-lg px-3.5 text-ui-label font-semibold transition-colors", storyboardViewMode !== "board" ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground")}>导演台</button>
            <button type="button" aria-pressed={storyboardViewMode === "board"} onClick={() => setStoryboardViewMode("board")} className={cn("h-7 cursor-pointer rounded-lg px-3.5 text-ui-label font-semibold transition-colors", storyboardViewMode === "board" ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground")}>网格板</button>
          </div>
          {isCurrentChapterStoryboardRunning ? (
            <Badge variant="info" size="sm" className="gap-1"><Spinner className="size-3" />规划中</Badge>
          ) : promptBadge.label ? (
            <Badge variant={promptBadge.tone} size="sm">{promptBadge.label}</Badge>
          ) : null}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {(staleSegments.length > 0 || promptPreflight[currentEp]?.prompts_note) && onEnsurePrompts ? (
            <Button size="xs" variant="ghost" disabled={promptBusy[currentEp] === true || isCurrentChapterStoryboardRunning} onClick={() => onEnsurePrompts(currentEp)} className="h-7 gap-1 text-ui-micro">
              <RefreshCw className={cn("size-3 text-info-strong", promptBusy[currentEp] === true && "animate-spin")} />补齐提示词
            </Button>
          ) : null}
          {/* 重新分镜紧挨补齐提示词：两者都是「让提示词/分镜重新落账」的入口 */}
          {hasStoryboard ? (
            <Button
              size="xs"
              variant="ghost"
              disabled={regenerateDisabled}
              onClick={() => setReconfirmRegenOpen(true)}
              title="基于当前剧本正稿与资产库重新拆解中文分镜卡"
              className="h-7 gap-1 text-ui-micro"
            >
              <RotateCcw className="size-3 text-info-strong" />重新分镜
            </Button>
          ) : null}
          {canViewCanvas && !canvasStoryboardShown ? (
            <Button size="xs" variant="ghost" onClick={onShowCanvas} className="h-7 gap-1 text-ui-micro"><Eye className="size-3" />查看推演</Button>
          ) : null}
          {videoBatchSelectableCount > 0 ? (
            <Button size="xs" variant="outline" onClick={() => setVideoBatchOpen(true)} className="h-8 gap-1 rounded-lg border-border-strong bg-secondary px-3 text-ui-label text-foreground has-[>svg]:px-3">
              <Download className="size-3" />批量导出出片包 ({videoBatchSelectableCount})
            </Button>
          ) : null}
          {canvasStoryboardShown ? (
            <Button size="xs" variant="ghost" onClick={onHideCanvas} className="h-7 gap-1 text-ui-micro"><Film className="size-3" />返回导演台</Button>
          ) : null}
        </div>
      </div>

      {canvasStoryboardShown ? (
        <div className="min-h-0 flex-1">
          <ChapterScriptLiveCanvas
            chapter={chapter}
            streamMessages={streamMessages}
            streamRequest={streamRequest}
            streamingActive={streamingActive || isCurrentChapterStoryboardRunning}
            isAssetExtract={false}
            isStoryboard
            existingAssets={assetItems}
            existingShots={shots.map((shot) => shot.action || shot.heading)}
            onSwitchToScript={actions.onRefreshAssets}
            onOpenAssetManage={actions.onOpenAssetManage}
            onStartStoryboard={onStartStoryboard}
          />
        </div>
      ) : storyboardViewMode === "board" && segments.length > 0 ? (
        <StoryboardBoard segments={segments} onOpen={actions.onOpenSegment} />
      ) : segments.length > 0 && focusedSegment ? (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="grid min-h-0 flex-1 grid-cols-12 gap-3 p-3.5">
              <div className="col-span-7 flex min-h-0 flex-1 flex-col">
                <div className="flex-1 min-h-0 flex items-center justify-center overflow-hidden rounded-xl border border-border bg-stage p-3">
                <div className="relative flex aspect-video max-h-full w-full items-center justify-center overflow-hidden rounded border border-border bg-canvas">
                  {focusedSegment.video_url ? (
                    <video src={focusedSegment.video_url} controls playsInline preload="metadata" className="size-full object-contain" />
                  ) : focusedFrame ? (
                    <img src={focusedFrame} alt={`段 ${focusedSegment.segment_id} 首帧`} className="size-full object-cover" />
                  ) : (
                    <div className="flex size-full flex-col items-center justify-center gap-3 p-6 text-center">
                      <Clapperboard className="size-7 text-muted-foreground" strokeWidth={1.25} />
                      <p className="text-ui-label max-w-md text-body-ink">{focusedSegment.summary || `段 ${focusedSegment.segment_id} 尚未生成画面`}</p>
                      {(focusedSegment.ref_images?.length ?? 0) > 0 ? (
                        <div className="flex items-center gap-1.5">
                          {focusedSegment.ref_images?.slice(0, 6).map((ref, index) => (
                            <span key={`${ref.code}-${index}`} className="size-9 overflow-hidden rounded-md border border-border bg-secondary">
                              {ref.image_url ? <img src={ref.image_url} alt={ref.name} className="size-full object-cover" /> : <span className="flex size-full items-center justify-center text-ui-micro text-muted-foreground">{index + 1}</span>}
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  )}
                </div>
              </div>

              <div className="mt-2.5 flex h-10 shrink-0 items-center justify-between">
                <div className="flex items-center gap-1.5">
                  <Button size="xs" variant="outline" onClick={() => navigateSegment(-1)} className="h-8 gap-1 rounded-lg border-border-strong bg-secondary text-foreground"><ArrowLeft className="size-3" />上一段</Button>
                  <span className="px-2 font-mono text-ui-label text-muted-foreground tabular-nums">{String(focusedIndex + 1).padStart(2, "0")} / {String(segments.length).padStart(2, "0")}</span>
                  <Button size="xs" variant="outline" onClick={() => navigateSegment(1)} className="h-8 gap-1 rounded-lg border-border-strong bg-secondary text-foreground">下一段<ArrowRight className="size-3" /></Button>
                </div>
                <div className="flex items-center gap-1">
                  <Button size="icon-xs" variant="ghost" onClick={() => onDownloadSegmentAssets(focusedSegment.segment_id)} aria-label="下载参考图" title="下载参考图"><Download className="size-3.5" /></Button>
                  <Button size="icon-xs" variant="ghost" onClick={copyFocusedPrompt} aria-label="复制提示词" title="复制提示词">{copied ? <Copy className="size-3.5 text-success-strong" /> : <Copy className="size-3.5" />}</Button>
                </div>
              </div>
            </div>

            <div className="col-span-5 flex min-h-0 flex-col overflow-hidden rounded-xl border border-border bg-card surface-inset">
              <div className="flex h-11 shrink-0 items-center justify-between border-b border-border px-4">
                <span className="text-ui-title font-semibold text-foreground">本段分镜 ({focusedSegment.shots?.length ?? 0} 镜 · {focusedSegment.duration_sec ?? 0}s)</span>
                {/* 编辑分镜卡唯一入口：真源段才可编辑，legacy 段禁用并说明原因 */}
                <Button
                  size="icon-xs"
                  variant="ghost"
                  onClick={() => actions.onStartEditSegmentCard(focusedSegment)}
                  aria-label="编辑分镜卡"
                  className="size-6"
                  disabled={!hasCardSource}
                  title={hasCardSource ? "编辑分镜卡" : "仅真源分镜卡（含中文镜头拆解）可编辑"}
                >
                  <Pencil className="size-3" />
                </Button>
              </div>
              <div className="min-h-0 flex-1 divide-y divide-border/60 overflow-y-auto">
                {(focusedSegment.shots ?? []).map((shot, index) => {
                  const header = typeof shot.header === "string" ? shot.header : ""
                  const parts = header.split(/[｜|·]/).map((part) => part.trim()).filter(Boolean)
                  const description = typeof shot.description === "string" ? shot.description : ""
                  const dialogue = typeof shot.dialogue === "string" ? shot.dialogue : ""
                  return (
                    <div key={shot.local_id ?? index} className="px-4 py-3">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-ui-micro font-semibold text-info-strong">S{String(shot.local_id ?? index + 1).padStart(2, "0")}</span>
                        <span className="rounded bg-accent px-1.5 py-0.5 text-ui-micro text-foreground">{[parts[0], parts[1]].filter(Boolean).join(" · ") || "中景 · 固定"}</span>
                        <span className="ml-auto font-mono text-ui-micro text-muted-foreground">{shot.dur_sec != null ? `${shot.dur_sec}s` : parts.find((part) => /^\d+(?:\.\d+)?s$/.test(part)) ?? "—"}</span>
                      </div>
                      {description ? <p className="mt-1 text-ui-body leading-relaxed text-body-ink">{description}</p> : null}
                      {dialogue ? <p className="mt-1 border-l-2 border-border-strong pl-2.5 text-ui-label text-muted-foreground">{dialogue}</p> : null}
                    </div>
                  )
                })}
              </div>
              <div className="flex h-8 shrink-0 items-center gap-2 border-t border-border bg-background px-3.5 text-ui-micro text-muted-foreground">
                <Volume2 className="size-3.5 shrink-0" />
                <span className="truncate">{[focusedSegment.soundscape_cn, focusedSegment.music_cn].filter(Boolean).join(" · ") || "暂无音效与 BGM 提示"}</span>
              </div>
            </div>
            </div>
        </div>
      ) : !scriptDone ? (
        <StageEmpty icon={Clapperboard} title="请先生成本章短剧正稿" description="视听分镜需要基于改编完成的短剧剧本，以便按节奏拆解镜头调度与机位。" action={{ label: "前往改编剧本", onClick: () => setDetailTab("script") }} />
      ) : backgroundStoryboard ? (
        <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
          <Spinner className="size-6 text-info" />
          <h3 className="text-ui-body font-semibold">第 {currentEp} 章分镜后台生成中…</h3>
          <p className="text-ui-label text-muted-foreground">可以离开页面，跑完自动落盘刷新。</p>
          {actions.onStopBackgroundStoryboard ? <Button size="sm" variant="outline" onClick={() => actions.onStopBackgroundStoryboard?.(currentEp)} disabled={state.backgroundStopping}>{state.backgroundStopping ? "正在停…" : "停止生成"}</Button> : null}
        </div>
      ) : storyboardLoading || !storyboardSettled ? (
        <div className="flex h-full flex-col items-center justify-center gap-3 p-8"><Spinner className="size-6 text-info" /><p className="text-ui-label text-muted-foreground">正在读取本章分镜…</p></div>
      ) : shots.length > 0 ? (
        <StoryboardShotList currentEp={currentEp} shots={shots} hasSegments={false} promptNotices={data.promptNotices[currentEp]} segmentNotices={data.segmentNotices[currentEp]} onGeneratePrompts={() => setReconfirmRegenOpen(true)} />
      ) : (
        <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
          <div className="mb-4 flex size-14 items-center justify-center rounded-2xl border border-border-strong bg-card text-foreground shadow-sm"><Clapperboard className="size-6" /></div>
          <h3 className="text-ui-display font-semibold tracking-tight text-foreground">本章分镜与出片提示词尚未规划</h3>
          <p className="text-ui-body max-w-md leading-relaxed text-muted-foreground">根据本章短剧正稿规划景别运镜与视听节奏，并生成多段分镜与视频提示词。</p>
          {data.promptNotices[currentEp]?.length ? (
            <p className="text-ui-label max-w-lg text-muted-foreground">{data.promptNotices[currentEp]?.join(" · ")}</p>
          ) : null}
          {/* 生成前空态同样给出行内参数：弹窗撤掉后，首拆前仍要能定模型与画幅 */}
          <div className="mt-2 flex w-full max-w-md flex-col gap-1.5">
            <StoryboardParamsControls
              videoModel={config.videoModel}
              videoModelLocked={config.videoModelLocked}
              videoModelHint={config.videoModelHint}
              onVideoModelChange={config.onVideoModelChange}
              format={projectFormat}
              formatSaving={config.formatSaving}
              onFormatChange={onFormatChange}
              locked={isCurrentChapterStoryboardRunning}
            />
            <span className="text-ui-micro text-muted-foreground">生成前设定：模型、画幅与分辨率决定提示词编译与出片参数</span>
          </div>
          {onStartStoryboard ? <Button size="sm" onClick={() => { onShowCanvas(); onStartStoryboard(currentEp) }} className="mt-2 h-10 gap-1.5 rounded-lg bg-cta px-5 text-ui-body font-semibold text-cta-foreground shadow-sm hover:bg-cta-hover"><Clapperboard className="size-3.5" />一键生成分镜与提示词</Button> : null}
        </div>
      )}
      </div>

      {!canvasStoryboardShown && storyboardViewMode !== "board" && segments.length > 0 && focusedSegment ? (
        <StoryboardFilmStrip
          dock
          segments={segments.map((segment) => ({
            segment_id: segment.segment_id,
            duration_sec: segment.duration_sec,
            shot_count: segment.shot_count,
            prompt_state: segment.prompt_state,
            video_url: segment.video_url,
            summary: segment.summary,
            frame_url: segment.video_url ? "" : firstFrameRefUrl(segment),
          }))}
          activeId={focusedSegment.segment_id}
          onJump={onFocusSegment}
          onOpenReel={() => setReelOpen(true)}
        />
      ) : null}

      {focusedSegment && editingCardSeg === focusedSegment.segment_id ? (
        <Dialog open onOpenChange={(open) => { if (!open) state.setEditingCardSeg(null) }}>
          <DialogContent className="max-h-[90vh] max-w-3xl overflow-y-auto">
            <DialogHeader>
              <DialogTitle>编辑段 {focusedSegment.segment_id} 分镜卡</DialogTitle>
              <DialogDescription>修改中文分镜卡后保存，系统会按当前出片规则重新编译本段提示词。</DialogDescription>
            </DialogHeader>
            <StoryboardSegmentCard
              segment={focusedSegment}
              segmentIndex={focusedIndex}
              config={config}
              data={data}
              actions={actions}
              state={state}
            />
          </DialogContent>
        </Dialog>
      ) : null}

      <StoryboardReelDialog open={reelOpen} onOpenChange={setReelOpen} segments={reelSegments} chapterLabel={`第 ${currentEp} 章`} />
      <VideoBatchDialog open={videoBatchOpen} onOpenChange={setVideoBatchOpen} candidates={videoBatchCandidates} onConfirm={(segmentIds) => void onConfirmVideoBatch(segmentIds)} />

      <Dialog open={reconfirmRegenOpen} onOpenChange={setReconfirmRegenOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><RefreshCw className="size-4 text-info-strong" />重新生成第 {currentEp} 章分镜与提示词？</DialogTitle>
            <DialogDescription className="text-ui-label mt-2 leading-relaxed text-muted-foreground">重新规划将基于当前剧本正稿与资产库，重新拆解为中文分镜卡，并自动编译双语出片提示词（旧分镜与手改稿将被覆盖）。</DialogDescription>
          </DialogHeader>
          <DialogFooter className="mt-4 gap-2">
            <Button variant="outline" size="sm" onClick={() => setReconfirmRegenOpen(false)}>取消</Button>
            <Button size="sm" onClick={() => onRegenerateAllStoryboard(currentEp)} className="gap-1.5"><RefreshCw className="size-3.5" />确认重新规划</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={overrideConfirmSegId !== null}
        onOpenChange={(open) => { if (!open) setOverrideConfirmSegId(null) }}
        title="覆盖手改提示词稿？"
        description="该段有手改提示词稿；保存分镜卡将覆盖手改稿并重新编译，是否继续？"
        body={<span className="text-ui-label">{`段 ${overrideConfirmSegId ?? ""} 的手改稿会被分镜卡编译结果替换，覆盖后不可撤销。`}</span>}
        cancelLabel="取消"
        confirmLabel="覆盖并重新编译"
        onConfirm={() => { const segId = overrideConfirmSegId; setOverrideConfirmSegId(null); if (segId !== null) void actions.onSaveSegmentCard(segId, true) }}
      />

      {isCurrentChapterStoryboardRunning && !canvasStoryboardShown ? (
        <div className="pointer-events-none fixed right-4 bottom-4 z-40 flex items-center gap-2 rounded-md border border-border bg-card px-3 py-2 text-ui-micro text-muted-foreground shadow-xl">
          <Spinner className="size-3 text-info" />正在重新拆解本章中文分镜卡
          <button type="button" onClick={onStop} disabled={isCancelling} className="pointer-events-auto ml-2 flex items-center gap-1 text-foreground hover:text-foreground"><Square className="size-3 fill-current" />{isCancelling ? "停止中" : "停止"}</button>
        </div>
      ) : null}
    </div>
  )
}
