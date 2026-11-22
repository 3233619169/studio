import * as React from "react"
import { toast } from "sonner"

import { Toaster } from "@/components/ui/sonner"
import { api } from "@/api/client"
import { describeRequestError, isAbortError } from "@/api/http"
import type { OneClickNavOptions, OneClickView } from "@/components/onboarding/OneClickShell"
import type { PickAfterDeleteInfo } from "@/components/onboarding/PickPage"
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

export interface StudioLocation {
  view: OneClickView
  dramaId: string | null
}

/**
 * 地址栏只有一层结构：看哪一屏、看哪一本剧。
 * 旧模式的 `mode / stage / node / doc / job / run` 全部退场，读到一律忽略。
 */
export function readStudioLocation(params: URLSearchParams): StudioLocation {
  const v = params.get("view")
  return {
    view: v === "novel" ? "novel" : v === "prompts" ? "prompts" : "pick",
    dramaId: params.get("drama"),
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

/** 视图键只剩 view / drama：切页时把旧链接的残留参数一并清干净 */
function writeLocation(view: OneClickView, dramaId: string | null): URLSearchParams {
  const params = new URLSearchParams(window.location.search)
  params.set("view", view)
  if (dramaId) params.set("drama", dramaId)
  else params.delete("drama")
  for (const key of ["mode", "stage", "seg", "node", "doc", "job", "run", "ep"]) {
    params.delete(key)
  }
  return params
}

export const App: React.FC = () => {
  const initialLocation = React.useMemo(
    () => readStudioLocation(new URLSearchParams(window.location.search)),
    []
  )

  const [dramas, setDramas] = React.useState<DramaInfo[]>([])
  const [dramasLoading, setDramasLoading] = React.useState(true)
  const [activePath, setActivePath] = React.useState("")
  const [view, setView] = React.useState<OneClickView>(initialLocation.view)
  const [manifest, setManifest] = React.useState<PipelineManifest | null>(null)
  const [readError, setReadError] = React.useState("")
  const [settingsOpen, setSettingsOpen] = React.useState(false)
  const [newDramaOpen, setNewDramaOpen] = React.useState(false)
  const initialRouteApplied = React.useRef(false)
  /** 每次导航自增：晚到的切换结果不能覆盖更新的选择 */
  const navGenerationRef = React.useRef(0)
  /** 每次 loadManifest 自增：晚到的旧剧目清单不能覆盖当前剧目 */
  const manifestGenerationRef = React.useRef(0)

  const activeDrama = React.useMemo(
    () =>
      dramas.find((drama) => drama.path.toLowerCase() === activePath.toLowerCase()) ?? null,
    [activePath, dramas]
  )

  const loadManifest = React.useCallback(async (path: string) => {
    // 代数守卫：快速切剧时旧剧目的响应晚到，绝不能把它的画风清单盖到当前剧目上
    // （manifest.styles 直接决定写剧本 payload 的画风参数）。先清掉旧清单，
    // 让画风区在新清单到达前保持空白，而不是展示上一部剧的卡。
    const generation = ++manifestGenerationRef.current
    setManifest(null)
    try {
      const data = await api.getManifest(path || undefined, 1, 1)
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
        const res = await api.getDramas(signal)
        if (!res.ok) {
          setReadError(String((res as { error?: string })?.error || "剧目列表读取失败"))
          setDramasLoading(false)
          return []
        }
        const list = res.dramas || []
        setReadError("")
        setDramas(list)

        if (!initialRouteApplied.current) {
          initialRouteApplied.current = true
          const targetId = initialLocation.dramaId
          const target = targetId ? list.find((drama) => drama.id === targetId) : null
          const serverActive =
            list.find(
              (drama) => drama.path.toLowerCase() === (res.active?.path || "").toLowerCase()
            ) ?? null

          if (targetId && !target) {
            toast.info("链接中的剧目已不存在，已回到剧目列表")
            setView("pick")
            commitUrl(writeLocation("pick", null), "replace")
          }

          const next = target ?? serverActive
          if (next) {
            if ((res.active?.path || "").toLowerCase() !== next.path.toLowerCase()) {
              try {
                const switched = await api.switchDrama(next.path)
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
    [initialLocation.dramaId]
  )

  React.useEffect(() => {
    void loadDramas()
  }, [loadDramas])

  React.useEffect(() => {
    void loadManifest(activePath)
  }, [activePath, loadManifest])

  /** 没有选中剧目时，「原著与分集」不能成立：地址与界面一起回到剧目列表 */
  React.useEffect(() => {
    if (dramasLoading || activeDrama || view === "pick" || view === "prompts") return
    setView("pick")
    commitUrl(writeLocation("pick", null), "replace")
  }, [activeDrama, dramasLoading, view])

  const navigate = React.useCallback(
    (nextView: OneClickView, options: OneClickNavOptions = {}) => {
      navGenerationRef.current += 1
      setView(nextView)
      commitUrl(
        writeLocation(nextView, options.dramaId ?? activeDrama?.id ?? null),
        options.replace ? "replace" : "push"
      )
    },
    [activeDrama?.id]
  )

  const handlePickDrama = React.useCallback(
    async (drama: DramaInfo) => {
      if (drama.path.toLowerCase() === activePath.toLowerCase()) {
        navigate("novel", { dramaId: drama.id })
        return
      }
      const generation = ++navGenerationRef.current
      try {
        const res = await api.switchDrama(drama.path)
        if (generation !== navGenerationRef.current) return
        if (!res.ok) {
          toast.error(res.error || "切换剧目失败，请重试")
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
    const sync = () => {
      const location = readStudioLocation(new URLSearchParams(window.location.search))
      setView(location.view)
      if (location.dramaId) {
        const target = dramas.find((drama) => drama.id === location.dramaId)
        if (target) void handlePickDrama(target)
      }
    }
    window.addEventListener("popstate", sync)
    return () => window.removeEventListener("popstate", sync)
  }, [dramas, handlePickDrama])

  const handleNewDramaSuccess = React.useCallback(
    async (newPath: string) => {
      const list = await loadDramas()
      const created = list.find(
        (drama) => drama.path.toLowerCase() === newPath.toLowerCase()
      )
      if (!created) {
        toast.info("剧目已创建，列表稍后刷新")
        return
      }
      setActivePath(created.path)
      setManifest(null)
      navigate("novel", { dramaId: created.id, replace: true })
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