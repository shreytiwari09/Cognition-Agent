import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import AgentRunPanel from './AgentRunPanel'
import { foldEvents } from '../../lib/agentRun'
import { CANNED_EVENTS, RUN } from '../../test/fixtures'
import type { RunInfo } from '../../types'

vi.mock('../../api', () => ({
  getRunTrace: vi.fn().mockResolvedValue({
    data: { spans: [
      { name: 'agent.run', kind: 'run', start: '2026-01-05T09:00:00Z', duration_ms: 11000, status: 'ok', attributes: { 'cognition.run_mode': 'start' }, span_id: 'a1', parent_id: null },
      { name: 'agent.node.extract', kind: 'node', start: '2026-01-05T09:00:03Z', duration_ms: 6000, status: 'ok', attributes: { 'cognition.node': 'extract' }, span_id: 'a2', parent_id: 'a1' },
      { name: 'gen_ai.chat gemini-2.5-flash', kind: 'llm', start: '2026-01-05T09:00:03Z', duration_ms: 5000, status: 'ok', attributes: { 'gen_ai.request.model': 'gemini-2.5-flash', 'gen_ai.usage.input_tokens': 4200, 'gen_ai.usage.output_tokens': 800, 'cognition.key_index': 1 }, span_id: 'a3', parent_id: 'a2' },
      { name: 'agent.tool.resolve_deadline', kind: 'tool', start: '2026-01-05T09:00:10Z', duration_ms: 40, status: 'error', attributes: { 'gen_ai.tool.name': 'resolve_deadline', 'error.type': 'quota' }, span_id: 'a4', parent_id: 'a2' },
    ] },
  }),
}))

const view = foldEvents(CANNED_EVENTS)

describe('AgentRunPanel', () => {
  it('renders a row per node with its summary, and the tool calls under Planner', () => {
    render(<AgentRunPanel meetingId="m1" status="processing" run={RUN} view={view} onStop={() => {}} />)
    const steps = screen.getByRole('list', { name: 'Agent steps' })
    for (const label of ['Safety check', 'Extract', 'Planner', 'Score', 'Your approval', 'Apply actions', 'Learn', 'Write minutes']) {
      expect(within(steps).getByText(label)).toBeInTheDocument()
    }
    expect(screen.getByText('Found 4 task candidates.')).toBeInTheDocument()
    const tools = screen.getByRole('list', { name: 'Tool calls' })
    expect(within(tools).getByText('Looked up company terms')).toBeInTheDocument()
    expect(within(tools).getByText('BMS = Billing Management System.')).toBeInTheDocument()
    expect(within(tools).getByText('terms: BMS, PSR')).toBeInTheDocument()
    expect(within(tools).getByText('Worked out deadlines')).toBeInTheDocument()
    expect(within(tools).getByText('Failed')).toBeInTheDocument()
    expect(screen.getByText('Running…')).toBeInTheDocument()
  })

  it('shows the injection banner and a Stop button only while running', async () => {
    const onStop = vi.fn()
    const { rerender } = render(<AgentRunPanel meetingId="m1" status="processing" run={RUN} view={view} onStop={onStop} />)
    expect(screen.getByText(/Possible prompt injection detected in the transcript/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Stop the agent run' }))
    expect(onStop).toHaveBeenCalledOnce()
    rerender(<AgentRunPanel meetingId="m1" status="awaiting_approval" run={RUN} view={view} onStop={onStop} />)
    expect(screen.queryByRole('button', { name: 'Stop the agent run' })).not.toBeInTheDocument()
    expect(screen.getByText('Waiting for your approval')).toBeInTheDocument()
  })

  it('gives a cut-off transcript its own label, not the injection one', () => {
    const cut = 'Transcript too long: the last 500 characters were not read.'
    // Raised while the guard step runs, like the injection checks
    const events = [CANNED_EVENTS[0], { seq: 2, ts: CANNED_EVENTS[0].ts, type: 'warning' as const, message: cut }]
    render(<AgentRunPanel meetingId="m1" status="processing" run={RUN} view={foldEvents(events)} />)
    expect(screen.getByText('Part of the transcript was not read')).toBeInTheDocument()
    expect(screen.getByText(cut)).toBeInTheDocument()
    expect(screen.queryByText(/Possible prompt injection/)).not.toBeInTheDocument()
    expect(screen.queryByText('The agent noted')).not.toBeInTheDocument()
  })

  it('keeps non-injection warnings under a neutral headline', () => {
    const noted = foldEvents([...CANNED_EVENTS, { seq: 15, ts: CANNED_EVENTS[0].ts, type: 'warning', message: 'Edit for a3 was ignored: owner is not on the team.' }])
    render(<AgentRunPanel meetingId="m1" status="processing" run={RUN} view={noted} />)
    const injection = screen.getByText(/Possible prompt injection detected/).closest('div') as HTMLElement
    expect(within(injection).getByText(/Line 14/)).toBeInTheDocument()
    expect(within(injection).queryByText(/Edit for a3/)).not.toBeInTheDocument()
    const note = screen.getByText('The agent noted').closest('div') as HTMLElement
    expect(within(note).getByText(/Edit for a3 was ignored/)).toBeInTheDocument()
  })

  it('shows a fallback line when a run failed without an error record', () => {
    render(<AgentRunPanel meetingId="m1" status="failed" run={{ ...RUN, status: 'failed', error: null }} view={foldEvents([])} onRetry={() => {}} />)
    expect(screen.getByText(/The agent stopped unexpectedly/)).toBeInTheDocument()
  })

  it('shows the friendly quota message and a Retry button on a failed run', async () => {
    const run: RunInfo = { ...RUN, status: 'failed', error: { message: 'Gemini returned 429', code: 'quota', retryable: true } }
    const onRetry = vi.fn()
    render(<AgentRunPanel meetingId="m1" status="failed" run={run} view={view} onRetry={onRetry} />)
    expect(screen.getByText('All Gemini keys hit their limit — retry in a minute')).toBeInTheDocument()
    expect(screen.getByText('Gemini returned 429')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(onRetry).toHaveBeenCalledOnce()
  })

  it('does not crash while the run is still going and the backend has not reported usage yet (usage is {})', () => {
    const early = { ...RUN, status: 'processing', usage: {} } as unknown as RunInfo
    render(<AgentRunPanel meetingId="m1" status="processing" run={early} view={foldEvents([])} onStop={() => {}} />)
    expect(screen.getByRole('list', { name: 'Agent steps' })).toBeInTheDocument()
    expect(screen.queryByText(/LLM call/)).not.toBeInTheDocument()
  })

  it('shows the usage footer and the trace waterfall with its table', async () => {
    const usage = { llm_calls: 4, input_tokens: 9840, output_tokens: 1260, tool_calls: 5, latency_ms_by_node: { extract: 6000, planner: 4000 } }
    render(<AgentRunPanel meetingId="m1" status="completed" run={{ ...RUN, status: 'completed', usage }} view={view} />)
    expect(screen.getByText('4 LLM calls')).toBeInTheDocument()
    expect(screen.getByText('5 tool calls')).toBeInTheDocument()
    expect(screen.getByText('10 s total')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Trace' }))
    expect(await screen.findByRole('list', { name: 'Trace waterfall' })).toBeInTheDocument()
    const table = screen.getByRole('table')
    expect(within(table).getByText('gemini-2.5-flash')).toBeInTheDocument()
    expect(within(table).getByText('4200 / 800')).toBeInTheDocument()
    expect(within(table).getByText('quota')).toBeInTheDocument()
    expect(within(table).getByText('Agent run')).toBeInTheDocument()
    expect(within(table).getAllByText('resolve_deadline')).toHaveLength(2)   // the span title and the Tool column
    expect(within(table).getByText('1')).toBeInTheDocument()
  })
})
