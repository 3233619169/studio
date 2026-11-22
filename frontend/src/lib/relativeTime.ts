/**
 * 相对时间标签（GitHub "updated N minutes ago" 口径）。
 *
 * 生成产物的新鲜度展示约定：列表/卡片上用相对时间（人脑只关心"多久之前"），
 * tooltip 里给绝对时间（精确到秒，供核对）。未来时间戳（时钟偏差）按"刚刚"处理。
 */

export function relativeTimeLabel(iso: string, nowMs?: number): string {
  const ts = Date.parse(iso)
  if (!Number.isFinite(ts)) return ""
  const now = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now()
  const diff = Math.max(0, now - ts)
  const minutes = Math.floor(diff / 60_000)
  if (minutes < 1) return "刚刚"
  if (minutes < 60) return `${minutes} 分钟前`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} 小时前`
  const days = Math.floor(hours / 24)
  if (days < 7) return `${days} 天前`
  const d = new Date(ts)
  return `${d.getMonth() + 1}月${d.getDate()}日`
}

/** tooltip 用的本地绝对时间；解析失败原样返回。 */
export function absoluteTimeLabel(iso: string): string {
  const ts = Date.parse(iso)
  if (!Number.isFinite(ts)) return iso
  const d = new Date(ts)
  const p = (n: number) => String(n).padStart(2, "0")
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}
