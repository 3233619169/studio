import * as React from "react"
import { Database, FileEdit, History, Info, Plus, Search, Trash2, X } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { DictionaryEntry, DictionaryItem } from "@/types"
import { DocumentHero, EmptyBlock, MetaItem, PanelCard, WellTextarea } from "./PromptSharedPrimitives"

export interface DictionaryEditorCanvasProps {
  dict: DictionaryItem
  editItems: Array<DictionaryEntry | string>
  jsonMode: boolean
  rawJson: string
  onRawJsonChange: (value: string) => void
  onAddRow: () => void
  onDeleteRow: (index: number) => void
  onUpdateMapping: (index: number, field: keyof DictionaryEntry, value: string) => void
  onUpdateWord: (index: number, value: string) => void
}

/**
 * 词典画布：文档头 + 词条内过滤（#dictionarySearch）+ 映射表 / 词汇表 / JSON 三态。
 *
 * 过滤只是视图裁剪：渲染行携带原始下标回传更新与删除，
 * `word_list` 一律按 idx 写回（不能用 indexOf 值查找，重复词条会改错行）。
 */
export function DictionaryEditorCanvas({
  dict,
  editItems,
  jsonMode,
  rawJson,
  onRawJsonChange,
  onAddRow,
  onDeleteRow,
  onUpdateMapping,
  onUpdateWord,
}: DictionaryEditorCanvasProps) {
  const [filter, setFilter] = React.useState("")
  const firstRowInputRef = React.useRef<HTMLInputElement | null>(null)
  const prevCountRef = React.useRef(editItems.length)

  // 「添加词条」头部插入后聚焦第一行第一个输入框
  React.useEffect(() => {
    if (editItems.length > prevCountRef.current) {
      firstRowInputRef.current?.focus()
    }
    prevCountRef.current = editItems.length
  }, [editItems.length])

  const query = filter.trim().toLowerCase()
  const visibleRows = React.useMemo(() => {
    const rows = editItems.map((item, index) => ({ item, index }))
    if (!query) return rows
    return rows.filter(({ item }) => {
      if (typeof item === "string") return item.toLowerCase().includes(query)
      return [item.source, item.target, item.note].some((v) => (v || "").toLowerCase().includes(query))
    })
  }, [editItems, query])

  const isMapping = dict.type === "mapping"

  const handleAdd = () => {
    // 新条目头部插入：若过滤态不清理，新行可能被过滤掉而「看似没加上」
    setFilter("")
    onAddRow()
  }

  const filterBar = (
    <div className="border-border bg-card flex items-center gap-2 border-b px-4 py-2">
      <div className="relative min-w-0 flex-1 max-w-sm">
        <Search className="text-subtle-foreground pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2" />
        <input
          id="dictionarySearch"
          type="search"
          placeholder="筛选 source / target / note..."
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          autoComplete="off"
          className="border-border-strong bg-secondary text-ui-label text-foreground placeholder:text-subtle-foreground h-8 w-full rounded-lg border pr-7 pl-8 outline-none focus:border-primary"
        />
        {filter ? (
          <button
            type="button"
            onClick={() => setFilter("")}
            aria-label="清空词条过滤"
            className="text-muted-foreground hover:text-foreground hover:bg-accent absolute top-1/2 right-1.5 flex size-5 -translate-y-1/2 cursor-pointer items-center justify-center rounded-md transition-colors"
          >
            <X className="size-3" />
          </button>
        ) : null}
      </div>
      <span className="text-ui-micro text-muted-foreground shrink-0 font-mono tabular-nums">
        {visibleRows.length}/{editItems.length} 条
      </span>
    </div>
  )

  const mappingTable = (
    <PanelCard
      icon={<Database className="size-4 text-primary" />}
      title="词条管理 · 替换映射表"
      description="原文命中即整词替换为替换目标；备注用于记录降敏口径与强规则。"
      meta={`${editItems.length} 条`}
      actions={
        <Button variant="outline" size="sm" onClick={handleAdd} className="text-ui-label">
          <Plus className="size-3" />
          添加词条
        </Button>
      }
      afterHeader={filterBar}
      bodyClassName="p-0"
    >
      {visibleRows.length > 0 ? (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-1/3 text-ui-label">原文 / 敏感词</TableHead>
              <TableHead className="w-1/3 text-ui-label">替换目标</TableHead>
              <TableHead className="text-ui-label">备注</TableHead>
              <TableHead className="w-14 text-center text-ui-label">操作</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {visibleRows.map(({ item, index }) => {
              const entry = (typeof item === "string" ? { source: item } : item) as DictionaryEntry
              return (
                <TableRow key={index}>
                  <TableCell className="p-1.5">
                    <input
                      value={entry.source || ""}
                      onChange={(e) => onUpdateMapping(index, "source", e.target.value)}
                      aria-label={`第 ${index + 1} 条映射原文`}
                      className="border-border-strong bg-secondary text-info-strong text-ui-label placeholder:text-subtle-foreground h-8 w-full rounded-lg border px-2.5 font-mono outline-none focus:border-primary"
                    />
                  </TableCell>
                  <TableCell className="p-1.5">
                    <input
                      value={entry.target || ""}
                      onChange={(e) => onUpdateMapping(index, "target", e.target.value)}
                      aria-label={`第 ${index + 1} 条映射替换目标`}
                      className="border-border-strong bg-secondary text-foreground text-ui-label placeholder:text-subtle-foreground h-8 w-full rounded-lg border px-2.5 font-mono outline-none focus:border-primary"
                    />
                  </TableCell>
                  <TableCell className="p-1.5">
                    <input
                      value={entry.note || ""}
                      onChange={(e) => onUpdateMapping(index, "note", e.target.value)}
                      aria-label={`第 ${index + 1} 条映射备注`}
                      className="border-border-strong bg-secondary text-body-ink text-ui-label placeholder:text-subtle-foreground h-8 w-full rounded-lg border px-2.5 outline-none focus:border-primary"
                    />
                  </TableCell>
                  <TableCell className="p-1.5 text-center">
                    <Button
                      variant="ghost"
                      size="icon-xs"
                      onClick={() => onDeleteRow(index)}
                      aria-label={`删除第 ${index + 1} 条映射`}
                      className="text-muted-foreground hover:text-destructive-strong"
                    >
                      <Trash2 className="size-3.5" />
                    </Button>
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      ) : (
        <EmptyBlock
          icon={<Database className="size-8 opacity-40" />}
          title={editItems.length === 0 ? "暂无映射词条" : "没有匹配当前过滤词的词条"}
          hint={editItems.length === 0 ? "点击右上角「添加词条」录入原词与替换词。" : "调整过滤关键词，或清空过滤查看全部词条。"}
        />
      )}
    </PanelCard>
  )

  const wordList = (
    <PanelCard
      icon={<FileEdit className="size-4 text-primary" />}
      title="词条管理 · 词汇白/黑名单"
      description="命中的词汇按词典用途拦截或替换；点击词条卡片右上角 × 删除。"
      meta={`${editItems.length} 条`}
      actions={
        <Button variant="outline" size="sm" onClick={handleAdd} className="text-ui-label">
          <Plus className="size-3" />
          添加词条
        </Button>
      }
      afterHeader={filterBar}
    >
      {visibleRows.length > 0 ? (
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
          {visibleRows.map(({ item, index }) => {
            const word = typeof item === "string" ? item : item.source
            return (
              <div
                key={index}
                className="border-border-strong bg-secondary group relative flex items-center rounded-[10px] border p-2 pr-7"
              >
                <input
                  value={word}
                  onChange={(e) => onUpdateWord(index, e.target.value)}
                  aria-label={`第 ${index + 1} 条词条`}
                  className="text-ui-body text-body-ink w-full bg-transparent font-mono outline-none"
                />
                <button
                  type="button"
                  onClick={() => onDeleteRow(index)}
                  aria-label={`删除第 ${index + 1} 条词条`}
                  className="text-muted-foreground hover:bg-destructive/10 hover:text-destructive-strong absolute top-1.5 right-1.5 flex size-6 cursor-pointer items-center justify-center rounded-md transition-colors"
                >
                  <X className="size-3.5" />
                </button>
              </div>
            )
          })}
        </div>
      ) : (
        <EmptyBlock
          icon={<FileEdit className="size-8 opacity-40" />}
          title={editItems.length === 0 ? "暂无词条" : "没有匹配当前过滤词的词条"}
          hint={editItems.length === 0 ? "点击右上角「添加词条」录入需要拦截或放行的词汇。" : "调整过滤关键词，或清空过滤查看全部词条。"}
        />
      )}
    </PanelCard>
  )

  return (
    <div className="flex w-full flex-col gap-5">
      <DocumentHero
        kicker={
          <>
            <Badge variant="secondary" size="sm" className="shrink-0">
              {dict.type === "mapping" ? "映射表" : "词汇表"}
            </Badge>
            <span className="text-ui-micro text-muted-foreground font-mono">{dict.id}</span>
            <Badge variant={dict.is_override ? "info" : "outline"} size="sm" className="shrink-0">
              {dict.is_override ? "剧目级已覆写" : "出厂标准词典"}
            </Badge>
          </>
        }
        title={dict.name}
        description={dict.description || undefined}
        meta={
          <>
            <MetaItem
              icon={<Database className="size-3.5 text-muted-foreground" />}
              label="词典类型"
              value={isMapping ? "键值替换映射表" : "单项词汇白/黑名单"}
            />
            <MetaItem
              icon={<FileEdit className="size-3.5 text-muted-foreground" />}
              label="词条总数"
              value={`${editItems.length} 条`}
            />
            {dict.updated_at ? (
              <MetaItem
                icon={<History className="size-3.5 text-muted-foreground" />}
                label="更新时间"
                value={dict.updated_at}
              />
            ) : null}
          </>
        }
      />

      <div className="border-info/30 bg-info/10 text-info-strong text-ui-label flex items-start gap-2 rounded-xl border px-4 py-3 leading-relaxed">
        <Info className="mt-0.5 size-3.5 shrink-0" />
        <span>
          词典在提示词编译完成后、模型请求发出前执行后置替换。右侧「规则即时试套」使用当前未保存草稿进行 Dry-Run。
        </span>
      </div>

      {jsonMode ? (
        <PanelCard
          icon={<FileEdit className="size-4 text-primary" />}
          title="原始 JSON 数据"
          meta={`${rawJson.length} 字符`}
          description="直接编辑词条数组；点击顶栏「RAW JSON」切回表格时会先校验 JSON 语法。"
        >
          <WellTextarea
            value={rawJson}
            onChange={(e) => onRawJsonChange(e.target.value)}
            className="min-h-[320px]"
            spellCheck={false}
          />
        </PanelCard>
      ) : isMapping ? (
        mappingTable
      ) : (
        wordList
      )}
    </div>
  )
}
