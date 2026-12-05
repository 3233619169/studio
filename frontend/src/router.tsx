import {
  Outlet,
  createRootRoute,
  createRoute,
  createRouter,
  useNavigate,
  useParams,
  useSearch,
  useRouterState,
} from '@tanstack/react-router'
import * as React from 'react'

import App from './App'
import type {
  NovelDetailTab,
  NovelScriptView,
  StudioLocation,
  StudioNavigate,
} from "@/lib/studioNav/types"
import { AdminRoute } from './components/admin/AdminRoute'
import { AuthGate } from './components/auth/AuthGate'
import { readLastNovelState, resolveNovelUiState } from './lib/novelUiStateStorage'
import { DEFAULT_SCRIPT_VIEW } from './lib/novelScriptView'

/**
 * URL contract:
 *   /                          → drama picker
 *   /p/{dramaId}/novel                          → 恢复该剧上次章节阶段（无记录则第 1 章剧本）
 *   /p/{dramaId}/novel/{chapter}/{stage}        → 章节阶段页，stage = script | assets | storyboard
 *   /p/{dramaId}/novel/{chapter}/script?view=compare|source → 剧本阶段内视图
 *   /p/{dramaId}/prompts       → prompt/dictionary/style workbench for a drama
 *   /prompts                   → global prompt workbench
 *
 * 章节列表页已下线：novel 根路径不再渲染全章表格，而是恢复到该剧上次的
 * chapter/tab（App 也会从 localStorage 恢复同一份现场，跨路由重挂不丢页签）。
 * 旧链接 `/p/{id}/novel?chapter=&tab=` 一次性 replace 成阶段路径；
 * 旧链接 `/?view=novel&drama=d-1` 同理。均不 302 缓存，书签继续可用。
 */

type StudioSearch = {
  chapter?: number
  tab?: NovelDetailTab
  scriptView?: NovelScriptView
}

const STAGE_TABS: readonly NovelDetailTab[] = ['script', 'assets', 'storyboard']

function parseChapterParam(raw: string): number | null {
  return /^\d+$/.test(raw) && Number.parseInt(raw, 10) > 0 ? Number.parseInt(raw, 10) : null
}

function parseStageParam(raw: string): NovelDetailTab | null {
  return (STAGE_TABS as readonly string[]).includes(raw) ? (raw as NovelDetailTab) : null
}

function parseScriptViewRaw(raw: unknown): NovelScriptView | undefined {
  return raw === 'script' || raw === 'compare' || raw === 'source' ? raw : undefined
}

/** 阶段路由的 search 只承载剧本阶段内的视图；其它参数一律丢弃 */
function parseScriptViewSearch(search: Record<string, unknown>): { view?: NovelScriptView } {
  const view = parseScriptViewRaw(search.view)
  return view ? { view } : {}
}

/**
 * novel 视图 URL search 的唯一解析口径：chapter 只认正整数（URL 里是十进制串，
 * navigate 时可能已是 number），tab 只认三值枚举；非法值不进返回对象 = 按无参数处理（R4），不抛错。
 * 同时服务于 projectViewRoute 的 validateSearch 与 StudioRoute 的 useSearch 兜底解析。
 */
function parseStudioSearch(search: Record<string, unknown>): StudioSearch {
  const result: StudioSearch = {}
  const chapterRaw = search.chapter
  if (typeof chapterRaw === 'number') {
    if (Number.isInteger(chapterRaw) && chapterRaw > 0) result.chapter = chapterRaw
  } else if (typeof chapterRaw === 'string' && /^\d+$/.test(chapterRaw)) {
    const parsed = Number.parseInt(chapterRaw, 10)
    if (parsed > 0) result.chapter = parsed
  }
  const tabRaw = search.tab
  if (tabRaw === 'script' || tabRaw === 'assets' || tabRaw === 'storyboard') {
    result.tab = tabRaw
  } else if (tabRaw === 'source') {
    // 旧「本章原著」tab 映射为剧本阶段的原著视图
    result.tab = 'script'
    result.scriptView = 'source'
  }
  const viewRaw = parseScriptViewRaw(search.view)
  if (viewRaw) result.scriptView = viewRaw
  return result
}

function decodeRouteParam(value: string): string {
  try {
    return decodeURIComponent(value)
  } catch {
    return value
  }
}

function studioLocationFromPath(
  pathname: string,
  search: Record<string, unknown>,
): StudioLocation {
  const path = pathname.replace(/\/+$/, '') || '/'
  if (path === '/') return { view: 'pick', dramaId: null, chapter: null, tab: null }
  if (path === '/prompts') return { view: 'prompts', dramaId: null, chapter: null, tab: null }

  const project = path.match(/^\/p\/([^/]+)(?:\/(.*))?$/)
  if (!project) return { view: 'pick', dramaId: null, chapter: null, tab: null }
  const dramaId = decodeRouteParam(project[1])
  const rest = project[2] ?? ''
  if (rest === 'prompts') return { view: 'prompts', dramaId, chapter: null, tab: null }

  const restored = resolveNovelUiState(dramaId)
  const stage = rest.match(/^novel\/([^/]+)\/([^/]+)$/)
  if (stage) {
    const chapter = parseChapterParam(stage[1])
    const tab = parseStageParam(stage[2])
    if (chapter !== null && tab) {
      return {
        view: 'novel',
        dramaId,
        chapter,
        tab,
        scriptView: tab === 'script' ? (parseScriptViewRaw(search.view) ?? DEFAULT_SCRIPT_VIEW) : null,
      }
    }
  }

  const chapterIndex = rest.match(/^novel\/([^/]+)$/)
  if (chapterIndex) {
    const chapter = parseChapterParam(chapterIndex[1])
    const targetChapter = chapter ?? restored.chapter
    const sameChapter = restored.chapter === targetChapter
    const tab = sameChapter ? (restored.tab ?? 'script') : 'script'
    return {
      view: 'novel',
      dramaId,
      chapter: targetChapter,
      tab,
      scriptView: tab === 'script' ? (sameChapter ? restored.scriptView : DEFAULT_SCRIPT_VIEW) : null,
    }
  }

  return {
    view: 'novel',
    dramaId,
    chapter: restored.chapter,
    tab: restored.tab ?? 'script',
    scriptView: restored.tab === 'script' ? restored.scriptView : null,
  }
}

function StudioRoot() {
  const navigate = useNavigate()
  const location = useRouterState({ select: (state) => state.location })
  const onNavigate = React.useCallback<StudioNavigate>(
    (view, dramaId, mode, uiState) => {
      const replace = mode === 'replace'
      if (view === 'pick' || !dramaId) {
        navigate({ to: '/', search: () => ({}), replace })
      } else if (view === 'prompts') {
        navigate({
          to: `/p/${encodeURIComponent(dramaId)}/prompts`,
          search: () => ({}),
          replace,
        })
      } else if (uiState?.chapter != null) {
        const stage = uiState.tab ?? 'script'
        const stageScriptView = stage === 'script' ? uiState.scriptView : null
        navigate({
          to: `/p/${encodeURIComponent(dramaId)}/novel/${uiState.chapter}/${stage}`,
          search: () =>
            stageScriptView && stageScriptView !== 'script' ? { view: stageScriptView } : {},
          replace,
        })
      } else {
        const fallback = resolveNovelUiState(dramaId)
        navigate({
          to: `/p/${encodeURIComponent(dramaId)}/novel/${fallback.chapter}/${fallback.tab ?? 'script'}`,
          search: () =>
            fallback.tab === 'script' && fallback.scriptView && fallback.scriptView !== 'script'
              ? { view: fallback.scriptView }
              : {},
          replace,
        })
      }
    },
    [navigate],
  )

  if (/^\/(login|admin)(?:\/|$)/.test(location.pathname)) return null
  return (
    <App
      initialLocation={studioLocationFromPath(location.pathname, location.search)}
      onNavigate={onNavigate}
    />
  )
}

const rootRoute = createRootRoute({
  component: function RootLayout() {
    return (
      <AuthGate>
        <StudioRoot />
        <Outlet />
      </AuthGate>
    )
  },
})

const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/login',
  component: function LoginRoute() {
    const navigate = useNavigate()
    React.useEffect(() => {
      // AuthGate already replaced the outlet with the form when a login was
      // required; reaching this component means the session is valid.
      navigate({ to: '/', replace: true })
    }, [navigate])
    return null
  },
})

const indexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  component: function IndexRoute() {
    const navigate = useNavigate()
    const search = useSearch({ strict: false }) as Record<string, unknown>
    const legacyView = typeof search.view === 'string' ? search.view : ''
    const dramaId = typeof search.drama === 'string' ? search.drama : ''
    React.useEffect(() => {
      if (legacyView === 'novel' && dramaId) {
        const restored = resolveNovelUiState(dramaId)
        navigate({
          to: `/p/${encodeURIComponent(dramaId)}/novel/${restored.chapter}/${restored.tab ?? 'script'}`,
          search: () =>
            restored.tab === 'script' && restored.scriptView && restored.scriptView !== 'script'
              ? { view: restored.scriptView }
              : {},
          replace: true,
        })
      } else if (legacyView === 'prompts') {
        navigate({ to: '/prompts', replace: true })
      }
    }, [dramaId, legacyView, navigate])
    return null
  },
})

const promptsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/prompts',
  component: () => null,
})

const adminRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/admin',
  component: AdminRoute,
})

const projectRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/p/$dramaId',
  component: function ProjectIndexRoute() {
    const { dramaId } = useParams({ from: '/p/$dramaId' })
    const navigate = useNavigate()
    React.useEffect(() => {
      const restored = resolveNovelUiState(dramaId)
      navigate({
        to: `/p/${encodeURIComponent(dramaId)}/novel/${restored.chapter}/${restored.tab ?? 'script'}`,
        search: () =>
          restored.tab === 'script' && restored.scriptView && restored.scriptView !== 'script'
            ? { view: restored.scriptView }
            : {},
        replace: true,
      })
    }, [dramaId, navigate])
    return null
  },
})

const projectViewRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/p/$dramaId/$view',
  validateSearch: parseStudioSearch,
  component: function ProjectViewRoute() {
    const { dramaId, view } = useParams({ from: '/p/$dramaId/$view' })
    const legacy = useSearch({ from: '/p/$dramaId/$view' })
    const navigate = useNavigate()
    const normalized = view === 'prompts' ? 'prompts' : 'novel'
    // 旧 query 钻取（?chapter=&tab=）一次性改写为阶段路径；没有 chapter 时恢复上次现场。
    const legacyChapter = normalized === 'novel' ? (legacy.chapter ?? null) : null
    const legacyTab = legacy.tab ?? 'script'
    const legacyScriptView = legacyTab === 'script' ? legacy.scriptView : undefined
    const restored = normalized === 'novel' ? readLastNovelState(dramaId) : null
    const restoreChapter = restored?.chapter ?? 1
    const restoreTab = restored?.tab ?? 'script'
    const restoreScriptView =
      restoreTab === 'script' ? (restored?.scriptView ?? DEFAULT_SCRIPT_VIEW) : null
    const targetChapter = legacyChapter ?? restoreChapter
    const targetTab = legacyChapter !== null ? legacyTab : restoreTab
    const targetScriptView = legacyChapter !== null ? legacyScriptView : restoreScriptView
    React.useEffect(() => {
      if (view !== normalized) {
        navigate({
          to: `/p/${encodeURIComponent(dramaId)}/${normalized}`,
          replace: true,
        })
      } else if (normalized === 'novel') {
        // 章节列表页已下线：/p/:id/novel 与旧 query 都落到具体章节阶段。
        navigate({
          to: `/p/${encodeURIComponent(dramaId)}/novel/${targetChapter}/${targetTab}`,
          search: () =>
            targetScriptView && targetScriptView !== 'script' ? { view: targetScriptView } : {},
          replace: true,
        })
      }
    }, [
      dramaId,
      navigate,
      normalized,
      targetChapter,
      targetScriptView,
      targetTab,
      view,
    ])
    return null
  },
})

const stageRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/p/$dramaId/novel/$chapter/$stage',
  validateSearch: parseScriptViewSearch,
  component: function ProjectStageRoute() {
    const { dramaId, chapter, stage } = useParams({ from: '/p/$dramaId/novel/$chapter/$stage' })
    const { view: scriptView } = useSearch({ from: '/p/$dramaId/novel/$chapter/$stage' })
    const navigate = useNavigate()
    const chapterNum = parseChapterParam(chapter)
    const tab = parseStageParam(stage)
    const valid = chapterNum !== null && tab !== null
    React.useEffect(() => {
      // 非法章节号或阶段名：回到该剧上次现场（无记录则第 1 章剧本），不展示半成品页面
      if (!valid) {
        const restored = resolveNovelUiState(dramaId)
        navigate({
          to: `/p/${encodeURIComponent(dramaId)}/novel/${restored.chapter}/${restored.tab ?? 'script'}`,
          search: () =>
            restored.tab === 'script' && restored.scriptView && restored.scriptView !== 'script'
              ? { view: restored.scriptView }
              : {},
          replace: true,
        })
      }
    }, [dramaId, navigate, valid])
    return null
  },
})

const chapterIndexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/p/$dramaId/novel/$chapter',
  component: function ChapterIndexRoute() {
    const { dramaId, chapter } = useParams({ from: '/p/$dramaId/novel/$chapter' })
    const navigate = useNavigate()
    const chapterNum = parseChapterParam(chapter)
    React.useEffect(() => {
      // 同一章回到上次的阶段页签；没有记录（或章号无效）时回该剧默认入口。
      const restored = readLastNovelState(dramaId)
      const targetChapter =
        chapterNum !== null ? chapterNum : (restored?.chapter ?? 1)
      const sameChapter = Boolean(restored && restored.chapter === targetChapter)
      const targetTab = sameChapter ? (restored?.tab ?? 'script') : 'script'
      const targetScriptView =
        targetTab === 'script'
          ? (sameChapter && restored?.scriptView) || DEFAULT_SCRIPT_VIEW
          : null
      navigate({
        to: `/p/${encodeURIComponent(dramaId)}/novel/${targetChapter}/${targetTab}`,
        search: () =>
          targetScriptView && targetScriptView !== 'script' ? { view: targetScriptView } : {},
        replace: true,
      })
    }, [chapterNum, dramaId, navigate])
    return null
  },
})

const catchAllRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/$',
  component: function CatchAllRoute() {
    const navigate = useNavigate()
    React.useEffect(() => {
      navigate({ to: '/', replace: true })
    }, [navigate])
    return null
  },
})

const routeTree = rootRoute.addChildren([
  indexRoute,
  loginRoute,
  promptsRoute,
  adminRoute,
  projectRoute,
  projectViewRoute,
  stageRoute,
  chapterIndexRoute,
  catchAllRoute,
])

export const router = createRouter({
  routeTree,
  defaultPreload: 'intent',
  defaultPreloadStaleTime: 0,
})

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}
