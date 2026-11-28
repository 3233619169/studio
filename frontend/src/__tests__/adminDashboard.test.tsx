// @vitest-environment jsdom
import * as React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AdminDashboard } from '@/components/admin/AdminDashboard'
import { studioApi } from '@/api/studioClient'

function renderDashboard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <AdminDashboard />
    </QueryClientProvider>,
  )
}

describe('AdminDashboard（TanStack Table + Recharts）', () => {
  beforeEach(() => vi.restoreAllMocks())

  it('渲染任务表并按状态分组', async () => {
    vi.spyOn(studioApi, 'GET').mockResolvedValue({
      data: {
        ok: true,
        running: 1,
        counts: { running: 1, done: 1 },
        server_time: 1,
        tasks: [
          {
            id: 't1', kind: 'llm', kind_label: '大模型', title: '写第 1 章',
            detail: '分镜', model: 'm', status: 'running', status_label: '进行中',
            progress: 0.4, done: 2, total: 5, note: '', error: '', elapsed: 12,
            started_at: 0, updated_at: 0, finished_at: null, meta: {},
          },
          {
            id: 't2', kind: 'image', kind_label: '生图', title: '资产母图',
            detail: '资产', model: 'm', status: 'done', status_label: '已完成',
            progress: 1, done: 1, total: 1, note: '', error: '', elapsed: 65,
            started_at: 0, updated_at: 0, finished_at: 1, meta: {},
          },
        ],
      } as never,
      response: new Response('{}', { status: 200 }),
    } as never)

    renderDashboard()
    expect(await screen.findByText('写第 1 章')).toBeTruthy()
    expect(screen.getByText('资产母图')).toBeTruthy()
    expect(screen.getByText('40%')).toBeTruthy()
    expect(screen.getByText('1 分')).toBeTruthy()
  })
})
