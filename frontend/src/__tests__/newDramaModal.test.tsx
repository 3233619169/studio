// @vitest-environment jsdom
import * as React from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { NewDramaModal } from '@/components/modals/NewDramaModal'
import { api } from '@/api/actions'

describe('NewDramaModal（React Hook Form + Zod）', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('空名称被 Zod 拦下，不发请求', async () => {
    const create = vi.spyOn(api, 'createDrama')
    render(<NewDramaModal open onOpenChange={() => {}} onSuccess={() => {}} />)
    const user = userEvent.setup({ pointerEventsCheck: 0 })
    await user.click(screen.getByRole('button', { name: '创建剧目' }))
    expect(await screen.findByText('请输入剧目名称')).toBeTruthy()
    expect(create).not.toHaveBeenCalled()
  })

  it('去空格后提交，成功回调拿到剧目路径', async () => {
    const create = vi.spyOn(api, 'createDrama').mockResolvedValue({
      ok: true,
      active_path: 'projects/demo',
      message: '',
    } as never)
    const onSuccess = vi.fn()
    render(<NewDramaModal open onOpenChange={() => {}} onSuccess={onSuccess} />)
    const input = screen.getByLabelText(/剧目名称/) as HTMLInputElement
    const user = userEvent.setup({ pointerEventsCheck: 0 })
    input.focus()
    fireEvent.input(input, { target: { value: '万道天尊' } })
    expect(input.value).toContain('万道天尊')
    fireEvent.click(screen.getByRole('button', { name: '创建剧目' }))
    await waitFor(() => expect(create).toHaveBeenCalledWith({ name: '万道天尊', novel_text: '' }))
    expect(onSuccess).toHaveBeenCalledWith('projects/demo')
  })

  it('选择小说后一次完成创建、上传与切章', async () => {
    vi.spyOn(api, 'createDrama').mockResolvedValue({ ok: true, path: 'projects/demo' } as never)
    const upload = vi.spyOn(api, 'uploadNovel').mockResolvedValue({ ok: true, text: '第一章 起点' } as never)
    const parse = vi.spyOn(api, 'parseChapters').mockResolvedValue({ ok: true, chapters_count: 1 } as never)
    const onSuccess = vi.fn()
    render(<NewDramaModal open onOpenChange={() => {}} onSuccess={onSuccess} />)
    fireEvent.input(screen.getByLabelText(/剧目名称/), { target: { value: '万道天尊' } })
    const file = new File(['第一章 起点'], 'demo.txt', { type: 'text/plain' })
    fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: '创建剧目' }))
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('projects/demo'))
    expect(upload).toHaveBeenCalledWith(file, 'projects/demo', 'replace')
    expect(parse).toHaveBeenCalledWith('第一章 起点', 'projects/demo')
  })
})
