import * as React from "react"

/**
 * 工作区会话快照：只保存「界面正在看什么」，不保存服务端数据的副本。
 *
 * 切页时组件常驻，内存状态已经够用；sessionStorage 只负责刷新/崩溃后的
 * 最后一道恢复。键按剧目隔离，切书不会把上一本的页签带过来。
 */
const PREFIX = "studio:workspace:"

function storageKey(scope: string, key: string): string {
  return `${PREFIX}${scope || "global"}:${key}`
}

export function readWorkspaceState<T>(scope: string, key: string, fallback: T): T {
  try {
    const raw = sessionStorage.getItem(storageKey(scope, key))
    if (raw === null) return fallback
    return JSON.parse(raw) as T
  } catch {
    return fallback
  }
}

export function writeWorkspaceState<T>(scope: string, key: string, value: T): void {
  try {
    sessionStorage.setItem(storageKey(scope, key), JSON.stringify(value))
  } catch {
    // 隐私模式/配额满时退回内存状态，不能因为持久化失败影响主流程
  }
}

export function clearWorkspaceState(scope: string): void {
  try {
    const prefix = storageKey(scope, "")
    const keys: string[] = []
    for (let index = 0; index < sessionStorage.length; index += 1) {
      const key = sessionStorage.key(index)
      if (key?.startsWith(prefix)) keys.push(key)
    }
    for (const key of keys) sessionStorage.removeItem(key)
  } catch {
    // 同上：清理失败不影响页面
  }
}

/**
 * 带持久化的 useState。值变化写 sessionStorage；组件重挂时优先读回。
 * `initial` 只在没有快照时使用，避免把服务端最新值覆盖成旧草稿。
 */
export function useWorkspaceState<T>(
  scope: string,
  key: string,
  initial: T | (() => T),
): [T, React.Dispatch<React.SetStateAction<T>>] {
  const currentKey = storageKey(scope, key)
  const lastKeyRef = React.useRef(currentKey)
  const resolveInitial = () =>
    typeof initial === "function" ? (initial as () => T)() : initial

  const [value, setValue] = React.useState<T>(() =>
    readWorkspaceState(scope, key, resolveInitial()),
  )

  React.useEffect(() => {
    // scope / key 变化（例如切换章节）时先换快照，绝不能把上一章的筛选
    // 写到新章名下。切换当帧跳过写入，下一次渲染再持久化新值。
    if (lastKeyRef.current !== currentKey) {
      lastKeyRef.current = currentKey
      setValue(readWorkspaceState(scope, key, resolveInitial()))
      return
    }
    writeWorkspaceState(scope, key, value)
  }, [currentKey, key, scope, value])

  return [value, setValue]
}
