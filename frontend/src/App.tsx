import * as React from "react"
import { toast } from "sonner"

import { Toaster } from "@/components/ui/sonner"
import { describeRequestError, isAbortError } from "@/api/http"
import { studioApi, studioData } from "@/api/studioClient"
import type { OneClickNavOptions, OneClickView } from "@/components/onboarding/OneClickShell"
import type { PickAfterDeleteInfo } from "@/components/onboarding/PickPage"
import {
  defaultNovelUiState,
  normalizeNovelUiState,
  readLastNovelState,
  resolveNovelUiState,
  writeLastNovelState,
} from "@/lib/novelUiStateStorage"
import type { DramaInfo, PipelineManifest } from "@/types"

const OneClickShell = React.lazy(() =>
  import("@/components/onboarding/OneClickShell").then(({ OneClickShell }) => ({
    default: OneClickShell,
  }))
)

const SettingsModal = React.lazy(() =>
  import("@/components/modals/SettingsModal").then(({ SettingsModal }) => ({
    default: SettingsModal,
  }))
)

const NewDramaModal = React.lazy(() =>
  import("@/components/modals/NewDramaModal").then(({ NewDramaModal }) => ({
    default: NewDramaModal,
  }))
)

/** 章节工作台的阶段页签；ChapterTablePanel 的本地 DetailTab 与此值集一致（结构兼容） */
export type NovelDetailTab = "script" | "assets" | "storyboard"

/**
 * 章节工作台的整组视图状态：chapter 为 null = 尚未进入任何章节（pick 等场景），
 * tab 为 null = 未指定。URL → App → Shell → Flow → Panel 全链路里它是同一形状的唯一载体。
 */
/** 剧本阶段内的视图：正稿 / 原著对照 / 原著（仅 tab=script 时有意义，编入 URL 的 ?view=） */
export type NovelScriptView = "script" | "compare" | "source"

export interface NovelUiState {
  chapter: number | null
  tab: NovelDetailTab | null
  scriptView: NovelScriptView | null
}

const EMPTY_NOVEL_UI_STATE: NovelUiState = { chapter: null, tab: null, scriptView: null }

export interface StudioLocation {
  view: OneClickView
  dramaId: string | null
  chapter: number | null
  tab: NovelDetailTab | null
  scriptView?: NovelScriptView | null
}

/** 第 4 参 uiState 仅 view === "novel" 时有意义（编入 URL 的 chapter/tab），其它视图调用方不传 */
export type StudioNavigate = (
  view: OneClickView,
  dramaId: string | null,
  mode: "push" | "replace",
  uiState?: NovelUiState
) => void

type DramaListPayload = {
  ok: boolean
  dramas: DramaInfo[]
  active?: { path?: string } | null
  error?: string
}

type DramaSwitchPayload = {
  ok: boolean
  active_path: string
  error?: string
}

/** chapter 只认正整数十进制串，其余一律当作无参数（R4：非法值静默忽略，不抛错） */
function parseNovelChapter(raw: string | null): number | null {
  if (!raw || !/^\d+$/.test(raw)) return null
  const parsed = Number.parseInt(raw, 10)
  return parsed > 0 ? parsed : null
}

function parseNovelTab(raw: string | null): NovelDetailTab | null {
  return raw === "script" || raw === "assets" || raw === "storyboard" ? raw : null
}

/**
 * 地址栏只有一层结构：看哪一屏、看哪一本剧。
 * 旧模式的 `mode / stage / node / doc / job / run` 全部退场，读到一律忽略。
 */
export function readStudioLocation(params: URLSearchParams): StudioLocation {
  const v = params.get("view")
  const view: OneClickView = v === "novel" ? "novel" : v === "prompts" ? "prompts" : "pick"
  // 章节钻取参数只在原著视图有意义；旧链接把 chapter/tab 混在 mode/stage 里传进来，
  // 其它视图一律丢弃，避免地址栏残留影响下一屏。
  return {
    view,
    dramaId: params.get("drama"),
    chapter: view === "novel" ? parseNovelChapter(params.get("chapter")) : null,
    tab: view === "novel" ? parseNovelTab(params.get("tab")) : null,
  }
}

function paramsEqual(a: URLSearchParams, b: URLSearchParams): boolean {
  const keys = new Set<string>([...a.keys(), ...b.keys()])
  for (const key of keys) {
    if (a.get(key) !== b.get(key)) return false
  }
  return true
}

function commitUrl(params: URLSearchParams, mode: "push" | "replace") {
  const current = new URLSearchParams(window.location.search)
  if (paramsEqual(current, params)) return
  const next = `${window.location.pathname}?${params.toString()}${window.location.hash}`
  if (mode === "replace") window.history.replaceState({}, "", next)
  else window.history.pushState({}, "", next)
}

/**
 * 视图键只剩 view / drama：切页时把旧链接的残留参数一并清干净。
 * novel 视图额外承载章节钻取（chapter/tab）：仅当显式传入且非 null 才写入，
 * 其余情况（切到其它屏、切剧时不带 uiState）一律删除，保证地址栏无残留。
 */
function writeLocation(
  view: OneClickView,
  dramaId: string | null,
  uiState?: NovelUiState
): URLSearchParams {
  const params = new URLSearchParams(window.location.search)
  params.set("view", view)
  if (dramaId) params.set("drama", dramaId)
  else params.delete("drama")
  for (const key of ["mode", "stage", "seg", "node", "doc", "job", "run", "ep"]) {
    params.delete(key)
  }
  if (view === "novel" && uiState?.chapter != null) {
    params.set("chapter", String(uiState.chapter))
  } else {
    params.delete("chapter")
  }
  if (view === "novel" && uiState?.tab) {
    params.set("tab", uiState.tab)
  } else {
    params.delete("tab")
  }
  return params
}

export const App: React.FC<{
  initialLocation?: StudioLocation
  onNavigate?: StudioNavigate
}> = ({ initialLocation: routedLocation, onNavigate }) => {
  const initialLocation = React.useMemo(
    () =>
      routedLocation ??
      readStudioLocation(new URLSearchParams(window.location.search)),
    [routedLocation]
  )

  const [dramas, setDramas] = React.useState<DramaInfo[]>([])
  const [dramasLoading, setDramasLoading] = React.useState(true)
  const [activePath, setActivePath] = React.useState("")
  const [view, setView] = React.useState<OneClickView>(initialLocation.view)
  /**
   * 章节钻取的整组视图状态：URL 显式给了 chapter/tab 就用 URL；否则恢复该剧目
   * 上一次的工作台现场（跨 prompts/pick 路由卸载后仍能回到原章节与阶段）。
   * pick 不带剧目，保持空状态；novel/prompts 有剧目但从未进过章节时默认第 1 章。
   */
  const initialNovelUiState = React.useMemo<NovelUiState>(() => {
    const fromUrl = normalizeNovelUiState({
      chapter: initialLocation.chapter,
      tab: initialLocation.tab,
      scriptView: initialLocation.scriptView ?? null,
    })
    if (fromUrl) return fromUrl
    if (!initialLocation.dramaId) return EMPTY_NOVEL_UI_STATE
    return resolveNovelUiState(initialLocation.dramaId)
  }, [initialLocation])
  const [novelUiState, setNovelUiState] = React.useState<NovelUiState>(initialNovelUiState)
  const [manifest, setManifest] = React.useState<PipelineManifest | null>(null)
  const [readError, setReadError] = React.useState("")
  const [settingsOpen, setSettingsOpen] = React.useState(false)
  const [newDramaOpen, setNewDramaOpen] = React.useState(false)
  const initialRouteApplied = React.useRef(false)
  const initialDramaIdRef = React.useRef(initialLocation.dramaId)
  /** 每次导航自增：晚到的切换结果不能覆盖更新的选择 */
  const navGenerationRef = React.useRef(0)
  /** 每次 loadManifest 自增：晚到的旧剧目清单不能覆盖当前剧目 */
  const manifestGenerationRef = React.useRef(0)

  const activeDrama = React.useMemo(
    () =>
      dramas.find((drama) => drama.path.toLowerCase() === activePath.toLowerCase()) ?? null,
    [activePath, dramas]
  )

  /** 记住该剧目最后一次有效的工作台现场，供路由重挂后恢复。 */
  React.useEffect(() => {
    if (!activeDrama?.id) return
    writeLastNovelState(activeDrama.id, novelUiState)
  }, [activeDrama?.id, novelUiState])

  const loadManifest = React.useCallback(async (path: string) => {
    // 代数守卫：快速切剧时旧剧目的响应晚到，绝不能把它的画风清单盖到当前剧目上
    // （manifest.styles 直接决定写剧本 payload 的画风参数）。先清掉旧清单，
    // 让画风区在新清单到达前保持空白，而不是展示上一部剧的卡。
    const generation = ++manifestGenerationRef.current
    setManifest(null)
    try {
      const data = await studioData<PipelineManifest>(
        studioApi.GET("/api/pipeline/manifest", {
          params: { query: { project: path || undefined, ep: 1, chapter: 1 } },
        }),
        "流水线清单读取失败"
      )
      if (generation !== manifestGenerationRef.current) return
      if (data?.ok) {
        setManifest(data)
        return
      }
      setReadError(String((data as { error?: string })?.error || "流水线清单读取失败"))
    } catch (error) {
      if (generation !== manifestGenerationRef.current) return
      if (isAbortError(error)) return
      setReadError(describeRequestError(error))
    }
  }, [])

  const loadDramas = React.useCallback(
    async (signal?: AbortSignal): Promise<DramaInfo[]> => {
      try {
        const res = await studioData<DramaListPayload>(
          studioApi.GET("/api/dramas/list", { signal }),
          "剧目列表读取失败"
        )
        if (!res.ok) {
          setReadError(String((res as { error?: string }).error || "剧目列表读取失败"))
          setDramasLoading(false)
          return []
        }
        const list = res.dramas || []
        setReadError("")
        setDramas(list)

        if (!initialRouteApplied.current) {
          initialRouteApplied.current = true
          const targetId = initialDramaIdRef.current
          const target = targetId ? list.find((drama) => drama.id === targetId) : null
          const serverActive =
            list.find(
              (drama) => drama.path.toLowerCase() === (res.active?.path || "").toLowerCase()
            ) ?? null

          if (targetId && !target) {
            toast.info("链接中的剧目已不存在，已回到剧目列表")
            setView("pick")
            setNovelUiState(EMPTY_NOVEL_UI_STATE)
            if (onNavigate) onNavigate("pick", null, "replace")
            else commitUrl(writeLocation("pick", null), "replace")
          }

          const next = target ?? serverActive
          if (next) {
            if ((res.active?.path || "").toLowerCase() !== next.path.toLowerCase()) {
              try {
                const switched = await studioData<DramaSwitchPayload>(
                  studioApi.POST("/api/dramas/switch", {
                    body: { path: next.path, project: next.path },
                  }),
                  "切换剧目失败"
                )
                setActivePath(switched.ok ? switched.active_path || next.path : serverActive?.path || "")
              } catch (error) {
                toast.error(`切换剧目失败：${describeRequestError(error)}`)
                setActivePath(serverActive?.path || "")
              }
            } else {
              setActivePath(next.path)
            }
          }
        } else {
          setActivePath((currentPath) =>
            currentPath &&
            list.some((drama) => drama.path.toLowerCase() === currentPath.toLowerCase())
              ? currentPath
              : ""
          )
        }

        setDramasLoading(false)
        return list
      } catch (error) {
        if (!isAbortError(error)) setReadError(describeRequestError(error))
        setDramasLoading(false)
        return []
      }
    },
    [onNavigate]
  )

  React.useEffect(() => {
    void loadDramas()
  }, [loadDramas])

  /**
   * 路由是视图唯一入口：TanStack Router 前进/后退时同步 App.view。
   * 不能只在初始化读一次 initialLocation，否则 URL 回退后界面会停在上一个屏。
   */
  const routedView = routedLocation?.view
  React.useEffect(() => {
    if (routedView) setView(routedView)
  }, [routedView])

  /**
   * 浏览器后退/前进改变 URL search 时，同步章节钻取状态（与 routedView effect 同模式）。
   * 面板上报写回的 URL 与 state 本就同值，effect 读到同值由 React bail out，天然无回环。
   * 只在 novel 视图同步：去 pick/prompts 期间 URL 本就没有 chapter/tab，若让 null 回流，
   * 会把同剧往返时保留的工作现场清掉（转剧本中切指令中心再回来不应跳章）。
   */
  const routedChapter = routedLocation?.chapter ?? null
  const routedTab = routedLocation?.tab ?? null
  const routedScriptView = routedLocation?.scriptView ?? null
  const hasRoutedLocation = Boolean(routedLocation)
  React.useEffect(() => {
    if (!hasRoutedLocation) return
    if (routedView !== "novel") return
    setNovelUiState((current) =>
      current.chapter === routedChapter &&
      current.tab === routedTab &&
      current.scriptView === routedScriptView
        ? current
        : { chapter: routedChapter, tab: routedTab, scriptView: routedScriptView }
    )
  }, [hasRoutedLocation, routedChapter, routedScriptView, routedTab, routedView])

  /** URL 指定剧目时同步切换后端 active，不再靠 App 重建来兜底。 */
  const routeDramaId = routedLocation?.dramaId ?? null
  React.useEffect(() => {
    if (dramasLoading || !routeDramaId) return
    const target = dramas.find((drama) => drama.id === routeDramaId)
    if (!target) return
    if (activePath && target.path.toLowerCase() === activePath.toLowerCase()) return
    let cancelled = false
    void (async () => {
      try {
        const switched = await studioData<DramaSwitchPayload>(
          studioApi.POST("/api/dramas/switch", {
            body: { path: target.path, project: target.path },
          }),
          "切换剧目失败"
        )
        if (cancelled || !switched.ok) return
        setActivePath(switched.active_path || target.path)
        setManifest(null)
      } catch (error) {
        if (!cancelled) setReadError(describeRequestError(error))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [activePath, dramas, dramasLoading, routeDramaId])

  React.useEffect(() => {
    void loadManifest(activePath)
  }, [activePath, loadManifest])

  /** 没有选中剧目时，章节工作台不能成立：地址与界面一起回到剧目列表 */
  React.useEffect(() => {
    if (dramasLoading || activeDrama || view === "pick" || view === "prompts") return
    setView("pick")
    setNovelUiState(EMPTY_NOVEL_UI_STATE)
    if (onNavigate) onNavigate("pick", null, "replace")
    else commitUrl(writeLocation("pick", null), "replace")
  }, [activeDrama, dramasLoading, view, onNavigate])

  const navigate = React.useCallback(
    (nextView: OneClickView, options: OneClickNavOptions = {}) => {
      navGenerationRef.current += 1
      setView(nextView)
      // 剧目列表（pick）是跨剧目的一级页，地址不携带当前剧目；否则会被 /p/:id 重定向回工作台
      const dramaId = nextView === "pick" ? null : (options.dramaId ?? activeDrama?.id ?? null)
      // 同剧往返（novel ↔ prompts/pick）保留章节钻取现场；换剧目时则取该剧目自己
      // 上一次的现场，没有记录才默认第 1 章。章节列表页已下线，novel 永远带有效章。
      const isDramaSwitch = dramaId !== null && dramaId !== activeDrama?.id
      const requestedState = normalizeNovelUiState(options.novelUiState)
      const uiStateToWrite =
        nextView === "novel"
          ? (requestedState ??
            (isDramaSwitch ? null : normalizeNovelUiState(novelUiState)) ??
            readLastNovelState(dramaId) ??
            defaultNovelUiState())
          : undefined
      if (uiStateToWrite) setNovelUiState(uiStateToWrite)
      if (onNavigate) {
        onNavigate(nextView, dramaId, options.replace ? "replace" : "push", uiStateToWrite)
        return
      }
      commitUrl(
        writeLocation(nextView, dramaId, uiStateToWrite),
        options.replace ? "replace" : "push"
      )
    },
    [activeDrama?.id, novelUiState, onNavigate]
  )

  /**
   * 面板上报的章节钻取状态：整组 setState + 写 URL。
   * mode 由调用方按写策略决定（chapter 变化 push、tab 变化 replace）；URL 写失败由
   * commitUrl 的调用环境静默容忍，不新增弹错。
   */
  const handleNovelUiStateChange = React.useCallback(
    (next: NovelUiState, mode: "push" | "replace") => {
      const normalized = normalizeNovelUiState(next) ?? next
      setNovelUiState(normalized)
      const dramaId = activeDrama?.id ?? null
      writeLastNovelState(dramaId, normalized)
      if (onNavigate) onNavigate("novel", dramaId, mode, normalized)
      else commitUrl(writeLocation("novel", dramaId, normalized), mode)
    },
    [activeDrama?.id, onNavigate]
  )

  const handlePickDrama = React.useCallback(
    async (drama: DramaInfo) => {
      if (drama.path.toLowerCase() === activePath.toLowerCase()) {
        navigate("novel", { dramaId: drama.id })
        return
      }
      const generation = ++navGenerationRef.current
      try {
        const res = await studioData<DramaSwitchPayload>(
          studioApi.POST("/api/dramas/switch", {
            body: { path: drama.path, project: drama.path },
          }),
          "切换剧目失败"
        )
        if (generation !== navGenerationRef.current) return
        if (!res.ok) {
          toast.error((res as { error?: string }).error || "切换剧目失败，请重试")
          return
        }
        setActivePath(res.active_path || drama.path)
        setManifest(null)
        navigate("novel", { dramaId: drama.id })
      } catch (error) {
        if (generation !== navGenerationRef.current) return
        const message = describeRequestError(error)
        setReadError(message)
        toast.error(`网络请求异常：${message}`)
      }
    },
    [activePath, navigate]
  )

  React.useEffect(() => {
    // Router owns history when mounted; this fallback only keeps the plain
    // query-string entry working in tests and embedded previews.
    if (onNavigate) return
    const sync = () => {
      const location = readStudioLocation(new URLSearchParams(window.location.search))
      setView(location.view)
      // 回退模式没有 routedLocation effect，浏览器后退的 chapter/tab 在这里同步。
      // 只在 novel 条目上同步：停在 prompts/pick 条目时保留内存里的钻取现场，
      // 从侧栏返回工作台时才有现场可回（与 router 模式的守卫语义一致）。
      if (location.view === "novel") {
        setNovelUiState({ chapter: location.chapter, tab: location.tab, scriptView: null })
      }
      if (location.dramaId) {
        const target = dramas.find((drama) => drama.id === location.dramaId)
        if (target) void handlePickDrama(target)
      }
    }
    window.addEventListener("popstate", sync)
    return () => window.removeEventListener("popstate", sync)
  }, [dramas, handlePickDrama, onNavigate])

  const handleNewDramaSuccess = React.useCallback(
    async (newPath: string) => {
      const list = await loadDramas()
      const created = list.find(
        (drama) => drama.path.toLowerCase() === newPath.toLowerCase()
      )
      // The folder name is the project id; use it even when a just-created
      // directory has not appeared in a cached list response yet.
      const createdId = created?.id ?? newPath.replace(/\\/g, "/").split("/").pop()
      if (!createdId) {
        toast.info("剧目已创建，列表稍后刷新")
        return
      }
      setActivePath(created?.path || newPath)
      setManifest(null)
      navigate("novel", { dramaId: createdId, replace: true })
    },
    [loadDramas, navigate]
  )

  /** 剧目删改后的收尾：先刷新列表；删掉的正是当前剧目时清空 active 并退回列表页 */
  const handleAfterDramaDelete = React.useCallback(
    (info: PickAfterDeleteInfo) => {
      void loadDramas()
      if (!info.activeDeleted) return
      setActivePath("")
      setManifest(null)
      navigate("pick", { replace: true })
    },
    [loadDramas, navigate]
  )

  /* 稳定引用的回调：下游组件已 memo 化，内联箭头会在每次 App 渲染时打破 memo */
  const handleRetryRead = React.useCallback(() => {
    void loadDramas()
    void loadManifest(activePath)
  }, [loadDramas, loadManifest, activePath])
  const handleOpenSettings = React.useCallback(() => setSettingsOpen(true), [])
  const handleOpenNewDrama = React.useCallback(() => setNewDramaOpen(true), [])

  return (
    <>
      <React.Suspense
        fallback={
          <div className="text-muted-foreground flex min-h-dvh items-center justify-center text-ui-body">
            正在载入工作室…
          </div>
        }
      >
        <OneClickShell
          view={view}
          dramas={dramas}
          dramasLoading={dramasLoading}
          activeDrama={activeDrama}
          styleModel={manifest?.styles ?? null}
          numbers={manifest?.numbers ?? null}
          readError={readError}
          onRetryRead={handleRetryRead}
          onNavigate={navigate}
          onPickDrama={handlePickDrama}
          onAfterDramaDelete={handleAfterDramaDelete}
          onImportNovel={handleOpenNewDrama}
          onOpenSettings={handleOpenSettings}
          novelUiState={novelUiState}
          onNovelUiStateChange={handleNovelUiStateChange}
        />
      </React.Suspense>

      <Toaster position="top-right" closeButton />

      <React.Suspense fallback={null}>
        {settingsOpen ? (
          <SettingsModal
            open
            onOpenChange={setSettingsOpen}
            projectPath={activeDrama?.path}
            projectName={activeDrama?.name}
          />
        ) : null}

        {newDramaOpen ? (
          <NewDramaModal
            open
            onOpenChange={setNewDramaOpen}
            onSuccess={(newPath) => void handleNewDramaSuccess(newPath)}
          />
        ) : null}
      </React.Suspense>
    </>
  )
}

export default App