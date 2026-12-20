import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import PipelineCard from './PipelineCard'
import type { MeetingDetailData, RunInfo } from '../types'

const run = (latency: Record<string, number>): RunInfo => ({
  thread_id: 't', run_number: 1, status: 'processing', error: null, injection_warnings: [], unknown_terms: [],
  usage: { llm_calls: 1, input_tokens: 1, output_tokens: 1, tool_calls: 0, latency_ms_by_node: latency },
})

const meeting = (over: Partial<MeetingDetailData>): MeetingDetailData => ({
  id: 'm1', title: 'Sync', date: '2026-01-05T09:00:00Z', status: 'processing', participants: [], tasks: [], decisions: [], risks: [], logs: [], ...over,
})

const step = (text: RegExp) => screen.getByText(text)
const state = (el: HTMLElement) => el.className.includes('bg-forest-soft') ? 'done' : el.className.includes('bg-coral-soft') ? 'running' : 'pending'

describe('PipelineCard step lighting', () => {
  it('lights a step once it has timing in the run usage or an entry in the audit trail, and spins the next one while the run is live', () => {
    render(<PipelineCard meeting={meeting({
      run: run({ guard: 120, extract: 4000 }),
      logs: [{ agent: 'Planning Agent', action: 'Matched people', timestamp: '2026-01-05T09:01:00Z' }],
    })} />)
    expect(state(step(/1\. Safety check/))).toBe('done')
    expect(state(step(/2\. Extract/))).toBe('done')
    expect(state(step(/3\. Planner/))).toBe('done')       // from the audit trail only, no timing
    expect(state(step(/4\. Score/))).toBe('running')        // the first step after the last finished one
    expect(state(step(/5\. Your approval/))).toBe('pending')
    expect(state(step(/8\. Write minutes/))).toBe('pending')
  })

  it('shows nothing as running when the run is not live, and nothing lit before the first step has finished', () => {
    const { unmount } = render(<PipelineCard meeting={meeting({ status: 'completed', run: run({ guard: 10, extract: 20 }) })} />)
    expect(state(step(/3\. Planner/))).toBe('pending')    // not live: no spinner
    unmount()
    render(<PipelineCard meeting={meeting({ status: 'processing', run: run({}) })} />)
    expect(state(step(/1\. Safety check/))).toBe('running')
    expect(state(step(/2\. Extract/))).toBe('pending')
  })

  it('counts the approved tasks, the decisions, the risks and the audit findings that need attention', () => {
    render(<PipelineCard meeting={meeting({
      status: 'completed',
      tasks: [{ validated: 'approved' }, { validated: 'approved' }, { validated: 'pending' }] as unknown as MeetingDetailData['tasks'],
      decisions: [{ title: 'Launch on the 15th' }], risks: [],
      audit: { passed: false, summary: '', findings: [{ severity: 'warning', message: 'x' }, { severity: 'info', message: 'y' }], completed: true } as unknown as MeetingDetailData['audit'],
    })} />)
    expect(screen.getByText('2 approved')).toBeInTheDocument()
    expect(screen.getByText('findings')).toBeInTheDocument()
    expect(screen.getByText('Audit flagged items')).toBeInTheDocument()
  })
})
