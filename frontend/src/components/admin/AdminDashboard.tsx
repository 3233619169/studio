import * as React from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
} from '@tanstack/react-table'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { ArrowUpDown, RefreshCw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { studioApi, studioData } from '@/api/studioClient'
import type { StudioTask, StudioTaskListResponse } from '@/types'

const STATUS_LABELS: Record<string, string> = {
  running: '进行中',
  done: '已完成',
  failed: '失败',
  cancelled: '已取消',
  pending: '排队中',
}

const BAR_COLORS: Record<string, string> = {
  running: 'var(--color-primary)',
  done: 'var(--color-chart-2)',
  failed: 'var(--color-destructive)',
  cancelled: 'var(--color-muted-foreground)',
  pending: 'var(--color-chart-3)',
}

function statusLabel(task: StudioTask) {
  return task.status_label || STATUS_LABELS[task.status] || task.status
}

export const AdminDashboard: React.FC = () => {
  const [sorting, setSorting] = React.useState<SortingState>([])
  const query = useQuery({
    queryKey: ['admin', 'tasks'],
    queryFn: () =>
      studioData<StudioTaskListResponse>(
        studioApi.GET('/api/tasks/list'),
        '任务台账读取失败',
      ),
    refetchInterval: 15_000,
  })

  const tasks = query.data?.tasks ?? []
  const chartData = React.useMemo(() => {
    const counts: Record<string, number> = {}
    for (const task of tasks) counts[task.status] = (counts[task.status] ?? 0) + 1
    return Object.entries(counts).map(([status, count]) => ({
      status: STATUS_LABELS[status] || status,
      key: status,
      count,
    }))
  }, [tasks])

  const columns = React.useMemo<ColumnDef<StudioTask>[]>(
    () => [
      {
        accessorKey: 'title',
        header: '任务',
        cell: (info) => (
          <div className="min-w-0">
            <p className="truncate font-medium">{String(info.getValue())}</p>
            <p className="text-muted-foreground truncate text-ui-micro">
              {info.row.original.detail || info.row.original.kind_label}
            </p>
          </div>
        ),
      },
      {
        accessorKey: 'status',
        header: '状态',
        cell: (info) => (
          <span className="text-ui-label">{statusLabel(info.row.original)}</span>
        ),
      },
      {
        accessorKey: 'progress',
        header: '进度',
        cell: (info) => {
          const value = info.getValue<number | null>()
          if (value == null) return <span className="text-muted-foreground">—</span>
          return <span className="tabular-nums">{Math.round(value * 100)}%</span>
        },
      },
      {
        accessorKey: 'elapsed',
        header: '耗时',
        cell: (info) => {
          const seconds = Number(info.getValue() || 0)
          return (
            <span className="tabular-nums">
              {seconds >= 60 ? `${Math.round(seconds / 60)} 分` : `${Math.round(seconds)} 秒`}
            </span>
          )
        },
      },
    ],
    [],
  )

  const table = useReactTable({
    data: tasks,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  })

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 p-6">
      <header className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-ui-title font-semibold">运行台账</h1>
          <p className="text-muted-foreground text-ui-label mt-1">
            后台任务实时状态；15 秒自动刷新。
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          <RefreshCw className="size-3.5" />
          刷新
        </Button>
      </header>

      {query.isError ? (
        <p className="text-destructive-strong text-ui-label">
          {(query.error as Error).message}
        </p>
      ) : null}

      <section className="rounded-xl border border-border/60 bg-card p-4 shadow-2xs">
        <h2 className="text-ui-label mb-3 font-medium">任务分布</h2>
        {chartData.length === 0 ? (
          <p className="text-muted-foreground text-ui-label py-8 text-center">暂无任务</p>
        ) : (
          <div className="h-56 w-full">
            {/* 高度给确定像素 + minWidth=0：父容器在首帧可能还没量到宽度，
                用百分比高宽会让 Recharts 报 width/height(-1) 的 0 宽高警告 */}
            <ResponsiveContainer width="100%" height={224} minWidth={0}>
              <BarChart data={chartData} margin={{ top: 4, right: 8, left: 0, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--color-border)" />
                <XAxis dataKey="status" tick={{ fontSize: 12 }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                <Tooltip />
                <Bar dataKey="count" radius={[4, 4, 0, 0]}>
                  {chartData.map((entry) => (
                    <Cell key={entry.key} fill={BAR_COLORS[entry.key] || 'var(--color-chart-1)'} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
      </section>

      <section className="overflow-hidden rounded-xl border border-border/60 bg-card shadow-2xs">
        <Table>
          <TableHeader>
            {table.getHeaderGroups().map((headerGroup) => (
              <TableRow key={headerGroup.id}>
                {headerGroup.headers.map((header) => (
                  <TableHead key={header.id}>
                    {header.isPlaceholder ? null : (
                      <button
                        type="button"
                        className="inline-flex items-center gap-1"
                        onClick={header.column.getToggleSortingHandler()}
                      >
                        {flexRender(header.column.columnDef.header, header.getContext())}
                        <ArrowUpDown className="size-3 opacity-60" />
                      </button>
                    )}
                  </TableHead>
                ))}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {table.getRowModel().rows.length === 0 ? (
              <TableRow>
                <TableCell colSpan={columns.length} className="text-muted-foreground py-8 text-center">
                  暂无任务
                </TableCell>
              </TableRow>
            ) : (
              table.getRowModel().rows.map((row) => (
                <TableRow key={row.id}>
                  {row.getVisibleCells().map((cell) => (
                    <TableCell key={cell.id}>
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </TableCell>
                  ))}
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </section>
    </div>
  )
}
