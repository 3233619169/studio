import * as React from "react"

import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion"
import { Alert, AlertTitle } from "@/components/ui/alert"
import { cn } from "@/lib/utils"

export type StageAlertLevel = "E1" | "E2" | "E3"

export interface StageAlertDetail {
  code?: string
  message: string
  hint?: string
}

export interface StageAlertItem {
  level: StageAlertLevel
  code: string
  summary: string
  details?: StageAlertDetail[]
  action?: React.ReactNode
  /**
   * 覆盖该等级的默认语义色。等级仍然决定 role（E1=alert，E2/E3=status），
   * 这里只允许 Alert 已有的语义变体，避免业务页为了一个色差去写色阶类。
   */
  variant?: "default" | "destructive" | "success" | "info"
}

interface StageAlertStackProps {
  items: StageAlertItem[]
  /** 同时可见的横幅条数上限，超出只显示“还有 N 条” */
  maxVisible?: number
}

/** 固定等级顺序：阻断 > 警告 > 信息 */
const LEVEL_RANK: Record<StageAlertLevel, number> = { E1: 0, E2: 1, E3: 2 }

/** 只有 E1 是打断式告警；E2/E3 用 status，避免读屏抢断当前朗读。
 *  设计系统跟随 shadcn 官方只留 default / destructive：E2「警告」并入 destructive，
 *  不再单设琥珀档；E2 与 E1 的差别由 role 与「出现 E1 时只显示 E1」的收敛规则表达。 */
const LEVEL_VARIANT = {
  E1: "destructive",
  E2: "destructive",
  E3: "default",
} as const satisfies Record<StageAlertLevel, "destructive" | "default">

/**
 * 阶段内错误/提示的唯一出口。
 * 业务页不再自己拼 Alert：排序、去重、折叠和 role 都由这里统一保证。
 */
export function StageAlertStack({ items, maxVisible = 2 }: StageAlertStackProps) {
  if (items.length === 0) return null

  // 先按等级排序再去重，保证同一 code 保留等级最高的一条
  const sorted = [...items].sort((a, b) => LEVEL_RANK[a.level] - LEVEL_RANK[b.level])
  const seen = new Set<string>()
  const unique = sorted.filter((item) => {
    if (seen.has(item.code)) return false
    seen.add(item.code)
    return true
  })

  // 5.6：一旦出现 E1 阻断，视觉上只展示 E1，不再叠加 E2/E3
  const blocking = unique.filter((item) => item.level === "E1")
  const pool = blocking.length > 0 ? blocking : unique
  const visible = pool.slice(0, Math.max(0, maxVisible))
  // 被抑制项（E1 分支下的全部非 E1 + 超出 maxVisible 的项）必须保留入口，不能静默丢弃
  const suppressed = unique.filter((item) => !visible.includes(item))

  return (
    <div className="flex flex-col gap-2">
      {visible.map((item) => {
        const details = item.details ?? []
        const hasDetails = details.length > 0
        return (
          <Alert
            key={item.code}
            variant={item.variant ?? LEVEL_VARIANT[item.level]}
            // E1 打断读屏；E2/E3 只播报状态（Alert 的 role 在 {...props} 之前，可安全覆盖）
            role={item.level === "E1" ? "alert" : "status"}
            className={cn(
              "px-3 py-2.5",
              item.level === "E3" && "border-border bg-muted/30 text-muted-foreground",
            )}
          >
            <div className="col-start-2 flex min-w-0 items-center gap-2">
              <AlertTitle
                className="col-start-auto min-w-0 flex-1 truncate text-ui-body font-medium"
                title={item.summary}
              >
                {item.summary}
              </AlertTitle>
              {item.action ? (
                <div className="flex shrink-0 items-center gap-1">{item.action}</div>
              ) : null}
            </div>

            {hasDetails ? (
              <Accordion type="single" collapsible className="col-start-2 min-w-0">
                <AccordionItem value="details" className="border-0">
                  <AccordionTrigger className="py-1 text-ui-label font-normal hover:no-underline">
                    {/* ml-auto 把入口推到行尾，与右侧动作按钮同一视觉列 */}
                    <span className="ml-auto">查看全部 ({details.length})</span>
                  </AccordionTrigger>
                  <AccordionContent className="pb-1">
                    <div className="max-h-40 overflow-y-auto pr-1 font-mono text-ui-label">
                      <ul className="flex flex-col gap-1">
                        {details.map((detail, index) => (
                          <li
                            key={`${detail.code ?? "detail"}-${index}`}
                            className="flex min-w-0 gap-2 leading-relaxed"
                          >
                            {detail.code ? (
                              <span className="shrink-0 opacity-80">{detail.code}</span>
                            ) : null}
                            <span className="min-w-0">
                              {detail.message}
                              {detail.hint ? (
                                <span className="opacity-70"> · {detail.hint}</span>
                              ) : null}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  </AccordionContent>
                </AccordionItem>
              </Accordion>
            ) : null}
          </Alert>
        )
      })}

      {suppressed.length > 0 ? (
        // 被抑制项不再用 Alert 渲染，避免与上方横幅产生同权重视觉叠加
        <Accordion type="single" collapsible className="min-w-0">
          <AccordionItem value="suppressed" className="border-0">
            <AccordionTrigger className="py-1 text-ui-label font-normal text-muted-foreground hover:no-underline">
              <span className="ml-auto">还有 {suppressed.length} 条提示</span>
            </AccordionTrigger>
            <AccordionContent className="pb-1">
              <ul className="max-h-40 flex flex-col gap-1.5 overflow-y-auto text-ui-label text-muted-foreground">
                {suppressed.map((item) => {
                  const details = item.details ?? []
                  return (
                    <li key={`suppressed-${item.code}`} className="min-w-0">
                      <span className="font-mono">[{item.level}]</span> {item.summary}
                      {details.length > 0 ? (
                        <ul className="mt-0.5 flex flex-col gap-0.5 pl-4 font-mono opacity-80">
                          {details.map((detail, index) => (
                            <li key={`${detail.code ?? "detail"}-${index}`} className="min-w-0 break-words">
                              {detail.code ? <>{detail.code} · </> : null}
                              {detail.message}
                              {detail.hint ? <> · {detail.hint}</> : null}
                            </li>
                          ))}
                        </ul>
                      ) : null}
                    </li>
                  )
                })}
              </ul>
            </AccordionContent>
          </AccordionItem>
        </Accordion>
      ) : null}
    </div>
  )
}