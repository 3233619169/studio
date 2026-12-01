import type * as React from "react"

import type {
  AssetListItem,
  AssetMediaIndex,
  ChapterItem,
  RegistryLook,
  ShotCastOverride,
  SubjectSlotModel,
} from "@/types"
import type {
  H3SegmentPayload,
  PromptsPreflightResponse,
  StoryboardViewShot,
  VideoModelRule,
} from "@/api/streaming"
import type { FlowMessage, FlowRequestState } from "@/lib/novelFlow"
import type { VideoModel } from "@/lib/videoModel"
import type { CastingErrorFinding } from "@/components/storyboard/SegmentCastingEditor"

export type StoryboardShotItem = StoryboardViewShot

export interface StoryboardCardDraft {
  summary_cn: string
  soundscape_cn: string
  music_cn: string
  frame_mode?: "reference" | "first_last"
  subjects?: SubjectSlotModel[]
  shots: Array<{
    no: number
    size: string
    move: string
    dur_sec: number
    action_cn: string
    dialogue_text: string
    cast_overrides?: ShotCastOverride[]
  }>
}

/** 段号只在章内唯一，跨章任务态必须带章号隔离。 */
export const videoJobKey = (chapter: number, segId: number) => `${chapter}:${segId}`

export interface StoryboardWorkbenchConfig {
  videoModel: VideoModel
  videoModelLocked: boolean
  videoModelHint: string
  videoModelLabel: string
  videoModelRule: VideoModelRule | null
  projectFormat: { ratio: string; resolution: string }
  formatSaving: boolean
  onVideoModelChange?: (value: VideoModel) => void
  onFormatChange: (ratio: string, resolution: string) => void
}

export interface StoryboardWorkbenchData {
  currentEp: number
  segments: H3SegmentPayload[]
  shots: StoryboardShotItem[]
  staleSegments: H3SegmentPayload[]
  focusedSegment: H3SegmentPayload | null
  assetItems: AssetListItem[]
  looks: RegistryLook[]
  mediaIndex: AssetMediaIndex
  promptBusy: Record<number, boolean>
  promptPreflight: Record<number, PromptsPreflightResponse>
  promptNotices: Record<number, readonly string[]>
  segmentNotices: Record<number, { readonly warnings: readonly string[]; readonly errors: readonly string[] }>
  promptBadge: { label: string; tone: "muted" | "success" | "destructive" | "outline" | "info" | "default" | "secondary" }
  chapter: ChapterItem
  streamMessages: readonly FlowMessage[]
  streamRequest?: FlowRequestState
}

export interface StoryboardWorkbenchActions {
  setDetailTab: (tab: "script" | "assets" | "storyboard") => void
  onShowCanvas: () => void
  onHideCanvas: () => void
  onStop: () => void
  onStartStoryboard?: (ep: number) => void
  onOpenAssetManage?: () => void
  onStopBackgroundStoryboard?: (ep: number) => void
  onEnsurePrompts?: (ep: number) => void
  onSaveSegmentPrompt: (segId: number, text: string) => Promise<void>
  onCopySegmentPrompt: (seg: H3SegmentPayload) => Promise<void>
  onCopySeedancePrompt: (seg: H3SegmentPayload) => Promise<void>
  onDownloadSegmentAssets: (segId: number) => void
  onUploadSegmentVideo: (segId: number, file: File) => Promise<void>
  /** 首尾帧上传：kind 即 role，frame_key 绑定 (currentEp, segId)；媒体变化后由 asset_deps 判鲜自动联动 */
  onUploadSegmentFrame: (segId: number, kind: "first_frame" | "last_frame", file: File) => Promise<void>
  onRegenerateSingleSegment: (segId: number) => Promise<void>
  onRegenerateAllStoryboard: (ep: number) => void
  onStartEditSegmentCard: (seg: H3SegmentPayload) => void
  onSaveSegmentCard: (segId: number, force?: boolean) => Promise<void>
  onGenerateSegmentVideo: (seg: H3SegmentPayload, format: "h3" | "seedance") => Promise<void>
  onConfirmVideoBatch: (segmentIds: number[]) => Promise<void>
  onRefreshAssets: () => void
  onOpenSegment: (segmentId: number) => void
  onFocusSegment: (segmentId: number) => void
}

export interface StoryboardWorkbenchState {
  scriptDone: boolean
  runningChapter: number | null
  isCurrentChapterStoryboardRunning: boolean
  currentStoryboardStatus?: "running" | "done" | "failed"
  streamingActive: boolean
  isCancelling: boolean
  canvasStoryboardShown: boolean
  storyboardLoading: boolean
  storyboardSettled: boolean
  backgroundStoryboard: boolean
  backgroundStopping: boolean
  storyboardViewMode: "segments" | "shots" | "board"
  copiedSegment: number | null
  copiedSeedance: number | null
  editingCardSeg: number | null
  cardDraft: StoryboardCardDraft | null
  cardCastingErrors: CastingErrorFinding[]
  savingCard: Record<number, boolean>
  configDialogOpen: boolean
  reconfirmRegenOpen: boolean
  overrideConfirmSegId: number | null
  reelOpen: boolean
  videoBatchOpen: boolean
  videoBatchBusy: boolean
  setStoryboardViewMode: React.Dispatch<React.SetStateAction<"segments" | "shots" | "board">>
  setFocusSegmentId: React.Dispatch<React.SetStateAction<number | null>>
  setEditingCardSeg: React.Dispatch<React.SetStateAction<number | null>>
  setCardDraft: React.Dispatch<React.SetStateAction<StoryboardCardDraft | null>>
  setConfigDialogOpen: React.Dispatch<React.SetStateAction<boolean>>
  setReconfirmRegenOpen: React.Dispatch<React.SetStateAction<boolean>>
  setOverrideConfirmSegId: React.Dispatch<React.SetStateAction<number | null>>
  setReelOpen: React.Dispatch<React.SetStateAction<boolean>>
  setVideoBatchOpen: React.Dispatch<React.SetStateAction<boolean>>
}

export interface StoryboardWorkbenchProps {
  config: StoryboardWorkbenchConfig
  data: StoryboardWorkbenchData
  actions: StoryboardWorkbenchActions
  state: StoryboardWorkbenchState
}
