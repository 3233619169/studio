/**
 * Typed domain actions over the generated OpenAPI client.
 *
 * Every JSON call here goes through `studioApi`; the old `client.ts` endpoint
 * table is gone. Only SSE endpoints keep hand-written fetch plumbing, because
 * OpenAPI cannot express an event stream.
 */
import type {
  AssetBatchMutationRequest,
  AssetBatchMutationResponse,
  AssetListItem,
  AssetMediaItemResponse,
  AssetListV2Response,

  AssetPromptGenerateResponse,
  AssetPromptUpdateResponse,
  ChapterParseResponse,
  ChapterIndexResponse,
  DramaDeleteResult,
  DramaInfo,
  ChapterPlanJob,
  ChapterPlanResponse,
  HubData,

  NovelUploadResponse,
  PaidPreview,
  PipelineManifest,
  ResolveProposalsRequest,
  StudioTaskListResponse,
  ScriptChapterView,
  ScriptRefineLog,
  ScriptRefineResult,
  DictionaryDetailResponse,
  DictionaryItem,

  PreviewCompiledPromptRequest,
  PreviewCompiledPromptResponse,
  PromptDetailResponse,
  PromptTestRunRequest,
  PromptTestRunResponse,
  PromptsListResponse,
  StyleDetailResponse,
  StyleRegistryResponse,
  StyleTestRunRequest,
  StyleTestRunResponse,
  UpdateSegmentCardRequest,
} from '@/types'
import type {
  ProjectFormatResponse,
} from './streaming'
import type { FetchOptions } from 'openapi-fetch'
import type { paths } from './schema'
import type { ScriptSourceMap } from '@/lib/scriptSourceMap'
import type {
  AssetExtractHandlers,
  AssetExtractManyResult,
  AssetExtractResult,
  ExternalAssetExport,
  ExternalImportResult,
  ExternalPlanExport,
  ExternalScriptExport,
  ExternalStoryboardExport,
  H3SegmentPayload,
  H3SegmentsResponse,
  LLMRequestOptions,
  PromptsPreflightResponse,
  PromptsStatusResponse,
  StoryboardView,
  StudioGenerationResponse,
  StudioStreamEvent,
} from './streaming'
import {
  PLAN_JOB_IDLE_TIMEOUT_MS,
  REFINE_IDLE_TIMEOUT_MS,
  connectJobSse,
  consumeSseStream,
  postStudioStream,
  streamAssetExtractFlow,
  streamAssetExtractManyFlow,
  submitAndStreamJob,
  submitJobAndStream,
} from './streaming'
import { studioApi, studioData } from './studioClient'
import { ApiError, httpRejectReason } from './http'

/* ===================== LLM 调用留痕（llm-trace，C-TRACE-API@1） ===================== */
/* 字段逐字对照后端 Pydantic 模型（T4）。schema.d.ts 重生成含 LlmTrace* 模型后
   可切换为生成物导入；接口名与字段名保持一致，切换零改动。 */

export interface DeliveryPreflightItem {
  rule_id: string
  gate: string
  level: string
  severity: string
  namespace: string
  message: string
  hint?: string
  code?: string
  fix_action?: string
  waivable?: boolean
  expired?: boolean
}

export interface DeliveryPreflightGroup {
  namespace: string
  label: string
  blocker: number
  items: DeliveryPreflightItem[]
}

export interface DeliveryPreflightResponse {
  ok: boolean
  project: string
  project_id: string
  chapter: number
  status: string
  blocking: boolean
  counts: {
    blocker: number
    advisory: number
    info: number
    waived: number
    expired: number
    unmapped: number
  }
  groups: DeliveryPreflightGroup[]
  coverage: Record<string, string>
  generated_at: string
  report_id?: string
}

/** 门禁结果：null 表示该调用没有关联门禁 */
export interface LlmTraceGate {
  name: string
  ok: boolean
  errors: string[]
}

export interface LlmTraceSummary {
  trace_id: string
  stage: string
  model: string
  status: string
  duration_ms: number
  started_at: number
  completed_at: number
  /** 三态：true=通过 / false=未通过 / null=无关联门禁 */
  gate_ok: boolean | null
  error: string
  raw_chars: number
  has_messages: boolean
  prompt_tokens?: number
  completion_tokens?: number
  total_tokens?: number
}

export interface LlmTraceDetail {
  trace_id: string
  job_id: string
  run_id: string
  stage: string
  model: string
  base_url: string
  temperature: unknown
  schema_name: string
  /** [{role, content}] 数组或后端原样 Any；消费侧自行守卫解析 */
  messages: unknown
  raw_output: string
  status: string
  error: string
  finish_reason: string
  cache_hit: boolean
  attempts: number
  duration_ms: number
  started_at: number
  completed_at: number
  /** null 或 {name, ok, errors} */
  gate: LlmTraceGate | null
  prompt_tokens?: number
  completion_tokens?: number
  total_tokens?: number
}

export interface LlmTraceListResponse {
  ok: boolean
  job_id: string
  total: number
  items: LlmTraceSummary[]
}

export interface LlmTraceDetailResponse {
  ok: boolean
  trace: LlmTraceDetail
}

/* ===================== 剧本保存顺路批（动作拍重复判据，C-BIBLE-INJECT@1） ===================== */

/**
 * 动作拍判据报告：action_repeat 的四键产物，字段由后端冻结。
 * 保存剧本后非阻断提示条消费 window_repeats（近 3 拍重复）与 flat_runs（单一语料连段）。
 */
export interface ScriptRepeatReport {
  window_repeats: Array<{ scene: number; index: number; verb: string; text: string }>
  verb_share: Record<string, number>
  flat_runs: Array<{ scene: number; dimension: string; start: number; length: number }>
  budget: { action_beats: number; estimated_seconds: number }
}

/** 形状防御：报告缺键 / 形状不对时按空值兜底，绝不把坏形状灌进组件状态 */
export function normalizeRepeatReport(value: unknown): ScriptRepeatReport | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null
  const record = value as Record<string, unknown>
  const rowOf = (item: unknown) =>
    typeof item === 'object' && item !== null && !Array.isArray(item)
      ? (item as Record<string, unknown>)
      : {}
  const numOf = (row: Record<string, unknown>, key: string) => {
    const num = Number(row[key])
    return Number.isFinite(num) ? num : 0
  }
  const textOf = (row: Record<string, unknown>, key: string) =>
    typeof row[key] === 'string' ? (row[key] as string) : ''
  const budget = rowOf(record.budget)
  return {
    window_repeats: (Array.isArray(record.window_repeats) ? record.window_repeats : []).map((item) => {
      const row = rowOf(item)
      return {
        scene: numOf(row, 'scene'),
        index: numOf(row, 'index'),
        verb: textOf(row, 'verb'),
        text: textOf(row, 'text'),
      }
    }),
    verb_share: rowOf(record.verb_share) as Record<string, number>,
    flat_runs: (Array.isArray(record.flat_runs) ? record.flat_runs : []).map((item) => {
      const row = rowOf(item)
      return {
        scene: numOf(row, 'scene'),
        dimension: textOf(row, 'dimension'),
        start: numOf(row, 'start'),
        length: numOf(row, 'length'),
      }
    }),
    budget: {
      action_beats: numOf(budget, 'action_beats'),
      estimated_seconds: numOf(budget, 'estimated_seconds'),
    },
  }
}

/* ===================== 资产媒体（C-MEDIA-FRONTEND@1 / C-MEDIA-API@1） ===================== */

export type MediaRole = AssetMediaItemResponse['role']

/** `asset_media` / `asset_ops` 的 JSON 体检结果（check / gc / repair ...），字段由后端冻结 */
export interface AssetMediaReport {
  ok?: boolean
  findings?: Array<Record<string, unknown>>
  [key: string]: unknown
}

export interface AssetImageGenerateInput {
  project?: string
  drama?: string
  /** legacy 显示兼容：只作为请求体透传，前端新入口必须用 lookUid */
  code?: string
  view?: string
  lookUid?: string
  /** legacy 调用点使用 snake_case 造型字段；新代码用 lookUid */
  look_uid?: string
  role?: MediaRole | null
  prompt?: string
  promptSha?: string
  model?: string
  attempt?: number
  providerPolicy?: string
  confirmToken?: string
  /** legacy 调用点使用 snake_case 令牌字段；新代码用 confirmToken */
  confirm_token?: string
  clientRequestId?: string
  /** legacy 调用点使用 snake_case 幂等字段；新代码用 clientRequestId */
  client_request_id?: string
}

export interface AssetImageJobEnqueueResult {
  ok: boolean
  job: Record<string, unknown>
  [key: string]: unknown
}

/**
 * 内容寻址媒体 URL：`assets/objects/<sha256>.<ext>` → `/assets/objects/<basename>`。
 * 其它相对路径原样挂到站点根；空串返回空串，绝不合成 legacy ref 路径。
 * 传 `project` 时为 objects 路径追加 `?project=` 多项目作用域查询参数（C-MEDIA-OBJECT-URL@1）。
 */
export function mediaObjectUrl(file: string, project?: string): string {
  const rel = (file || '').replace(/^\/+/, '')
  if (!rel) return ''
  const prefix = 'assets/objects/'
  const base = rel.startsWith(prefix) ? `/assets/objects/${rel.slice(prefix.length)}` : `/${rel}`
  if (!project || !base.startsWith('/assets/objects/')) return base
  return `${base}?project=${encodeURIComponent(project)}`
}

const ASSET_KIND_PURPOSE: Record<string, string> = {
  character: '角色',
  group: '群像',
  scene: '场景',
  prop: '道具',
}

type AssetListItemKind = AssetListItem['kind']

function pickMediaEntry(
  mediaIndex: AssetListV2Response['media_index'],
  lookUid: string | undefined,
  role: string,
) {
  if (!lookUid) return undefined
  const roles = mediaIndex[lookUid]
  if (!roles) return undefined
  const entries = roles[role] ?? []
  const pool = entries.length ? entries : Object.values(roles).flat()
  return (
    pool.find((e) => e.status === 'approved' && e.integrity === 'ok') ??
    pool.find((e) => e.status !== 'rejected' && e.integrity !== 'missing')
  )
}

function plainPromptText(value: unknown): string {
  return String(value ?? '')
    .replace(/\r\n?/g, '\n')
    .replace(/^\s*```[^\n]*\n?/gm, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

function assetHeroRole(kind: AssetListItem['kind']): MediaRole {
  if (kind === 'scene') return 'location'
  if (kind === 'prop') return 'prop_form'
  if (kind === 'group') return 'crowd_uniform'
  return 'appearance'
}

function cleanViewPrompts(
  value: unknown,
  heroPrompt: string,
  masterSheetPrompt: string,
  heroRole: MediaRole,
): Record<string, string> {
  const source = value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
  const prompts: Record<string, string> = {}
  for (const [role, prompt] of Object.entries(source)) {
    const clean = plainPromptText(prompt)
    if (clean) prompts[role] = clean
  }
  if (!prompts[heroRole] && heroPrompt) prompts[heroRole] = heroPrompt
  if (!prompts.master_sheet && masterSheetPrompt) prompts.master_sheet = masterSheetPrompt
  return prompts
}

function latestIso(...values: Array<string | null | undefined>): string {
  let latest = ''
  let latestTime = Number.NEGATIVE_INFINITY
  for (const value of values) {
    if (!value) continue
    const parsed = Date.parse(value)
    if (!Number.isFinite(parsed)) continue
    if (parsed > latestTime) {
      latest = value
      latestTime = parsed
    }
  }
  return latest
}

/**
 * `/api/assets/list` 只返回 registry/media 真源。旧图库组件仍按 `AssetListItem`
 * 渲染，这里从 identities/looks/media_index 确定性派生兼容视图；
 * 媒体 URL 一律走 `mediaObjectUrl`，不拼 `/assets/ref/`。
 */
export function deriveAssetItems(resp: AssetListV2Response, project?: string): AssetListItem[] {
  const identities = resp.identities ?? []
  const looks = resp.looks ?? []
  const mediaIndex = resp.media_index ?? {}
  const requestChapter = Number((resp.diagnostics as Record<string, unknown> | undefined)?.chapter ?? 1) || 1
  const items: AssetListItem[] = []

  const stateOf = (hasImage: boolean, firstChapter: number): AssetListItem['state'] => {
    if (!hasImage) return 'pending'
    return requestChapter > firstChapter ? 'inherited' : 'ready'
  }

  for (const ident of identities) {
    if (ident.status === 'retired' || ident.merged_into || ident.kind === 'voice') continue
    const entLooks = looks
      .filter((lk) => lk.entity_id === ident.entity_id && lk.status !== 'retired')
      .sort(
        (a, b) =>
          (a.variant_type === 'base' ? 0 : 1) - (b.variant_type === 'base' ? 0 : 1) ||
          (a.from?.chapter ?? 1) - (b.from?.chapter ?? 1),
      )
    const base = entLooks.find((lk) => lk.variant_type === 'base')
    const chapters = Array.from(
      new Set([
        ...entLooks.map((lk) => Number(lk.from?.chapter ?? 1)).filter((c) => c >= 1),
        ...(ident.names ?? []).map((n) => Number(n.chapter ?? 1)).filter((c) => c >= 1),
      ]),
    ).sort((a, b) => a - b)
    const chapterList = chapters.length ? chapters : [1]
    const aliases = (ident.names ?? [])
      .filter((n) => n.kind !== 'canonical' && n.text && n.text !== ident.canonical_name)
      .map((n) => n.text)
    const kind = ident.kind as AssetListItemKind
    const affiliation = ident.affiliation ?? null
    const organization = affiliation
      ? resp.organizations?.[affiliation.org_id ?? '']
        ?? Object.values(resp.organizations ?? {}).find((item) => item.name === affiliation.org_name)
      : undefined
    const heroRole = assetHeroRole(kind)
    const baseEntry = pickMediaEntry(mediaIndex, base?.uid, heroRole)
    const desc = (base?.design_text || '') || (ident.prompt_locks?.silhouette ?? '')
    const hasImage = Boolean(baseEntry)
    const firstChapter = chapterList[0]
    // registry 的 prompt_locks 才是母图提示词真源；旧投影只带 description，
    // 会让「档案」永远显示“未生成独立母图提示词”。
    const rawMasterPrompt = plainPromptText(ident.prompt_locks?.master_prompt ?? '')
    const fallbackForm = plainPromptText(ident.prompt_locks?.outfit_form ?? '')
    const storedViewPrompts = cleanViewPrompts(
      ident.prompt_locks?.view_prompts,
      rawMasterPrompt || fallbackForm,
      plainPromptText(ident.prompt_locks?.four_panel_prompt),
      heroRole,
    )
    const masterPrompt = rawMasterPrompt || storedViewPrompts[heroRole] || fallbackForm
    const fourPanelPrompt = plainPromptText(ident.prompt_locks?.four_panel_prompt ?? '') || storedViewPrompts.master_sheet || ''
    const viewPrompts = cleanViewPrompts(storedViewPrompts, masterPrompt, fourPanelPrompt, heroRole)
    const costumeText = ident.kind === 'character' ? plainPromptText(ident.prompt_locks?.outfit_form ?? '') : ''
    const appearanceText = String(ident.prompt_locks?.face ?? '').trim()
    const appearanceLock = String(ident.prompt_locks?.outfit_detail ?? '').trim()
    const shortLock = String(ident.prompt_locks?.silhouette ?? '').trim()
    const voice = String(ident.prompt_locks?.voice ?? '').trim()
    const behaviorCn = String(ident.prompt_locks?.behavior_cn ?? '').trim()
    const behaviorEn = String(ident.prompt_locks?.behavior_en ?? '').trim()
    const promptUpdatedAt = String(ident.prompt_locks?.updated_at ?? '').trim()
    const validMediaTimes = entLooks.flatMap((look) =>
      Object.values(mediaIndex[look.uid] ?? {}).flat()
        .filter((entry) => entry.status !== 'rejected' && entry.integrity !== 'missing')
        .map((entry) => entry.created_at),
    )
    const mediaUpdatedAt = latestIso(baseEntry?.created_at, ...validMediaTimes)
    const updatedAt = latestIso(mediaUpdatedAt, promptUpdatedAt, base?.updated_at, ident.updated_at)
    const hasPrompt = Boolean(masterPrompt)
    items.push({
      code: ident.base_code,
      kind,
      name: ident.canonical_name,
      aliases,
      purpose: ASSET_KIND_PURPOSE[kind] ?? '',
      description: desc,
      first_chapter: firstChapter,
      chapters: chapterList,
      source: 'rule',
      state: stateOf(hasImage, firstChapter),
      inherit_from_chapter: hasImage && requestChapter > firstChapter ? firstChapter : null,
      has_image: hasImage,
      image_url: baseEntry ? mediaObjectUrl(baseEntry.file, project) : '',
      video_ready: Boolean(baseEntry?.video_ready),
      has_video_ready: Boolean(baseEntry?.video_ready),
      master_prompt: masterPrompt,
      four_panel_prompt: fourPanelPrompt,
      view_prompts: viewPrompts,
      affiliation,
      organization,
      costume_text: costumeText,
      appearance_text: appearanceText,
      appearance_lock: appearanceLock,
      short_lock: shortLock,
      voice,
      behavior_cn: behaviorCn,
      behavior_en: behaviorEn,
      traits: ident.traits ?? [],
      marks: ident.marks ?? [],
      prompt_updated_at: promptUpdatedAt,
      media_updated_at: mediaUpdatedAt,
      updated_at: updatedAt,
      has_prompt: hasPrompt,
      prompt_status: hasPrompt ? 'ready' : 'pending',
      prompt_baseline: false,
    })

    for (const lk of entLooks) {
      if (lk.variant_type === 'base') continue
      const lookChapter = Math.max(1, Number(lk.from?.chapter ?? 1))
      const lookKind = ident.kind as AssetListItemKind
      const lookEntry = pickMediaEntry(mediaIndex, lk.uid, assetHeroRole(lookKind))
      const ownViewPrompts = cleanViewPrompts(lk.view_prompts, '', '', assetHeroRole(lookKind))
      const parentLook = lk.parent_uid ? entLooks.find((candidate) => candidate.uid === lk.parent_uid) : base
      const inheritedViewPrompts = cleanViewPrompts(
        { ...viewPrompts, ...(parentLook?.view_prompts ?? {}) },
        parentLook?.master_prompt || base?.master_prompt || masterPrompt,
        fourPanelPrompt,
        assetHeroRole(lookKind),
      )
      const explicitLookPrompt = plainPromptText(lk.master_prompt ?? '') || ownViewPrompts[assetHeroRole(lookKind)] || ''
      const lookDetail = (lk.variation_text || lk.design_text || '').trim()
      const lookLabel = (lk.label || lk.look_id || '').trim()
      const lookClause =
        lookLabel || lookDetail
          ? lookDetail && lookLabel && lookDetail !== lookLabel
            ? `子造型/子空间限定：${lookLabel}，${lookDetail}`
            : `子造型/子空间限定：${lookLabel || lookDetail}`
          : ''
      const derivedLookPrompt =
        explicitLookPrompt ||
        (masterPrompt
          ? lookClause
            ? `${masterPrompt.replace(/[；;。.]+$/, '')}；${lookClause}。`
            : masterPrompt
          : '')
      const lookViewPrompts = cleanViewPrompts(
        { ...inheritedViewPrompts, ...ownViewPrompts },
        derivedLookPrompt,
        ownViewPrompts.master_sheet || inheritedViewPrompts.master_sheet || fourPanelPrompt,
        assetHeroRole(lookKind),
      )
      if (derivedLookPrompt) lookViewPrompts[assetHeroRole(lookKind)] = derivedLookPrompt
      const lookHasPrompt = Boolean(derivedLookPrompt)
      const lookPromptUpdatedAt = lk.master_prompt ? String(lk.updated_at ?? '').trim() : promptUpdatedAt
      items.push({
        code: lk.look_id,
        kind: lookKind,
        name: lk.label ? `${ident.canonical_name}·${lk.label}` : lk.look_id,
        aliases,
        purpose: ASSET_KIND_PURPOSE[lookKind] ?? '',
        description: lk.variation_text || lk.design_text || desc,
        first_chapter: lookChapter,
        chapters: [lookChapter],
        source: 'rule',
        state: stateOf(Boolean(lookEntry), lookChapter),
        inherit_from_chapter: lookEntry && requestChapter > lookChapter ? lookChapter : null,
        has_image: Boolean(lookEntry),
        image_url: lookEntry ? mediaObjectUrl(lookEntry.file, project) : '',
        video_ready: Boolean(lookEntry?.video_ready),
        has_video_ready: Boolean(lookEntry?.video_ready),
        master_prompt: derivedLookPrompt,
        four_panel_prompt: fourPanelPrompt,
        view_prompts: lookViewPrompts,
        affiliation,
        organization,
        costume_text: costumeText,
        appearance_text: appearanceText,
        appearance_lock: appearanceLock,
        short_lock: shortLock,
        voice,
        behavior_cn: behaviorCn,
        behavior_en: behaviorEn,
        traits: ident.traits ?? [],
        marks: ident.marks ?? [],
        prompt_updated_at: lookPromptUpdatedAt,
        media_updated_at: latestIso(lookEntry?.created_at),
        updated_at: latestIso(lookEntry?.created_at, lk.updated_at, ident.updated_at, lookPromptUpdatedAt),
        has_prompt: lookHasPrompt,
        prompt_status: lookHasPrompt ? 'ready' : 'pending',
        prompt_baseline: false,
      })
    }
  }
  return items
}

/**
 * 响应体按字面端点从 `schema.d.ts` 的 `paths` 派生 200 JSON 体。
 * 生成类型不接受泛型路径/方法键索引，因此这里逐端点写死字面路径；
 * 契约源头在 Python，本文件不手工镜像响应形状。
 */
type DramaCreateResult = NonNullable<paths['/api/dramas/create']['post']['responses']['200']['content']['application/json']>
type NovelSourceResult = NonNullable<paths['/api/novel/source']['get']['responses']['200']['content']['application/json']>
type ChapterSourceResult = NonNullable<paths['/api/chapter-plan/source']['get']['responses']['200']['content']['application/json']>
type CancelPlanJobResult = NonNullable<paths['/api/chapter-plan/jobs/{job_id}/cancel']['post']['responses']['200']['content']['application/json']>
type SegmentAssetsResult = NonNullable<paths['/api/storyboard/segment-assets']['get']['responses']['200']['content']['application/json']>
type UpdateSegmentPromptResult = NonNullable<paths['/api/storyboard/update-segment-prompt']['post']['responses']['200']['content']['application/json']>
type RegenerateSegmentResult = NonNullable<paths['/api/storyboard/regenerate-segment']['post']['responses']['200']['content']['application/json']>
type EnsurePromptsResult = NonNullable<paths['/api/storyboard/ensure-prompts']['post']['responses']['200']['content']['application/json']>
type RecompilePromptsResult = NonNullable<paths['/api/storyboard/recompile-prompts']['post']['responses']['200']['content']['application/json']>
type EpisodeScriptResult = NonNullable<paths['/api/script/get']['get']['responses']['200']['content']['application/json']>
type VideoModelGetResult = NonNullable<paths['/api/project/video-model']['get']['responses']['200']['content']['application/json']>
type VideoModelSetResult = NonNullable<paths['/api/project/video-model']['post']['responses']['200']['content']['application/json']>
type StyleSetResult = NonNullable<paths['/api/style/set']['post']['responses']['200']['content']['application/json']>
type SettingsGetResult = NonNullable<paths['/api/config/get-settings']['get']['responses']['200']['content']['application/json']>
type SettingsSaveResult = NonNullable<paths['/api/config/save-settings']['post']['responses']['200']['content']['application/json']>
type TestLlmResult = NonNullable<paths['/api/config/test-llm']['post']['responses']['200']['content']['application/json']>
type ComfyTestResult = NonNullable<paths['/api/comfy/test']['post']['responses']['200']['content']['application/json']>
type ComfyStatusResult = NonNullable<paths['/api/comfy/status']['get']['responses']['200']['content']['application/json']>

/**
 * openapi-fetch 专有请求选项（`params.query/path`、`bodySerializer` 等）。
 * 不能写成 DOM `RequestInit`：那些专有字段不在 DOM 类型里。
 */
type StudioFetchInit = {
  signal?: AbortSignal
  headers?: FetchOptions<unknown>['headers']
  params?: {
    query?: Record<string, unknown>
    path?: Record<string, unknown>
  }
  body?: unknown
  bodySerializer?: (body: unknown) => unknown
  parseAs?: FetchOptions<unknown>['parseAs']
  middleware?: FetchOptions<unknown>['middleware']
  [key: string]: unknown
}

/** openapi-fetch 方法在擦除单路径重载后的宽松边界（仅此处做一次方法引用断言）。 */
type LooseApiMethod = (
  path: string,
  init?: StudioFetchInit,
) => Promise<{ data?: unknown; error?: unknown; response: Response }>

const looseGet = studioApi.GET as unknown as LooseApiMethod
const loosePost = studioApi.POST as unknown as LooseApiMethod
const loosePut = studioApi.PUT as unknown as LooseApiMethod

// 助手按调用方显式给出的响应泛型 T 回传数据；单路径重载在上面的宽松边界一次性擦除。
const get = <T>(path: string, init?: StudioFetchInit, label = '请求失败') =>
  studioData<T>(looseGet(path, init), label)
const post = <T>(path: string, body?: unknown, init?: StudioFetchInit, label = '请求失败') =>
  studioData<T>(loosePost(path, { ...(init ?? {}), body }), label)
const put = <T>(path: string, body?: unknown, init?: StudioFetchInit, label = '请求失败') =>
  studioData<T>(loosePut(path, { ...(init ?? {}), body }), label)

const projectQuery = (project?: string) => (project ? { project } : undefined)

export const api = {
  // 剧目
  getDramas(signal?: AbortSignal) {
    return get<{ ok: boolean; dramas: DramaInfo[]; active: DramaInfo }>(
      '/api/dramas/list',
      { signal },
    )
  },
  switchDrama(path: string) {
    return post<{ ok: boolean; active_path: string; message?: string; error?: string }>(
      '/api/dramas/switch',
      { path, project: path },
    )
  },
  createDrama(data: { name: string; novel_text: string }) {
    return post<DramaCreateResult>('/api/dramas/create', data)
  },
  deleteDramas(paths: string[], confirmCount: number) {
    return post<DramaDeleteResult>('/api/dramas/delete', {
      paths,
      confirm_count: confirmCount,
    })
  },
  restoreDrama(trashId: string) {
    return post<{ ok: boolean; path?: string; message?: string; error?: string }>(
      '/api/dramas/restore',
      { trash_id: trashId },
    )
  },

  // 原著 / 章节规划
  async uploadNovel(file: File, project: string, mode: 'replace' | 'append') {
    const body = new FormData()
    body.append('file', file)
    body.append('project', project)
    body.append('mode', mode)
    const { data, error, response } = await loosePost('/api/novel/upload', {
      body,
      bodySerializer: (value: unknown) => value,
    })
    if (error !== undefined || !response.ok) {
      // 结构化 detail（对象形态）解包出 message，不把对象拼成 "[object Object]"
      const detail = httpRejectReason(error, response.status)
      throw new Error(`上传原著失败：${detail}`)
    }
    return data as unknown as NovelUploadResponse
  },
  parseChapters(novelText: string, dramaPath?: string) {
    return post<ChapterParseResponse>('/api/novel/parse-chapters', {
      text: novelText,
      project: dramaPath,
    })
  },
  /** 章节列表读路径：服务端物化目录（带状态），支持 ETag/304 */
  getChapterIndex(dramaPath?: string) {
    return get<ChapterIndexResponse>('/api/novel/chapters', {
      params: { query: projectQuery(dramaPath) },
    })
  },
  getNovelSource(dramaPath?: string, chapter?: number) {
    return get<NovelSourceResult>('/api/novel/source', {
      params: { query: { project: dramaPath, chapter } },
    })
  },
  /** summary=1：只取流程需要的计划元数据，不传逐章 beats / evidence 大文本 */
  getChapterPlan(dramaPath?: string, options?: { summary?: boolean }) {
    return get<ChapterPlanResponse>('/api/chapter-plan', {
      params: {
        query: {
          ...(projectQuery(dramaPath) ?? {}),
          ...(options?.summary ? { summary: 1 } : {}),
        },
      },
    })
  },
  getChapterSource(dramaPath: string | undefined, chapter: number) {
    return get<ChapterSourceResult>('/api/chapter-plan/source', {
      params: { query: { project: dramaPath, chapter } },
    })
  },
  exportChapterPlanMessages(payload: { dramaPath: string }) {
    return get<ExternalPlanExport>('/api/chapter-plan/export-messages', {
      params: { query: { project: payload.dramaPath } },
    })
  },
  importChapterPlan(dramaPath: string, raw: string) {
    return post<ExternalImportResult>('/api/chapter-plan/save', {
      project: dramaPath,
      raw,
    })
  },
  createChapterPlanJob(payload: {
    text?: string
    scope?: 'all' | 'unplanned'
    model?: string
    reasoning_profile?: 'deep' | 'standard' | 'auto'
    /** 本次提交的幂等 id：服务端据此去重，取消也按它反查到真实 job */
    client_request_id?: string

    dramaPath?: string
  }) {
    return post<{ ok: boolean; job?: ChapterPlanJob; error?: string }>(
      '/api/chapter-plan/jobs',
      { ...payload, project: payload.dramaPath },
    )
  },
  cancelChapterPlanJob(jobId: string, dramaPath: string) {
    return post<CancelPlanJobResult>(
      '/api/chapter-plan/jobs/{job_id}/cancel',
      { project: dramaPath },
      { params: { path: { job_id: jobId } } },
    )
  },
  streamChapterPlanJob(
    jobId: string,
    dramaPath: string,
    after: number,
    onEvent: (event: string, data: Record<string, unknown>) => void,
    signal?: AbortSignal,
  ) {
    return apiStreamChapterPlanJob(jobId, dramaPath, after, onEvent, signal)
  },

  // 流水线
  getManifest(project?: string, ep?: number, chapter?: number) {
    return get<PipelineManifest>('/api/pipeline/manifest', {
      params: { query: { project, ep, chapter } },
    })
  },
  initDramaPipelineStream(
    payload: unknown,
    onEvent: (event: string, data: StudioStreamEvent & Record<string, unknown>) => void,
    request?: LLMRequestOptions,
  ) {
    return initDramaPipelineStream(payload, onEvent, request)
  },
  generateStoryboardStream(
    chapter: number,
    scriptContent: string,
    dramaPath: string | undefined,
    onEvent: (event: string, data: StudioStreamEvent & Record<string, unknown>) => void,
    request?: LLMRequestOptions,
  ) {
    return generateStoryboardStream(chapter, scriptContent, dramaPath, onEvent, request)
  },

  // 资产
  async getAssetList(dramaPath: string | undefined, ep: number) {
    const resp = await studioData<AssetListV2Response>(
      studioApi.GET('/api/assets/list', {
        params: { query: { project: dramaPath, ep } },
      }),
      '获取资产清单失败',
    )
    return { ...resp, items: deriveAssetItems(resp, dramaPath) } as AssetListV2Response & {
      items: AssetListItem[]
    }
  },
  mutateAssets(dramaPath: string | undefined, body: AssetBatchMutationRequest) {
    return post<AssetBatchMutationResponse>(
      '/api/assets/mutate',
      body,
      { params: { query: projectQuery(dramaPath) } },
      '保存资产变更失败',
    )
  },
  resolveAssetProposals(dramaPath: string | undefined, body: ResolveProposalsRequest) {
    return studioData<AssetBatchMutationResponse>(
      studioApi.POST('/api/assets/proposals/resolve', {
        params: { query: { project: dramaPath } },
        body: { ...body, project: dramaPath ?? body.project ?? null },
      }),
      '处理提取提案失败',
    )
  },

  streamAssetExtract(
    dramaPath: string | undefined,
    ep: number,
    handlers: AssetExtractHandlers = {},
    request?: LLMRequestOptions,
    force = false,
  ) {
    return streamAssetExtractFlow(dramaPath, ep, handlers, request, force)
  },
  streamAssetExtractMany(
    dramaPath: string | undefined,
    eps: number[],
    handlers: AssetExtractHandlers = {},
    request?: LLMRequestOptions,
    force = false,
  ) {
    return streamAssetExtractManyFlow(dramaPath, eps, handlers, request, force)
  },
  generateAssetImage(input: AssetImageGenerateInput) {
    return post<AssetImageJobEnqueueResult>('/api/assets/generate-image', {
      project: input.project,
      drama: input.drama ?? input.project,
      code: input.code ?? null,
      view: input.view,
      look_uid: input.lookUid ?? input.look_uid ?? null,
      role: input.role ?? null,
      prompt: input.prompt ?? '',
      prompt_sha: input.promptSha ?? '',
      model: input.model ?? '',
      attempt: input.attempt ?? 1,
      provider_policy: input.providerPolicy ?? 'trusted_model_output',
      confirm_token: input.confirmToken ?? input.confirm_token ?? null,
      client_request_id: input.clientRequestId ?? input.client_request_id ?? null,
    })
  },
  async uploadAssetMedia(
    project: string,
    input: {
      file: File
      lookUid: string
      role: MediaRole
      providerPolicy?: string
      /** 分镜段首/尾帧绑定键：有值时随上传表单透传给后端 frame_key */
      frameKey?: { chapter: number; segment: number; kind: "first_frame" | "last_frame" }
    },
  ) {
    const body = new FormData()
    body.append('file', input.file)
    body.append('look_uid', input.lookUid)
    body.append('role', input.role)
    body.append('provider_policy', input.providerPolicy || 'unknown')
    if (input.frameKey) {
      body.append('frame_key', JSON.stringify(input.frameKey))
    }
    if (project) {
      body.append('project', project)
      body.append('drama', project)
    }
    const { data, error, response } = await loosePost('/api/assets/upload-replace', {
      body,
      bodySerializer: (value: unknown) => value,
    })
    if (error !== undefined || !response.ok) {
      const detail = httpRejectReason(error, response.status)
      throw new ApiError(`上传资产媒体失败：${detail}`, response.status, error)
    }
    return data as unknown as AssetMediaItemResponse
  },

  setAssetHero(
    project: string,
    input: { lookUid: string; mediaId: string; expectedMediaRevision?: number },
  ) {
    return post<AssetMediaItemResponse>('/api/assets/set-hero', {
      project,
      drama: project,
      look_uid: input.lookUid,
      media_id: input.mediaId,
      expected_media_revision: input.expectedMediaRevision ?? null,
    })
  },
  checkAssetMedia(project?: string) {
    return get<AssetMediaReport>('/api/assets/check', {
      params: { query: { project, drama: project } },
    })
  },
  assetGcReport(project?: string) {
    return get<AssetMediaReport>('/api/assets/gc-report', {
      params: { query: { project, drama: project } },
    })
  },
  assetGc(project: string, input: { confirm: boolean; includeOrphans?: boolean }) {
    return post<AssetMediaReport>('/api/assets/gc', {
      project,
      drama: project,
      confirm: input.confirm,
      include_orphans: Boolean(input.includeOrphans),
    })
  },
  repairAssetMedia(project: string, input: { dryRun: boolean }) {
    return post<AssetMediaReport>('/api/assets/repair', {
      project,
      drama: project,
      dry_run: input.dryRun,
    })
  },
  mediaObjectUrl,
  updateAssetPrompt(body: {
    project?: string
    drama?: string
    code: string
    name?: string
    master_prompt?: string
    four_panel_prompt?: string
    character_spec_prompt?: string
    prompt?: string
    role?: MediaRole
    look_uid?: string
  }) {
    return post<AssetPromptUpdateResponse>('/api/assets/update_prompt', {
      ...body,
      project: body.project || body.drama,
    })
  },
  generateAssetPrompt(body: {
    project?: string
    drama?: string
    code?: string
    name?: string
    kind?: string
    target_field?: string
    instruction?: string
    batch?: boolean
  }) {
    return post<AssetPromptGenerateResponse>('/api/assets/generate-prompt', {
      ...body,
      project: body.project || body.drama,
    })
  },

  exportAssetPrompt(dramaPath: string, chapter: number, stage: 'list' | 'prompt') {
    return get<ExternalAssetExport>('/api/assets/prompts/export', {
      params: {
        query: {
          project: dramaPath,
          chapter,
          stage: stage === 'list' ? 'extract' : 'prompt',
        },
      },
    })
  },
  importAssetResult(payload: {
    project: string
    chapter: number
    stage: 'list' | 'prompt'
    raw: string
  }) {
    return post<ExternalImportResult>('/api/assets/prompts/import', {
      ...payload,
      stage: payload.stage === 'list' ? 'extract' : 'prompt',
    })
  },

  // 分镜 / 提示词
  getPromptsStatus(chapter?: number, dramaPath?: string) {
    return get<PromptsStatusResponse>('/api/storyboard/prompts-status', {
      params: { query: { chapter, drama: dramaPath } },
    })
  },
  preflightPrompts(chapter: number, dramaPath?: string) {
    return post<PromptsPreflightResponse>('/api/storyboard/preflight-prompts', {
      chapter,
      drama: dramaPath,
    })
  },
  getStoryboardView(chapter: number, dramaPath?: string) {
    return get<StoryboardView>('/api/storyboard/view', {
      params: { query: { project: dramaPath, chapter } },
    })
  },
  h3Segments(chapter: number, dramaPath?: string) {
    return get<H3SegmentsResponse>('/api/storyboard/h3-segments', {
      params: { query: { drama: dramaPath, chapter } },
    })
  },
  exportSegmentAssetsUrl(chapter: number, segmentId: number, project?: string) {
    const params = new URLSearchParams({ chapter: String(chapter), segment_id: String(segmentId) })
    if (project) params.set('project', project)
    return `/api/storyboard/export-segment-assets?${params.toString()}`
  },
  getSegmentAssets(chapter: number, segmentId: number, project?: string) {
    return get<SegmentAssetsResult>('/api/storyboard/segment-assets', {
      params: { query: { project, chapter, segment_id: segmentId } },
    })
  },
  async importSegmentVideo(project: string, ep: number, segmentId: number, file: File) {
    const body = new FormData()
    body.append('file', file)
    body.append('project', project)
    body.append('ep', String(ep))
    body.append('segment_id', String(segmentId))
    const { data, error, response } = await loosePost('/api/video/import-segment', {
      body,
      bodySerializer: (value: unknown) => value,
    })
    if (error !== undefined || !response.ok) {
      throw new Error(httpRejectReason(error, response.status))
    }
    return data
  },
  updateSegmentPrompt(body: {
    chapter: number
    segment_id: number
    prompt: string
    track?: 'h3' | 'seedance'
    project?: string
  }) {
    return post<UpdateSegmentPromptResult>('/api/storyboard/update-segment-prompt', body)
  },
  updateSegmentCard(
    body: UpdateSegmentCardRequest & { ep?: number },
  ) {
    return post<
      H3SegmentsResponse & {
        needs_override_clear?: boolean
        recompiled?: boolean
        message?: string
        issues?: string[]
        error?: string
      }
    >('/api/storyboard/update-segment-card', body)
  },
  regenerateSegment(body: { chapter: number; segment_id: number; project?: string }) {
    return post<RegenerateSegmentResult>('/api/storyboard/regenerate-segment', body)
  },
  streamRegenerateSegment(
    body: { chapter: number; segment_id: number; project?: string },
    onEvent: (event: string, data: Record<string, unknown>) => void,
    signal?: AbortSignal,
    onJobId?: (jobId: string) => void,
  ) {
    return streamRegenerateSegment(body, onEvent, signal, onJobId)
  },
  ensurePrompts(chapter: number, dramaPath?: string, force = false) {
    return post<EnsurePromptsResult>('/api/storyboard/ensure-prompts', { chapter, project: dramaPath, force })
  },
  recompilePrompts(chapter: number, dramaPath?: string) {
    return post<RecompilePromptsResult>('/api/storyboard/recompile-prompts', { chapter, project: dramaPath })
  },
  exportStoryboardMessages(payload: { dramaPath: string; chapter: number }) {
    return get<ExternalStoryboardExport>('/api/storyboard/export-messages', {
      params: { query: { project: payload.dramaPath, chapter: payload.chapter } },
    })
  },
  importStoryboardResult(payload: { project: string; chapter: number; raw: string }) {
    return post<ExternalImportResult>('/api/storyboard/import', payload)
  },
  exportScriptDraftMessages(payload: { dramaPath: string; chapter: number }) {
    return get<ExternalScriptExport>('/api/script/draft/export-messages', {
      params: {
        query: {
          project: payload.dramaPath,
          chapter: payload.chapter,
          ep: payload.chapter,
        },
      },
    })
  },
  importScriptDraft(payload: { project: string; chapter: number; raw: string }) {
    return post<ExternalImportResult>('/api/script/draft/import', {
      project: payload.project,
      chapter: payload.chapter,
      ep: payload.chapter,
      raw: payload.raw,
    })
  },

  // 剧本
  /** 保存剧本后的顺路批检查：analysis 是含 scenes 的剧本 JSON，无状态、非流式、免费 */
  checkScriptRepeat(drama: string, analysis: Record<string, unknown>) {
    return post<{ ok: boolean; report?: unknown; error?: string }>(
      '/api/script/repeat-check', { drama, analysis })
  },
  getScriptChapters(project?: string) {
    return get<{ ok: boolean; chapters: ScriptChapterView[] }>('/api/script/chapters', {
      params: { query: projectQuery(project) },
    })
  },
  getEpisodeScript(project: string | undefined, ep: number) {
    return get<EpisodeScriptResult>('/api/script/get', { params: { query: { project, ep } } })
  },
  /** 剧本场景 ↔ 原文段落映射（只读、确定性；类型契约见 lib/scriptSourceMap.ts） */
  getScriptSourceMap(project: string | undefined, ep: number) {
    return get<ScriptSourceMap>('/api/script/source-map', {
      params: { query: { project, ep } },
    })
  },
  getScriptRefineLog(project: string | undefined, ep: number) {
    return get<ScriptRefineLog>('/api/script/refine-log', {
      params: { query: { project, ep } },
    })
  },
  runScriptRefineStream(
    payload: { project?: string; ep: number; notes: string; model?: string; target_duration?: number },
    onEvent: (event: string, data: StudioStreamEvent & Record<string, unknown>) => void,
    request?: LLMRequestOptions,
  ) {
    // 新架构：先 POST /jobs 入队，再订阅 GET /api/tasks/{id}/events（断线可续传）
    return submitAndStreamJob<ScriptRefineResult>('/script/refine/jobs', payload, onEvent, request, {
      idleTimeoutMs: REFINE_IDLE_TIMEOUT_MS,
    })
  },

  // 项目
  previewPaid(body: Record<string, unknown>) {
    return post<PaidPreview>('/api/paid/preview', body)
  },
  getVideoModel(dramaPath?: string) {
    return get<VideoModelGetResult>('/api/project/video-model', {
      params: { query: projectQuery(dramaPath) },
    })
  },
  setVideoModel(videoModel: string, dramaPath?: string) {
    return post<VideoModelSetResult>('/api/project/video-model', { video_model: videoModel, project: dramaPath })
  },
  getProjectFormat(dramaPath?: string) {
    return get<ProjectFormatResponse>('/api/project/format', {
      params: { query: projectQuery(dramaPath) },
    })
  },
  setProjectFormat(ratio: string, resolution: string, dramaPath?: string) {
    return post<ProjectFormatResponse>('/api/project/format', {
      ratio,
      resolution,
      project: dramaPath,
    })
  },
  getDramaHubData(dramaPath?: string) {
    return get<HubData>('/api/project/hub-data', {
      params: { query: { drama: dramaPath } },
    })
  },
  setStyle(payload: {
    project?: string
    style_card?: string
    style_base: string
    style_group: string
  }) {
    return post<StyleSetResult>('/api/style/set', payload)
  },

  // 设置 / 任务
  getSettings(projectPath?: string) {
    return get<SettingsGetResult>('/api/config/get-settings', {
      params: { query: projectQuery(projectPath) },
    })
  },
  saveSettings(settings: Record<string, unknown>) {
    return post<SettingsSaveResult>('/api/config/save-settings', settings)
  },
  testLLM(
    provider?: string,
    apiKey?: string,
    baseUrl?: string,
    model?: string,
    request?: LLMRequestOptions,
  ) {
    return llmPost<TestLlmResult>(
      '/api/config/test-llm',
      { provider, api_key: apiKey, base_url: baseUrl, model, request_id: request?.requestId },
      request,
    )
  },
  probeComfyUI(url?: string) {
    return probeComfyUI(url)
  },

  getTasks(kind?: string, signal?: AbortSignal) {
    return get<StudioTaskListResponse>('/api/tasks/list', {
      params: { query: { kind } },
      signal,
    })
  },
  getTasksForProject(project: string, signal?: AbortSignal) {
    return get<StudioTaskListResponse>('/api/tasks/list', {
      params: { query: { project } },
      signal,
    })
  },
  /** 任务详情「模型调用」留痕列表（轻字段摘要，started_at 降序） */
  getTaskLlmTraces(jobId: string, signal?: AbortSignal) {
    return get<LlmTraceListResponse>(
      `/api/tasks/${encodeURIComponent(jobId)}/llm-traces`,
      { signal },
      '模型调用记录读取失败',
    )
  },
  /** 单条留痕全文：完整提示词 / 模型原始返回 / 门禁结果 */
  getLlmTraceDetail(traceId: string, signal?: AbortSignal) {
    return get<LlmTraceDetailResponse>(
      `/api/tasks/llm-traces/${encodeURIComponent(traceId)}`,
      { signal },
      '模型调用详情读取失败',
    )
  },

  deliveryPreflight(project: string, chapter: number, options?: { fresh?: boolean; write?: boolean }) {
    return post<DeliveryPreflightResponse>('/api/delivery/preflight', {
      project,
      chapter,
      fresh: options?.fresh ?? true,
      write: options?.write ?? false,
    })
  },
  async downloadJianyingDraft(project: string, chapter: number) {
    const response = await fetch('/api/export/jianying/download', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project, chapter }),
    })
    if (!response.ok) {
      const body: unknown = await response.json().catch(() => ({}))
      const record = body as Record<string, unknown>
      const detail = record.detail
      const detailRecord = detail as Record<string, unknown> | undefined
      const message =
        typeof detail === 'string'
          ? detail
          : (detailRecord?.message as string | undefined) ||
            (record.error as string | undefined) ||
            `导出失败（HTTP ${response.status}）`
      throw new ApiError(message, response.status, body)
    }
    const disposition = response.headers.get('content-disposition') || ''
    const name = /filename="?([^"]+)"?/.exec(disposition)?.[1] || `ch-${String(chapter).padStart(3, '0')}_jianying.zip`
    return { blob: await response.blob(), filename: name }
  },
  /** 行业标准剧本格式导出（C-BIBLE-FE@1）：纯格式转换；chapter 给定转单章、缺省导全本 */
  async exportScriptFormat(project: string, chapter?: number) {
    const response = await fetch('/api/export/script', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ drama: project, ...(chapter !== undefined ? { chapter } : {}) }),
    })
    if (!response.ok) {
      const body: unknown = await response.json().catch(() => ({}))
      const record = body as Record<string, unknown>
      const detail = record.detail as Record<string, unknown> | undefined
      const raw = detail?.message || detail || record.error
      const message =
        typeof raw === 'string' && raw ? raw : `导出失败（HTTP ${response.status}）`
      throw new ApiError(message, response.status, body)
    }
    return { text: await response.text() }
  },
  clearTasks() {
    return post<{ ok: boolean; removed?: number; message?: string }>('/api/tasks/clear')
  },
  cancelTask(jobId: string) {
    return post<{ ok: boolean; cancelled: boolean; message?: string }>(
      `/api/tasks/${encodeURIComponent(jobId)}/cancel`,
    )
  },
  getSystemHealth() {
    return get<{
      ok: boolean
      auth_enabled?: boolean
      instance_id?: string
      restarting?: boolean
      worker_online?: boolean
      worker_count?: number
      worker_ids?: string[]
      // 监督器状态机（v2）：心跳有 15s 窗口滞后，重启进度以这里为准。
      worker_state?: string
      worker_since?: number
      worker_restarts?: number
      worker_managed?: boolean
    }>(
      '/api/system/health',
    )
  },
  restartService() {
    return post<{ ok: boolean; restarting: boolean; instance_id: string; message?: string }>(
      '/api/system/restart',
    )
  },
  restartWorker() {
    return post<{
      ok: boolean
      restarting: boolean
      worker_count: number
      message?: string
      worker_state?: string
    }>(
      '/api/system/restart-worker',
    )
  },
  cancelLLMRequest(requestId: string, project: string) {
    return post<{ ok: boolean; accepted: boolean; status: string; known: boolean; message?: string }>(
      '/api/llm/cancel',
      { request_id: requestId, project, reason: '用户取消大模型请求' },
    )
  },

  // 指令 / 词典 / 画风
  getPrompts(projectDir?: string) {
    return get<PromptsListResponse>('/api/prompts', {
      params: { query: { project_dir: projectDir } },
    })
  },
  getPrompt(promptId: string, projectDir?: string) {
    return get<PromptDetailResponse>('/api/prompts/{prompt_id}', {
      params: { path: { prompt_id: promptId }, query: { project_dir: projectDir } },
    })
  },
  savePrompt(promptId: string, systemPrompt: string, userTemplate: string, projectDir?: string) {
    return put<PromptDetailResponse>(
      '/api/prompts/{prompt_id}',
      { system_prompt: systemPrompt, user_template: userTemplate, project_dir: projectDir },
      { params: { path: { prompt_id: promptId } } },
    )
  },
  resetPrompt(promptId: string, projectDir?: string) {
    return post<PromptDetailResponse>(
      '/api/prompts/{prompt_id}/reset',
      { project_dir: projectDir },
      { params: { path: { prompt_id: promptId } } },
    )
  },
  getDictionaries(projectDir?: string) {
    return get<{ ok: boolean; dictionaries: DictionaryItem[]; project_dir: string }>(
      '/api/dictionaries',
      { params: { query: { project_dir: projectDir } } },
    )
  },
  getDictionary(dictId: string, projectDir?: string) {
    return get<DictionaryDetailResponse>('/api/dictionaries/{dict_id}', {
      params: { path: { dict_id: dictId }, query: { project_dir: projectDir } },
    })
  },
  saveDictionary(dictId: string, items: DictionaryItem['items'], projectDir?: string) {
    return put<DictionaryDetailResponse>(
      '/api/dictionaries/{dict_id}',
      { items, project_dir: projectDir },
      { params: { path: { dict_id: dictId } } },
    )
  },
  resetDictionary(dictId: string, projectDir?: string) {
    return post<DictionaryDetailResponse>(
      '/api/dictionaries/{dict_id}/reset',
      { project_dir: projectDir },
      { params: { path: { dict_id: dictId } } },
    )
  },
  testRunPrompt(req: PromptTestRunRequest, signal?: AbortSignal) {
    return post<PromptTestRunResponse>('/api/prompts/test-run', req, { signal })
  },
  previewCompiledPrompt(req: PreviewCompiledPromptRequest) {
    return post<PreviewCompiledPromptResponse>('/api/prompts/preview-compiled', req)
  },
  getStyles(projectDir?: string) {
    return get<StyleRegistryResponse>('/api/styles', {
      params: { query: { project_dir: projectDir } },
    })
  },
  getStyle(cardCode: string, groupCode?: string, projectDir?: string) {
    return get<StyleDetailResponse>('/api/styles/{card_code}', {
      params: {
        path: { card_code: cardCode },
        query: { group_code: groupCode, project_dir: projectDir },
      },
    })
  },
  saveStyle(
    cardCode: string,
    payload: {
      group_code?: string
      slots?: Record<string, string>
      h3_opening?: string
      asset_core_zh?: string
      project_dir?: string
    },
  ) {
    return put<StyleDetailResponse>(
      '/api/styles/{card_code}',
      payload,
      { params: { path: { card_code: cardCode } } },
    )
  },
  resetStyle(cardCode: string, groupCode?: string, projectDir?: string) {
    return post<StyleDetailResponse>(
      '/api/styles/{card_code}/reset',
      { group_code: groupCode, project_dir: projectDir },
      { params: { path: { card_code: cardCode } } },
    )
  },
  testRunStyle(req: StyleTestRunRequest) {
    return post<StyleTestRunResponse>('/api/styles/test-run', req)
  },
}

// ---------------------------------------------------------------------------
// LLM / SSE endpoints: typed bodies, but SSE plumbing stays explicit.
// ---------------------------------------------------------------------------

async function llmPost<T>(
  path: string,
  payload: Record<string, unknown>,
  request?: LLMRequestOptions,
): Promise<T> {
  return post<T>(path, payload, { signal: request?.signal }, '大模型请求失败')
}

async function apiStreamChapterPlanJob(
  jobId: string,
  dramaPath: string,
  after: number,
  onEvent: (event: string, data: Record<string, unknown>) => void,
  signal?: AbortSignal,
) {
  // 与 script / storyboard / assets 的 job 流同一套稳定性语义：指数退避重连、
  // Last-Event-ID 游标续传、排队看门狗。dramaPath 仅为历史签名保留——per-job
  // 端点按 job_id 定位任务，project 过滤在服务端无意义。
  void dramaPath
  return connectJobSse(
    `/api/tasks/${encodeURIComponent(jobId)}/events`,
    onEvent,
    {
      signal,
      after,
      interruptText: '规划事件连接中断，还没收到完成事件',
      idleTimeoutMs: PLAN_JOB_IDLE_TIMEOUT_MS,
      requireSettled: false,
    },
  )
}

function initDramaPipelineStream(
  payload: unknown,
  onEvent: (event: string, data: StudioStreamEvent & Record<string, unknown>) => void,
  request?: LLMRequestOptions,
) {
  const input =
    typeof payload === 'object' && payload !== null && !Array.isArray(payload)
      ? (payload as Record<string, unknown>)
      : {}
  const dramaPath = typeof input.dramaPath === 'string' ? input.dramaPath : undefined
  return submitAndStreamJob<StudioGenerationResponse>(
    '/drama/initialize/jobs',
    { ...input, project: dramaPath },
    onEvent,
    request,
  )
}

function generateStoryboardStream(
  chapter: number,
  scriptContent: string,
  dramaPath: string | undefined,
  onEvent: (event: string, data: StudioStreamEvent & Record<string, unknown>) => void,
  request?: LLMRequestOptions,
) {
  return submitAndStreamJob<StudioGenerationResponse>(
    '/drama/storyboard/jobs',
    {
      chapter,
      script_content: scriptContent,
      project: dramaPath,
    },
    onEvent,
    request,
  )
}

async function streamRegenerateSegment(
  body: { chapter: number; segment_id: number; project?: string },
  onEvent: (event: string, data: Record<string, unknown>) => void,
  signal?: AbortSignal,
  onJobId?: (jobId: string) => void,
) {
  // 单段重出没有独立 useLLMOperation：这里自造 request_id，仍然可被停止键取消。
  const requestId =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `seg-${Date.now()}-${Math.random().toString(16).slice(2)}`
  const controller = new AbortController()
  if (signal) {
    if (signal.aborted) controller.abort()
    else signal.addEventListener('abort', () => controller.abort(), { once: true })
  }
  const frame = await submitJobAndStream(
    '/storyboard/regenerate-segment/jobs',
    body,
    onEvent,
    { requestId, signal: controller.signal, ...(onJobId ? { onJobId } : {}) },
    { idleTimeoutMs: PLAN_JOB_IDLE_TIMEOUT_MS },
  )
  if (!frame) throw new Error('分镜重出失败：没有收到终态事件')
  if (frame.event === 'error') {
    throw new Error(String(frame.data.error || '大模型生成失败'))
  }
  return frame.data
}

async function probeComfyUI(url?: string) {
  try {
    if (url && url.trim()) {
      const json = await post<ComfyTestResult>('/api/comfy/test', { comfy_url: url.trim() })
      return { ...json, ok: Boolean(json?.ok ?? json?.online) }
    }
    const json = await get<ComfyStatusResult>('/api/comfy/status')
    return { ...json, ok: Boolean(json?.online) }
  } catch (error) {
    return {
      ok: false,
      online: false,
      error: error instanceof Error ? error.message : '',
    }
  }
}
