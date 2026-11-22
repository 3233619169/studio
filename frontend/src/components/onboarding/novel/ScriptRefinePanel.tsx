import * as React from "react"
import { AlertTriangle, Check, Play, RefreshCw } from "lucide-react"

import {
  Reasoning,
  ReasoningContent,
  ReasoningTrigger,
} from "@/components/ai-elements/reasoning"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import { Spinner } from "@/components/ui/spinner"
import { Textarea } from "@/components/ui/textarea"
import { refinementLabel, type RefineStreamState } from "@/lib/scriptRefine"
import type { ScriptRefineLog } from "@/types"

export interface ScriptRefinePanelProps {
  ep: number
  /** GET /api/script/refine-log 的只读投影；null = 还没读到（或这一集没改过） */
  log: ScriptRefineLog | null
  loading: boolean
  error: string
  notice: string
  stream: RefineStreamState
  running: boolean
  /** 用户手填的修改意见（一行一条） */
  notes: string
  noteItems: string[]
  onNotesChange: (value: string) => void
  /** 页面的大模型互斥被别的生成占着：这里发不出去，只把状态条原样上屏 */
  llmBusy: boolean
  llmStatusText?: string
  onStartRefine: () => void
  onCancel: () => void
  onRefresh: () => void
}

/** 运行中的过程输出：思考走官方 Reasoning，preview/progress 各一段一句话进度 */
function RunningBlock({
  stream,
  label,
  onCancel,
}: {
  stream: RefineStreamState
  label: string
  onCancel: () => void
}) {
  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-lg border bg-muted/20 px-2.5 py-2">
      <div className="flex min-w-0 items-center gap-2">
        <Spinner className="size-3.5" />
        <span className="text-ui-label min-w-0 flex-1 truncate">{label}</span>
        <Button size="xs" variant="outline" onClick={onCancel}>
          停止
        </Button>
      </div>
      {stream.thinking ? (
        // RunningBlock 仅在 running 时挂载，isStreaming 恒为真与挂载条件等价；
        // 结束后整个块卸载，完成态文案（思考完成 · Ns）由挂载期外的画布场景展示
        <Reasoning className="min-w-0" isStreaming>
          <ReasoningTrigger />
          <ReasoningContent>{stream.thinking}</ReasoningContent>
        </Reasoning>
      ) : null}
      {stream.previews.length > 0 ? (
        <ul className="flex min-w-0 flex-col gap-0.5">
          {stream.previews.map((item, index) => (
            <li key={index} className="text-ui-label text-muted-foreground min-w-0 break-words">
              {item}
            </li>
          ))}
        </ul>
      ) : null}
      {stream.notes.length > 0 ? (
        <ul className="flex min-w-0 flex-col gap-0.5">
          {stream.notes.map((item, index) => (
            <li key={index} className="text-ui-label text-muted-foreground min-w-0 break-words">
              {item}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}

/** 一条精修记录：用户的意见原文 + 模型对每条意见的回话 */
function RefinementEntry({ log }: { log: ScriptRefineLog }) {
  const entries = log.refinements
  if (entries.length === 0) return null
  const latest = entries[entries.length - 1]
  const earlier = entries.slice(0, -1).reverse()
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div className="flex min-w-0 items-center gap-2">
        <span className="text-ui-label min-w-0 flex-1 truncate font-medium">
          {refinementLabel(latest)}
        </span>
        {log.stale ? (
          <Badge variant="destructive" size="sm" className="shrink-0">
            剧本已变，这条记录已失效
          </Badge>
        ) : null}
      </div>
      {latest.notes.length > 0 ? (
        <div className="flex min-w-0 flex-col gap-1">
          <span className="text-2xs text-muted-foreground">你的意见</span>
          <ul className="flex min-w-0 flex-col gap-0.5">
            {latest.notes.map((item, index) => (
              <li key={index} className="text-ui-label min-w-0 break-words">
                {`${index + 1}. ${item}`}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {latest.revision_notes.length > 0 ? (
        <div className="flex min-w-0 flex-col gap-1">
          <span className="text-2xs text-muted-foreground">模型的回话</span>
          <ul className="flex min-w-0 flex-col gap-0.5">
            {latest.revision_notes.map((item, index) => (
              <li key={index} className="text-ui-label text-muted-foreground min-w-0 break-words">
                {item}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {earlier.length > 0 ? (
        <div className="flex min-w-0 flex-col gap-1">
          <Separator />
          <span className="text-2xs text-muted-foreground">{`此前还改过 ${earlier.length} 次`}</span>
          <ul className="flex min-w-0 flex-col gap-0.5">
            {earlier.map((item, index) => (
              <li key={index} className="text-ui-label text-muted-foreground min-w-0 break-words">
                {refinementLabel(item)}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  )
}

/**
 * 「按我的意见改一版」面板：没有分数、等级或推荐动作，只有用户自己的修改意见。
 *
 * 三件事按顺序排：写意见 → 跑一次（过程输出可停止）→ 看模型对每条意见的回话。
 * 后端是唯一门禁（意见非空、剧本存在、意见不过长），前端只把不可用的按钮禁掉，
 * 不自己另算一套准入条件。
 */
export function ScriptRefinePanel({
  ep,
  log,
  loading,
  error,
  notice,
  stream,
  running,
  notes,
  noteItems,
  onNotesChange,
  llmBusy,
  llmStatusText = "",
  onStartRefine,
  onCancel,
  onRefresh,
}: ScriptRefinePanelProps) {
  const busy = running || llmBusy
  return (
    <div className="flex min-w-0 flex-col gap-3 px-4 py-3">
      <div className="flex min-w-0 items-center gap-2">
        <p className="text-ui-body min-w-0 flex-1">
          {`第 ${ep} 集 · 读完正文，把要改的写在下面`}
        </p>
        <Button size="xs" variant="ghost" onClick={onRefresh} disabled={loading}>
          <RefreshCw className="size-3.5" />
          刷新
        </Button>
      </div>

      <p className="text-ui-label min-w-0 break-words text-muted-foreground">
        一行一条意见，写清楚哪一场、要改成什么样。模型只按这些意见改：没点名的场次与台词
        逐字保留；意见与原著冲突时以原著为准，它会在回话里说明为什么没改。一次只出一个新版本，
        新版本会作废这一集已生成的逐镜稿、分镜模型与提示词。
      </p>

      <Textarea
        className="min-h-[132px] w-full resize-y bg-background p-3 text-ui-label leading-relaxed shadow-2xs"
        value={notes}
        rows={5}
        disabled={running}
        onChange={(event) => onNotesChange(event.target.value)}
        placeholder={"例：\n第 2 场对手扣住证据的动机没立住，补一句他自己的利益\n集尾钩子换成下一集的第一个动作"}
        aria-label="修改意见"
      />

      <div className="flex min-w-0 items-center gap-2">
        <span className="text-2xs min-w-0 flex-1 tabular-nums text-muted-foreground">
          {noteItems.length > 0 ? `${noteItems.length} 条意见` : "还没有意见"}
        </span>
        {running ? (
          <Button size="sm" variant="outline" onClick={onCancel}>
            停止
          </Button>
        ) : (
          <Button
            size="sm"
            onClick={onStartRefine}
            disabled={busy || noteItems.length === 0}
          >
            <Play className="size-3.5" />
            按我的意见改一版
          </Button>
        )}
      </div>

      {llmBusy && !running && llmStatusText ? (
        <p className="text-ui-label min-w-0 break-words text-muted-foreground">{llmStatusText}</p>
      ) : null}

      {running ? (
        <RunningBlock
          stream={stream}
          label="正在按你的意见改这一集…"
          onCancel={onCancel}
        />
      ) : null}

      {notice ? (
        <p className="text-ui-label flex min-w-0 items-start gap-1.5 break-words text-success">
          <Check className="mt-0.5 size-3.5 shrink-0" />
          {notice}
        </p>
      ) : null}

      {error || stream.error ? (
        <div className="flex min-w-0 flex-col gap-1">
          <p className="text-ui-label flex min-w-0 items-start gap-1.5 break-words text-destructive">
            <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
            {error || stream.error}
          </p>
          {stream.issues.length > 0 ? (
            <ul className="flex min-w-0 flex-col gap-0.5 pl-5">
              {stream.issues.map((item, index) => (
                <li key={index} className="text-ui-label text-muted-foreground min-w-0 break-words">
                  {item}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      {log && log.refinements.length > 0 ? (
        <>
          <Separator />
          <RefinementEntry log={log} />
        </>
      ) : null}
    </div>
  )
}
