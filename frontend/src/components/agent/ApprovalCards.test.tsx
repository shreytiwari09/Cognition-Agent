import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import ApprovalCards from './ApprovalCards'
import { ToastProvider } from '../../contexts/ToastContext'
import { makeAction } from '../../test/fixtures'
import type { TeamMember } from '../../types'

const createKnowledge = vi.hoisted(() => vi.fn().mockResolvedValue({ data: {} }))
vi.mock('../../api', () => ({ createKnowledge }))

const team: TeamMember[] = [
  { uid: 'u-anika', name: 'Anika Rao', role: 'employee' },
  { uid: 'u-rahul', name: 'Rahul Verma', role: 'employee' },
]
const actions = [
  makeAction({ id: 'a0', title: 'Ship the pricing page', knowledge_used: [{ term: 'BMS', meaning: 'Billing Management System' }] }),
  makeAction({ id: 'a1', kind: 'update', title: 'Finish webhooks', task_id: 't2', existing_task_title: 'Finish the Stripe webhook integration' }),
  makeAction({ id: 'a2', kind: 'clarify', title: 'Look into PSR', owner_uid: null, owner_name: null, grounded: false, needs_review: true, review_reason: 'No owner.' }),
  makeAction({ id: 'a3', item_type: 'decision', title: 'Hold the launch', confidence_breakdown: null }),
]

function setup(onSubmit = vi.fn().mockResolvedValue(undefined), unknownTerms: string[] = []) {
  render(<ToastProvider><ApprovalCards actions={actions} teamMembers={team} unknownTerms={unknownTerms} onSubmit={onSubmit} /></ToastProvider>)
  const card = (title: string) => within(screen.getByRole('article', { name: new RegExp(title) }))
  return { onSubmit, card }
}

describe('ApprovalCards', () => {
  it('shows a badge, the reason, the existing task and knowledge chips per card', () => {
    const { card } = setup()
    expect(card('Ship the pricing').getByText('Create task')).toBeInTheDocument()
    expect(card('Ship the pricing').getByTitle('BMS → Billing Management System')).toBeInTheDocument()
    expect(card('Ship the pricing').getByText(/Anika volunteered/)).toBeInTheDocument()
    expect(card('Finish webhooks').getByText('Update existing task')).toBeInTheDocument()
    expect(card('Finish webhooks').getByText(/Finish the Stripe webhook integration/)).toBeInTheDocument()
    expect(card('Look into PSR').getByText('Needs clarification')).toBeInTheDocument()
    expect(card('Look into PSR').getByText('Quote not found in transcript')).toBeInTheDocument()
    expect(card('Hold the launch').getByText('Save decision')).toBeInTheDocument()
  })

  it('builds the decisions payload for approve, edit, reject and (after confirming) undecided cards', async () => {
    const { onSubmit, card } = setup()
    const user = userEvent.setup()

    await user.click(card('Ship the pricing').getByRole('button', { name: /Approve/ }))

    await user.click(card('Finish webhooks').getByRole('button', { name: /Edit/ }))
    const title = card('Finish webhooks').getByLabelText('Title')
    await user.clear(title)
    await user.type(title, 'Finish the webhooks by Monday')
    await user.selectOptions(card('Finish webhooks').getByLabelText('Owner'), 'u-rahul')
    await user.click(card('Finish webhooks').getByRole('button', { name: /Save edit/ }))
    expect(card('Finish webhooks').getByText('Edited')).toBeInTheDocument()

    await user.click(card('Look into PSR').getByRole('button', { name: 'Reject' }))
    expect(screen.getByText(/A reason teaches the agent/)).toBeInTheDocument()
    await user.type(card('Look into PSR').getByLabelText(/Reason/), 'Not a real task')
    await user.click(card('Look into PSR').getByRole('button', { name: /Reject/ }))

    expect(screen.getByText('1 approve')).toBeInTheDocument()
    expect(screen.getByText('1 edit')).toBeInTheDocument()
    expect(screen.getByText('1 reject')).toBeInTheDocument()
    expect(screen.getByText('1 undecided')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /Submit/ }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText('Hold the launch')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Reject them and submit' }))

    expect(onSubmit).toHaveBeenCalledWith([
      { action_id: 'a0', decision: 'approve' },
      { action_id: 'a1', decision: 'edit', edits: { title: 'Finish the webhooks by Monday', owner_uid: 'u-rahul' } },
      { action_id: 'a2', decision: 'reject', reason: 'Not a real task' },
      { action_id: 'a3', decision: 'reject' },
    ])
  })

  it('approves all remaining and submits without a confirm dialog', async () => {
    const { onSubmit } = setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Approve all remaining' }))
    expect(screen.getByText('0 undecided')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Submit/ }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(onSubmit.mock.calls[0][0].map((d: { decision: string }) => d.decision)).toEqual(['approve', 'approve', 'approve', 'approve'])
  })

  it('keeps the cards when submitting fails', async () => {
    const { card } = setup(vi.fn().mockRejectedValue(new Error('boom')))
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Approve all remaining' }))
    await user.click(screen.getByRole('button', { name: /Submit/ }))
    expect(await screen.findByText('Could not submit your decisions. Try again.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Submit/ })).toBeEnabled()
    expect(card('Ship the pricing').getByText('Approved')).toBeInTheDocument()
  })

  it('offers to add unknown terms to company knowledge', async () => {
    setup(undefined, ['PSR'])
    const user = userEvent.setup()
    expect(screen.getByText(/The agent didn.t recognise/)).toHaveTextContent('PSR')
    await user.click(screen.getByRole('button', { name: 'Add to company knowledge' }))
    await user.type(screen.getByLabelText('Meaning'), 'Pricing Subscription Review')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(createKnowledge).toHaveBeenCalledWith({ kind: 'acronym', term: 'PSR', aliases: [], meaning: 'Pricing Subscription Review' })
    expect(await screen.findByText('Added “PSR” to company knowledge.')).toBeInTheDocument()
  })

  it('offers the likely owners as quick picks and keeps the pick through approve and edit', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    const unsure = makeAction({ id: 'a9', title: 'Call the vendor', owner_uid: null, owner_name: null,
      owner_candidates: [{ uid: 'u-rahul', name: 'Rahul Verma', job_title: 'Backend' }, { uid: 'u-new', name: 'Rahul Shah', job_title: null }] })
    render(<ToastProvider><ApprovalCards actions={[unsure]} teamMembers={team} onSubmit={onSubmit} /></ToastProvider>)
    const user = userEvent.setup()
    const card = within(screen.getByRole('article'))
    await user.click(card.getByRole('button', { name: 'Rahul Shah' }))
    expect(card.getByRole('button', { name: 'Rahul Shah' })).toHaveAttribute('aria-pressed', 'true')
    await user.click(card.getByRole('button', { name: /Approve/ }))
    await user.click(card.getByRole('button', { name: /Edit/ }))
    expect(card.getByLabelText('Owner')).toHaveValue('u-new')
    await user.click(card.getByRole('button', { name: /Save edit/ }))
    await user.click(screen.getByRole('button', { name: /Submit/ }))
    expect(onSubmit).toHaveBeenCalledWith([{ action_id: 'a9', decision: 'edit', edits: { owner_uid: 'u-new' } }])
  })

  it('lets the manager turn a decision into a task and assign it, and assign a task that has no owner', async () => {
    const { onSubmit, card } = setup()
    const user = userEvent.setup()
    // A decision is only a record: it says so, and offers to become a task
    expect(card('Hold the launch').getByText(/not a task, so it has no owner or deadline/)).toBeInTheDocument()
    await user.click(card('Hold the launch').getByRole('button', { name: 'Make it a task' }))
    expect(card('Hold the launch').getByText(/On submit this creates a task/)).toBeInTheDocument()
    await user.selectOptions(card('Hold the launch').getByLabelText('Assign Hold the launch'), 'u-rahul')
    fireEvent.change(card('Hold the launch').getByLabelText('Due date for Hold the launch'), { target: { value: '2026-02-03' } })
    expect(card('Hold the launch').getByText(/creates a task for Rahul Verma, due Feb 3/)).toBeInTheDocument()
    // A task nobody was named for can be assigned right on the card
    await user.selectOptions(card('Look into PSR').getByLabelText('Assign Look into PSR'), 'u-anika')
    expect(card('Look into PSR').getByText('Edited')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /Approve all remaining/ }))
    await user.click(screen.getByRole('button', { name: /Submit/ }))
    const sent = onSubmit.mock.calls[0][0]
    expect(sent.find((d: { action_id: string }) => d.action_id === 'a3').edits).toEqual({ as_task: true, owner_uid: 'u-rahul', deadline: '2026-02-03' })
    expect(sent.find((d: { action_id: string }) => d.action_id === 'a2').edits).toEqual({ owner_uid: 'u-anika' })
  })
})
