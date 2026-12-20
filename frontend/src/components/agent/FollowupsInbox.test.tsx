import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import FollowupsInbox from './FollowupsInbox'
import { ToastProvider } from '../../contexts/ToastContext'
import type { FollowupDraft, FollowupRun } from '../../types'

const api = vi.hoisted(() => ({ listFollowups: vi.fn(), runFollowups: vi.fn(), approveFollowups: vi.fn() }))
vi.mock('../../api', () => api)

const draft = (over: Partial<FollowupDraft>): FollowupDraft => ({
  id: 'd1', task_id: 't1', task_title: 'Redis runbook', assignee_uid: 'u1', assignee_name: 'Anika Rao', action: 'nudge',
  message: 'Hi Anika, where does the runbook stand?', reason: 'Two days overdue.', days_overdue: 2, ...over,
})
const drafts = [
  draft({}),
  draft({ id: 'd2', task_title: 'Stripe webhooks', assignee_name: 'Rahul Verma', action: 'escalate', days_overdue: 1, message: 'Alan, please check in with Rahul.' }),
  draft({ id: 'd3', task_title: 'Onboarding docs', action: 'wait', days_overdue: 3, message: 'Nothing yet.' }),
]
const run = (over: Partial<FollowupRun>): FollowupRun => ({ run_id: 'r1', status: 'awaiting_approval', created_at: '2026-12-03T09:00:00Z', drafts, ...over })

function setup(runs: FollowupRun[], other_open_runs: unknown[] = []) {
  api.listFollowups.mockResolvedValue({ data: { runs, other_open_runs } })
  render(<ToastProvider><FollowupsInbox /></ToastProvider>)
}

beforeEach(() => { vi.clearAllMocks(); vi.useRealTimers() })

describe('FollowupsInbox', () => {
  it('shows drafts and posts approve / edit / reject decisions with the edited message', async () => {
    api.approveFollowups.mockResolvedValue({ data: { posted: 2 } })
    setup([run({})])
    const user = userEvent.setup()
    expect(await screen.findByText('Redis runbook')).toBeInTheDocument()
    expect(screen.getByText('Nudge')).toBeInTheDocument()
    expect(screen.getByText('Escalate')).toBeInTheDocument()
    expect(screen.getByText('2 days overdue')).toBeInTheDocument()
    expect(screen.getByText('1 day overdue')).toBeInTheDocument()

    // d1 approved unchanged, d2 approved with an edited message, d3 is a "wait" draft with nothing to decide
    await user.click(screen.getByRole('button', { name: 'Approve: Redis runbook' }))
    const msg = screen.getByLabelText('Message for Stripe webhooks')
    await user.clear(msg)
    await user.type(msg, 'Alan, Rahul is blocked on Stripe.')
    await user.click(screen.getByRole('button', { name: 'Approve: Stripe webhooks' }))
    await user.click(screen.getByRole('button', { name: /Submit decisions/ }))

    expect(api.approveFollowups).toHaveBeenCalledWith('r1', [
      { draft_id: 'd1', decision: 'approve' },
      { draft_id: 'd2', decision: 'edit', message: 'Alan, Rahul is blocked on Stripe.' },
      { draft_id: 'd3', decision: 'reject' },
    ])
    expect(await screen.findByText('Posted 2 follow-ups to team chat')).toBeInTheDocument()
    // The inbox reloads after submitting
    expect(api.listFollowups).toHaveBeenCalledTimes(2)
  })

  it('shows wait drafts as information only and never posts them', async () => {
    api.approveFollowups.mockResolvedValue({ data: { posted: 1 } })
    setup([run({})])
    const user = userEvent.setup()
    await screen.findByText('Onboarding docs')
    expect(screen.getByText('No follow-up needed yet.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Message for Onboarding docs')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /: Onboarding docs/ })).not.toBeInTheDocument()
    expect(screen.getByText(/2 follow-ups need your approval/)).toBeInTheDocument()
    // Approve all covers only the drafts that would post something
    await user.click(screen.getByRole('button', { name: 'Approve all' }))
    await user.click(screen.getByRole('button', { name: /Submit decisions/ }))
    const sent = api.approveFollowups.mock.calls[0][1] as { draft_id: string; decision: string }[]
    expect(sent.find(d => d.draft_id === 'd3')).toEqual({ draft_id: 'd3', decision: 'reject' })
    expect(sent.filter(d => d.decision === 'approve').map(d => d.draft_id)).toEqual(['d1', 'd2'])
  })

  it('lets you dismiss a check where every draft is a wait', async () => {
    api.approveFollowups.mockResolvedValue({ data: { posted: 0 } })
    setup([run({ drafts: [draft({ id: 'w1', action: 'wait', task_title: 'Docs' })] })])
    const user = userEvent.setup()
    await screen.findByText('Docs')
    expect(screen.queryByRole('button', { name: 'Approve all' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(api.approveFollowups).toHaveBeenCalledWith('r1', [{ draft_id: 'w1', decision: 'reject' }])
  })

  it('treats drafts nobody decided on as rejected, and keeps submit off until a decision is made', async () => {
    api.approveFollowups.mockResolvedValue({ data: { posted: 0 } })
    setup([run({})])
    const user = userEvent.setup()
    await screen.findByText('Redis runbook')
    expect(screen.getByRole('button', { name: /Submit decisions/ })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Reject: Redis runbook' }))
    await user.click(screen.getByRole('button', { name: /Submit decisions/ }))
    expect(api.approveFollowups).toHaveBeenCalledWith('r1', drafts.map(d => ({ draft_id: d.id, decision: 'reject' })))
  })

  it('disables the run button while a run is running, and polls every 5 seconds', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    setup([run({ status: 'running', drafts: [] })])
    const button = await screen.findByRole('button', { name: /Checking/ })
    expect(button).toBeDisabled()
    expect(api.listFollowups).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(5100)
    expect(api.listFollowups).toHaveBeenCalledTimes(2)
    vi.useRealTimers()
  })

  it('disables the run button while drafts wait for approval', async () => {
    setup([run({})])
    expect(await screen.findByRole('button', { name: /Run follow-up check/ })).toBeDisabled()
  })

  it('starts a run when idle and summarises the last run', async () => {
    api.runFollowups.mockResolvedValue({ data: { run_id: 'r2', status: 'running' } })
    setup([run({ status: 'completed', posted: 2 })])
    const user = userEvent.setup()
    expect(await screen.findByText(/Posted 2 follow-ups · Dec 3/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Run follow-up check/ }))
    expect(api.runFollowups).toHaveBeenCalledTimes(1)
  })

  it('says so when no overdue work needs a nudge', async () => {
    setup([run({ status: 'completed', drafts: [] })])
    expect(await screen.findByText(/No overdue work needs a nudge/)).toBeInTheDocument()
  })

  it('shows a load error with a retry', async () => {
    api.listFollowups.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ data: { runs: [] } })
    render(<ToastProvider><FollowupsInbox /></ToastProvider>)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load follow-ups.')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText(/No follow-up check has run yet/)).toBeInTheDocument()
  })

  it('shows other people\'s open checks as a read-only line', async () => {
    setup([], [{ run_id: 'x1', status: 'awaiting_approval', created_at: '2026-12-03T09:00:00Z', started_by: 'Olivia Hart' }])
    expect(await screen.findByText('A check started by Olivia Hart is waiting for approval.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Approve/ })).not.toBeInTheDocument()
  })

  it('shows the drafts of a run that failed while posting and approves them again', async () => {
    api.approveFollowups.mockResolvedValue({ data: { posted: 1 } })
    setup([run({ status: 'failed', send_failed: true, error: 'One follow-up could not be posted.', warnings: ['Stale task skipped'] })])
    const user = userEvent.setup()
    expect(await screen.findByText('Some follow-ups could not be posted')).toBeInTheDocument()
    expect(screen.getByText('Stale task skipped')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Run follow-up check/ })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Approve all' }))
    await user.click(screen.getByRole('button', { name: /Approve again/ }))
    expect(api.approveFollowups).toHaveBeenCalledWith('r1', [
      { draft_id: 'd1', decision: 'approve' }, { draft_id: 'd2', decision: 'approve' }, { draft_id: 'd3', decision: 'reject' },
    ])
    expect(await screen.findByText('Posted 1 follow-up to team chat')).toBeInTheDocument()
  })

  it('does not offer to approve again when the run failed before anything was sent', async () => {
    setup([run({ status: 'failed', error: 'All Gemini keys are out of quota' })])
    expect(await screen.findByText(/The last check on Dec 3 failed/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Approve again/ })).not.toBeInTheDocument()
  })

  it('says Dismissed, not Posted 0, when an all-wait check is dismissed', async () => {
    api.approveFollowups.mockResolvedValue({ data: { posted: 0 } })
    setup([run({ drafts: [draft({ id: 'w1', action: 'wait', task_title: 'Docs' })] })])
    await screen.findByText('Docs')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(await screen.findByText('Dismissed')).toBeInTheDocument()
    expect(screen.queryByText(/Posted 0/)).not.toBeInTheDocument()
  })
})
