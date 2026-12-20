import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useAgentRun } from './useAgentRun'
import { RUN } from '../test/fixtures'
import type { StreamRunOptions } from '../api'
import type { RunEvent, RunResponse } from '../types'

const api = vi.hoisted(() => ({
  getRun: vi.fn(), cancelRun: vi.fn(), approveRun: vi.fn(), retryRun: vi.fn(), streamRun: vi.fn(),
}))
vi.mock('../api', () => api)

const ts = '2026-01-05T09:00:00Z'
const node = (seq: number, n: string, status: 'started' | 'finished'): RunEvent => ({ seq, ts, type: 'node', node: n, status })

let options: StreamRunOptions | null
beforeEach(() => {
  vi.clearAllMocks()
  options = null
  const response: RunResponse = { status: 'processing', run: RUN, plan: null }
  api.getRun.mockResolvedValue({ data: response })
  api.streamRun.mockImplementation((_id: string, opts: StreamRunOptions) => { options = opts; return new Promise(() => {}) })
  api.cancelRun.mockResolvedValue({ data: { status: 'cancelled' } })
})

describe('useAgentRun', () => {
  it('loads the run, connects while processing, and dedupes events by seq', async () => {
    const { result } = renderHook(() => useAgentRun('m1'))
    await waitFor(() => expect(options).not.toBeNull())
    expect(api.getRun).toHaveBeenCalledWith('m1')
    expect(api.streamRun).toHaveBeenCalledWith('m1', expect.objectContaining({ after: 0 }))

    act(() => {
      for (const e of [node(1, 'guard', 'started'), node(2, 'guard', 'finished'), node(2, 'guard', 'finished'), node(1, 'guard', 'started'), node(3, 'extract', 'started')]) options?.onEvent(e)
    })
    expect(result.current.view.events.map(e => e.seq)).toEqual([1, 2, 3])
    expect(result.current.view.lastSeq).toBe(3)
    expect(result.current.view.nodes.guard.status).toBe('done')
    expect(result.current.view.nodes.extract.status).toBe('running')
  })

  it('resumes from the last seq when it reconnects', async () => {
    const { result } = renderHook(() => useAgentRun('m1'))
    await waitFor(() => expect(options).not.toBeNull())
    act(() => { options?.onEvent(node(1, 'guard', 'started')); options?.onEvent(node(2, 'guard', 'finished')) })
    await waitFor(() => expect(result.current.view.lastSeq).toBe(2))
    // The server closes the stream, but the run is still going: the hook asks for events after seq 2
    api.streamRun.mockClear()
    await act(async () => { options?.onClose?.() })
    await waitFor(() => expect(api.streamRun).toHaveBeenCalledWith('m1', expect.objectContaining({ after: 2 })), { timeout: 3000 })
  })

  it('calls onChange and stops streaming when the run reaches the approval gate', async () => {
    const onChange = vi.fn()
    const { result } = renderHook(() => useAgentRun('m1', { onChange }))
    await waitFor(() => expect(options).not.toBeNull())
    api.getRun.mockResolvedValue({ data: { status: 'awaiting_approval', run: { ...RUN, status: 'awaiting_approval' }, plan: { actions: [] } } })
    await act(async () => { options?.onClose?.() })
    await waitFor(() => expect(result.current.status).toBe('awaiting_approval'))
    expect(onChange).toHaveBeenCalledOnce()
  })

  it('stop aborts the stream and cancels the run', async () => {
    const { result } = renderHook(() => useAgentRun('m1'))
    await waitFor(() => expect(options).not.toBeNull())
    const signal = options?.signal
    api.getRun.mockResolvedValue({ data: { status: 'cancelled', run: { ...RUN, status: 'cancelled' }, plan: null } })
    await act(async () => { await result.current.stop() })
    expect(signal?.aborted).toBe(true)
    expect(api.cancelRun).toHaveBeenCalledWith('m1')
    expect(result.current.status).toBe('cancelled')
  })

  it('treats a 409 from stop as the run having already ended: no error, the run is refreshed instead', async () => {
    const onChange = vi.fn()
    const { result } = renderHook(() => useAgentRun('m1', { onChange }))
    await waitFor(() => expect(options).not.toBeNull())
    api.cancelRun.mockRejectedValue(Object.assign(new Error('conflict'), { isAxiosError: true, response: { status: 409, data: { detail: 'The run is completed' } } }))
    api.getRun.mockResolvedValue({ data: { status: 'completed', run: { ...RUN, status: 'completed' }, plan: null } })
    await act(async () => { await result.current.stop() })              // does not throw
    expect(result.current.status).toBe('completed')
    expect(onChange).toHaveBeenCalled()
    expect(result.current.busy).toBe(false)
  })

  it('reconnects the stream when a 409 from stop leaves the run still active (it is only winding down)', async () => {
    const { result } = renderHook(() => useAgentRun('m1'))
    await waitFor(() => expect(options).not.toBeNull())
    const signal = options?.signal
    api.cancelRun.mockRejectedValue(Object.assign(new Error('conflict'), { isAxiosError: true, response: { status: 409, data: { detail: 'The run is still stopping.' } } }))
    api.streamRun.mockClear()
    await act(async () => { await result.current.stop() })     // does not throw
    expect(signal?.aborted).toBe(true)
    expect(result.current.status).toBe('processing')
    await waitFor(() => expect(api.streamRun).toHaveBeenCalledTimes(1))
  })

  it('still reports a failed stop that is not a 409', async () => {
    const { result } = renderHook(() => useAgentRun('m1'))
    await waitFor(() => expect(options).not.toBeNull())
    api.cancelRun.mockRejectedValue(Object.assign(new Error('down'), { isAxiosError: true, response: { status: 503, data: {} } }))
    await expect(act(async () => { await result.current.stop() })).rejects.toThrow('down')
  })

  it('does not reconnect after the page is left (the reconnect timer is cleared)', async () => {
    const { unmount } = renderHook(() => useAgentRun('m1'))
    await waitFor(() => expect(options).not.toBeNull())
    await act(async () => { options?.onClose?.() })       // the run is still active, so a reconnect is scheduled in 1 s
    await waitFor(() => expect(api.getRun).toHaveBeenCalledTimes(2))
    api.streamRun.mockClear()
    unmount()
    await new Promise(r => setTimeout(r, 1300))
    expect(api.streamRun).not.toHaveBeenCalled()
  })

  it('shows a load error (not an endless spinner) when the first GET fails, and recovers on refresh', async () => {
    api.getRun.mockRejectedValueOnce(Object.assign(new Error('down'), { isAxiosError: true, response: { status: 503, data: {} } }))
    const { result } = renderHook(() => useAgentRun('m1'))
    await waitFor(() => expect(result.current.loadError).toBe('Could not load the agent run'))
    expect(result.current.loading).toBe(false)
    expect(result.current.status).toBeNull()
    await act(async () => { await result.current.refresh() })
    expect(result.current.loadError).toBeNull()
    expect(result.current.status).toBe('processing')
  })

  it('does not treat a failed refresh after the stream closed as the run being at rest', async () => {
    const onChange = vi.fn()
    renderHook(() => useAgentRun('m1', { onChange }))
    await waitFor(() => expect(options).not.toBeNull())
    api.getRun.mockRejectedValue(Object.assign(new Error('down'), { isAxiosError: true, response: { status: 503, data: {} } }))
    api.streamRun.mockClear()
    await act(async () => { options?.onClose?.() })
    expect(onChange).not.toHaveBeenCalled()
    await waitFor(() => expect(api.streamRun).toHaveBeenCalled(), { timeout: 3000 })
  })

  it('replays once from lastSeq when Stop moves the run from active to rest', async () => {
    const { result } = renderHook(() => useAgentRun('m1'))
    await waitFor(() => expect(options).not.toBeNull())
    act(() => { options?.onEvent(node(1, 'guard', 'started')); options?.onEvent(node(2, 'guard', 'finished')) })
    api.getRun.mockResolvedValue({ data: { status: 'cancelled', run: { ...RUN, status: 'cancelled' }, plan: null } })
    api.streamRun.mockClear()
    await act(async () => { await result.current.stop() })
    await waitFor(() => expect(api.streamRun).toHaveBeenCalledWith('m1', expect.objectContaining({ after: 2 })))
    expect(api.streamRun).toHaveBeenCalledTimes(1)
  })

  it('reports that a meeting has no agent run on a 404', async () => {
    api.getRun.mockRejectedValue(Object.assign(new Error('nf'), { isAxiosError: true, response: { status: 404, data: {} } }))
    const { result } = renderHook(() => useAgentRun('old'))
    await waitFor(() => expect(result.current.notFound).toBe(true))
    expect(api.streamRun).not.toHaveBeenCalled()
  })
})
