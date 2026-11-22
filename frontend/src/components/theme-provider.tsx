import * as React from "react"

export type Theme = "light" | "dark" | "system"

const STORAGE_KEY = "studio-theme"

function resolveTheme(theme: Theme): "light" | "dark" {
  if (theme !== "system") return theme
  return window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light"
}

function applyTheme(theme: Theme) {
  const root = document.documentElement
  const resolved = resolveTheme(theme)
  root.classList.toggle("dark", resolved === "dark")
  root.style.colorScheme = resolved
}

interface ThemeContextValue {
  theme: Theme
  resolved: "light" | "dark"
  setTheme: (theme: Theme) => void
  toggle: () => void
}

const ThemeContext = React.createContext<ThemeContextValue | null>(null)

/**
 * 主题切换：写入 localStorage，跟随系统时监听 prefers-color-scheme。
 * token 层已在 index.css 的 `.dark` 中定义，切换只需改 html 的 class。
 */
export const ThemeProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const [theme, setThemeState] = React.useState<Theme>(() => {
    if (typeof window === "undefined") return "system"
    const saved = window.localStorage.getItem(STORAGE_KEY) as Theme | null
    return saved === "light" || saved === "dark" || saved === "system"
      ? saved
      : "system"
  })

  const [resolved, setResolved] = React.useState<"light" | "dark">(() =>
    typeof window === "undefined" ? "light" : resolveTheme(theme)
  )

  React.useEffect(() => {
    applyTheme(theme)
    setResolved(resolveTheme(theme))
    window.localStorage.setItem(STORAGE_KEY, theme)
  }, [theme])

  // 系统主题变化时同步（仅在 system 模式下生效）
  React.useEffect(() => {
    if (theme !== "system") return
    const mql = window.matchMedia("(prefers-color-scheme: dark)")
    const onChange = () => {
      applyTheme("system")
      setResolved(resolveTheme("system"))
    }
    mql.addEventListener("change", onChange)
    return () => mql.removeEventListener("change", onChange)
  }, [theme])

  const value = React.useMemo<ThemeContextValue>(
    () => ({
      theme,
      resolved,
      setTheme: setThemeState,
      toggle: () =>
        setThemeState((prev) => {
          const current = resolveTheme(prev)
          return current === "dark" ? "light" : "dark"
        }),
    }),
    [theme, resolved]
  )

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}

export function useTheme(): ThemeContextValue {
  const ctx = React.useContext(ThemeContext)
  if (!ctx) throw new Error("useTheme 必须在 ThemeProvider 内使用")
  return ctx
}
