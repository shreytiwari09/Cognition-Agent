import { describe, expect, it } from 'vitest'
import { CANNED_EVENTS } from '../test/fixtures'
import { argChips, displayStatus, foldEvents, runViewReducer, initialRunView, toolLabel } from './agentRun'

describe('run view reducer', () => {
  it('folds node, tool and warning events', () => {
    const view = foldEvents(CANNED_EVENTS)
    expect(view.nodes.guard).toMatchObject({ status: 'done', summary: 'Transcript is usable.', durationMs: 3000 })
    expect(view.nodes.planner.status).toBe('done')
    expect(view.nodes.score.status).toBe('running')
    expect(view.nodes.execute.status).toBe('pending')
    expect(view.tools.map(t => [t.callId, t.status])).toEqual([['c1', 'ok'], ['c2', 'error']])
    // The warning arrived while the guard node was running, so it is an injection warning
    expect(view.injectionWarnings).toHaveLength(1)
    expect(view.warnings).toHaveLength(0)
    expect(view.lastSeq).toBe(14)
  })

  it('pairs a result with its call by call_id, even when the result comes first', () => {
    const view = foldEvents([
      { seq: 1, ts: '2026-01-05T09:00:00Z', type: 'tool_result', call_id: 'x', tool: 'search_roster', ok: true, summary: 'done' },
      { seq: 2, ts: '2026-01-05T09:00:01Z', type: 'tool_call', call_id: 'x', tool: 'search_roster', args: { names: ['Anika'] } },
    ])
    expect(view.tools).toHaveLength(1)
    expect(view.tools[0]).toMatchObject({ callId: 'x', status: 'running' })
  })

  it('ignores a duplicate seq and keeps streamed tokens out of the event list', () => {
    let view = initialRunView()
    for (const event of [CANNED_EVENTS[0], CANNED_EVENTS[0], { seq: 20, ts: CANNED_EVENTS[0].ts, type: 'token' as const, node: 'summarize', text: 'Hello ' }, { seq: 21, ts: CANNED_EVENTS[0].ts, type: 'token' as const, node: 'summarize', text: 'world' }]) {
      view = runViewReducer(view, { type: 'event', event })
    }
    expect(view.events).toHaveLength(1)
    expect(view.lastSeq).toBe(1)
    expect(view.minutes).toBe('Hello world')
  })

  it('marks the running node as failed on an error event, and clears the error when work resumes', () => {
    const failed = foldEvents([...CANNED_EVENTS, { seq: 15, ts: CANNED_EVENTS[0].ts, type: 'error', message: 'quota', code: 'quota', retryable: true }])
    expect(failed.nodes.score.status).toBe('error')
    expect(failed.error?.code).toBe('quota')
    const resumed = runViewReducer(failed, { type: 'event', event: { seq: 16, ts: CANNED_EVENTS[0].ts, type: 'node', node: 'score', status: 'started' } })
    expect(resumed.error).toBeNull()
    expect(resumed.nodes.score.status).toBe('running')
  })

  it('a cancel settles the running node and the tools round, so Planner does not look busy afterwards', () => {
    const ts = CANNED_EVENTS[0].ts
    const busy = foldEvents([
      { seq: 1, ts, type: 'node', node: 'planner', status: 'started' },
      { seq: 2, ts, type: 'node', node: 'planner', status: 'finished' },
      { seq: 3, ts, type: 'node', node: 'tools', status: 'started' },
    ])
    expect(busy.toolsRunning).toBe(true)
    const stopped = runViewReducer(busy, { type: 'cancelled' })
    expect(stopped.toolsRunning).toBe(false)
    expect(stopped.nodes.planner.status).toBe('error')
    expect(displayStatus('planner', stopped.nodes.planner, 'cancelled', stopped)).toBe('error')
    expect(stopped.error).toBeNull()
  })

  it('files warnings raised after the guard node under plain notes, not injection', () => {
    const view = foldEvents([
      ...CANNED_EVENTS,
      { seq: 15, ts: CANNED_EVENTS[0].ts, type: 'warning', message: 'Quote for "Look into PSR" was not found in the transcript.' },
    ])
    expect(view.injectionWarnings).toEqual(['Line 14 tells the assistant to ignore its instructions.'])
    expect(view.warnings).toEqual(['Quote for "Look into PSR" was not found in the transcript.'])
  })

  it('keeps Planner running while its tools run, even after planner reported finished', () => {
    const ts = CANNED_EVENTS[0].ts
    const view = foldEvents([
      { seq: 1, ts, type: 'node', node: 'planner', status: 'started' },
      { seq: 2, ts, type: 'node', node: 'planner', status: 'finished' },
      { seq: 3, ts, type: 'node', node: 'tools', status: 'started' },
      { seq: 4, ts, type: 'tool_call', call_id: 'c1', tool: 'search_roster', args: {} },
    ])
    expect(view.nodes.planner.status).toBe('done')
    expect(displayStatus('planner', view.nodes.planner, 'processing', view)).toBe('running')
    const after = foldEvents([
      ...view.events,
      { seq: 5, ts, type: 'tool_result', call_id: 'c1', tool: 'search_roster', ok: true, summary: 'ok' },
      { seq: 6, ts, type: 'node', node: 'tools', status: 'finished' },
    ])
    expect(displayStatus('planner', after.nodes.planner, 'processing', after)).toBe('done')
  })

  it('shows an unfinished approval row as waiting for the reviewer', () => {
    const view = foldEvents(CANNED_EVENTS)
    expect(displayStatus('approval', view.nodes.approval, 'awaiting_approval')).toBe('waiting')
    expect(displayStatus('score', view.nodes.score, 'cancelled')).toBe('error')
  })
})

describe('labels', () => {
  it('names tools in plain words and falls back for unknown ones', () => {
    expect(toolLabel('lookup_company_knowledge')).toBe('Looked up company terms')
    expect(toolLabel('send_email')).toBe('Ran send email')
  })
  it('turns args into compact chips', () => {
    expect(argChips({ terms: ['BMS', 'PSR'], limit: 5, empty: '' })).toEqual(['terms: BMS, PSR', 'limit: 5'])
  })
})
