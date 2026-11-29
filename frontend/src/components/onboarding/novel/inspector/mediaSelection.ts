import type { MediaRole } from "@/api/actions"
import type { AssetMediaIndex, AssetMediaItemResponse } from "@/types"

/** 检查器媒体条目：兼容旧快照缺 is_hero 的情况（undefined 视为 false）。 */
export type MediaEntryWithHero = AssetMediaItemResponse & { is_hero?: boolean }

/** 检查器视口主条目：hero 优先 → 最新 approved → 最新可用，绝不盲取最后一条损坏/已驳回条目。 */
export function selectActiveMediaEntry(
  entries: readonly AssetMediaItemResponse[],
  preferHero: boolean,
): MediaEntryWithHero | undefined {
  if (preferHero) {
    for (let index = entries.length - 1; index >= 0; index -= 1) {
      const entry = entries[index]
      if (entry.is_hero === true && entry.integrity === "ok" && entry.status !== "rejected") return entry
    }
  }
  for (let index = entries.length - 1; index >= 0; index -= 1) {
    const entry = entries[index]
    if (entry.status === "approved" && entry.integrity === "ok") return entry
  }
  for (let index = entries.length - 1; index >= 0; index -= 1) {
    const entry = entries[index]
    if (entry.status !== "rejected" && entry.integrity === "ok") return entry
  }
  return undefined
}

/** 参考图只取可用文件，优先级：approved hero → approved → 非 rejected（倒序最新优先）。 */
export function selectReferenceEntry(
  entries: readonly AssetMediaItemResponse[],
): MediaEntryWithHero | undefined {
  const usable = entries.filter((entry) => entry.integrity === "ok" && Boolean(entry.file))
  const priorities: Array<(entry: MediaEntryWithHero) => boolean> = [
    (entry) => entry.status === "approved" && entry.is_hero === true,
    (entry) => entry.status === "approved",
    (entry) => entry.status !== "rejected",
  ]
  for (const matches of priorities) {
    for (let index = usable.length - 1; index >= 0; index -= 1) {
      if (matches(usable[index])) return usable[index]
    }
  }
  return undefined
}

/** 槽位缩略图展示：该角色条目列表的最后一条（无条目返回 undefined 渲染线框）。 */
export function latestEntryOf(
  entries: readonly AssetMediaItemResponse[],
): MediaEntryWithHero | undefined {
  return entries.length > 0 ? entries[entries.length - 1] : undefined
}

/** 「版本与引用」版本栈：活跃视角全集的全部历史条目，时间/版本号倒序。 */
export function collectVersionEntries(
  roleMap: AssetMediaIndex[string],
  roles: readonly MediaRole[],
): Array<{ role: MediaRole; entry: MediaEntryWithHero }> {
  const items: Array<{ role: MediaRole; entry: MediaEntryWithHero }> = []
  for (const role of roles) {
    for (const entry of roleMap[role] ?? []) {
      if (!entry.file) continue
      items.push({ role, entry: entry as MediaEntryWithHero })
    }
  }
  return items.sort(
    (a, b) =>
      (b.entry.created_at ?? "").localeCompare(a.entry.created_at ?? "") ||
      b.entry.version - a.entry.version,
  )
}