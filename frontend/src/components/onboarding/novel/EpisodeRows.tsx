import { segmentsFor, type FlowEpisodePreview, type StyleNumbers } from "@/lib/novelFlow"
import { cn } from "@/lib/utils"

interface EpisodeGroup {
  key: string
  /** 该组的来源章节；null 表示后端没给来源章节 */
  chapter: number | null
  episodes: FlowEpisodePreview[]
}

/**
 * 按来源章节分组：只有章节变化时才出现一次组标题，
 * 不再让每一行都重复「来自第 1 章」。后端没给章节时组标题留空。
 */
function groupByChapter(episodes: readonly FlowEpisodePreview[]): EpisodeGroup[] {
  const groups: EpisodeGroup[] = []
  for (const episode of episodes) {
    const chapter = episode.chapters.length > 0 ? episode.chapters[0] : null
    const last = groups[groups.length - 1]
    if (last && last.chapter === chapter) {
      last.episodes.push(episode)
      continue
    }
    groups.push({
      key: `${chapter ?? "none"}-${episode.ep}`,
      chapter,
      episodes: [episode],
    })
  }
  return groups
}

/**
 * 单集原料区间的异常判定（C-CHARS-BASIS@1，与后端容量报告同口径）：
 * 原料低于该集原料下限（chars_floor）为 warn，超出上限（chars_ceiling）为 danger。
 * floor / ceiling 缺失（含后端算不出而回 0 的情况）时不做异常判定，原料行保持中性。
 */
function charsFlagOf(
  chars: number,
  floor: number | null,
  ceiling: number | null,
): "under" | "over" | null {
  if (floor !== null && chars < floor) return "under"
  if (ceiling !== null && chars > ceiling) return "over"
  return null
}

/** 原料行只认后端事实值：缺失/非数/负数不渲染，不虚构数字（0 字是后端口径下的合法事实，照常渲染） */
function validCharsOf(chars: number | null | undefined): number | null {
  return typeof chars === "number" && Number.isFinite(chars) && chars >= 0 ? chars : null
}

/** 对照区间只认正数：0（后端算不出）与缺失同义，都不渲染对照区间（C-CHARS-BASIS@1） */
function validBoundOf(bound: number | null | undefined): number | null {
  return typeof bound === "number" && Number.isFinite(bound) && bound > 0 ? bound : null
}

/** 「目标 90 秒 · 5 段」；缺哪个就不写哪个，绝不补数字（原料对照另起「本集原料约 N 字」行） */
function metaTextOf(episode: FlowEpisodePreview, numbers: StyleNumbers | null): string {
  const segments =
    episode.segments ?? segmentsFor(episode.seconds ?? episode.targetSeconds, numbers)
  const parts: string[] = []
  if (episode.targetSeconds !== null) parts.push(`目标 ${Math.round(episode.targetSeconds)} 秒`)
  if (segments !== null) parts.push(`${segments} 段`)
  return parts.join(" · ")
}

export interface EpisodeRowsProps {
  episodes: readonly FlowEpisodePreview[]
  /** 段数估算口径；为 null 时不显示段数 */
  numbers: StyleNumbers | null
}

export function EpisodeRows({ episodes, numbers }: EpisodeRowsProps) {
  const groups = groupByChapter(episodes)

  return (
    <div className="min-w-0">
      {groups.map((group, index) => (
        <div key={group.key} className={cn("min-w-0", index > 0 && "mt-3")}>
          {group.chapter !== null ? (
            <div className="flex items-center gap-2 pb-1.5">
              <p className="text-ui-label min-w-0 truncate font-medium text-muted-foreground">
                {`第 ${group.chapter} 章`}
              </p>
            </div>
          ) : null}

          <ul className="flex min-w-0 flex-col gap-1">
            {group.episodes.map((episode) => {
              const meta = metaTextOf(episode, numbers)
              // 原料值与目标值分列：原料行只认后端 chars（C-CHARS-BASIS@1），后端没给就不渲染，不虚构数字
              const chars = validCharsOf(episode.chars)
              const flag =
                chars !== null
                  ? charsFlagOf(
                      chars,
                      validBoundOf(episode.charsFloor),
                      validBoundOf(episode.charsCeiling),
                    )
                  : null

              return (
                <li
                  key={episode.ep}
                  className="border-border/70 hover:bg-muted/40 flex min-w-0 items-start gap-3 border-b px-2 py-2.5 transition-colors duration-150"
                >
                  <span className="sr-only">{`第 ${episode.ep} 集`}</span>
                  <span
                    aria-hidden
                    className="bg-muted text-foreground text-ui-label mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full font-medium tabular-nums"
                  >
                    {episode.ep}
                  </span>

                  <div className="flex min-w-0 flex-1 items-baseline justify-between gap-3">
                    {episode.title ? (
                      <p className="text-ui-body min-w-0 font-medium break-words">
                        {episode.title}
                      </p>
                    ) : null}

                    {/* 原料区分两层（C-CHARS-BASIS@1）：目标时长是计划意图，原料字数是分集事实 */}
                    <div className="flex shrink-0 flex-col items-end gap-0.5 text-right">
                      {meta ? <p className="text-ui-label text-muted-foreground">{meta}</p> : null}
                      {chars !== null ? (
                        <p className="text-ui-label flex items-center justify-end gap-1.5 text-muted-foreground">
                          <span
                            className={cn(
                              flag === "under" && "font-medium text-destructive-strong",
                              flag === "over" && "font-medium text-destructive",
                            )}
                          >
                            {`本集原料约 ${chars} 字`}
                          </span>
                          {flag === "under" ? (
                            <span className="rounded bg-destructive/15 px-1.5 py-0.5 text-ui-label font-medium text-destructive">
                              低于下限
                            </span>
                          ) : null}
                          {flag === "over" ? (
                            <span className="bg-destructive/15 text-destructive rounded px-1.5 py-0.5 text-ui-label font-medium">
                              超出上限
                            </span>
                          ) : null}
                        </p>
                      ) : null}
                    </div>
                  </div>
                </li>
              )
            })}
          </ul>
        </div>
      ))}
    </div>
  )
}
