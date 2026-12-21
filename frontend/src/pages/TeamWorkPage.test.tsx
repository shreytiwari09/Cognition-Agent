import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import TeamWorkPage from './TeamWorkPage'
import type { TeamWorkTask } from '../types'

const api = vi.hoisted(() => ({ getTeamWork: vi.fn() }))
vi.mock('../api', () => api)

const task = (id: string, title: string, over: Partial<TeamWorkTask> = {}): TeamWorkTask => ({ id, title, status: 'pending', acceptance: 'pending', overdue: false, meeting_id: 'm1', ...over })
const members = [
  { uid: 'u-alan', name: 'Alan Brooks', role: 'manager', job_title: 'Engineering Manager', tasks: [] },
  { uid: 'u-anika', name: 'Anika Rao', role: 'employee', job_title: 'Frontend Developer', department: 'Engineering', manager_id: 'u-alan', tasks: [
    task('1', 'New thing'), task('2', 'Taken thing', { acceptance: 'accepted' }), task('3', 'Refused thing', { acceptance: 'declined', decline_reason: 'On leave', overdue: true }),
    task('4', 'Finished thing', { status: 'done', acceptance: 'accepted' }), task('5', 'Late thing', { acceptance: 'accepted', overdue: true }),
  ] },
]
const setup = () => render(<MemoryRouter><TeamWorkPage /></MemoryRouter>)

beforeEach(() => { localStorage.clear(); vi.clearAllMocks(); api.getTeamWork.mockResolvedValue({ data: { members } }) })

describe('TeamWorkPage', () => {
  it('groups each person’s tasks by state and gives the decline reason', async () => {
    setup()
    const card = within(await screen.findByRole('article', { name: 'Anika Rao' }))
    expect(card.getByText('Employee · Frontend Developer · Engineering · Team of Alan Brooks')).toBeInTheDocument()
    for (const [group, title] of [['Waiting to accept', 'New thing'], ['Accepted', 'Taken thing'], ['Declined', 'Refused thing'], ['Done', 'Finished thing'], ['Overdue', 'Late thing']]) {
      expect(within(card.getByRole('region', { name: group })).getByRole('link', { name: title })).toBeInTheDocument()
    }
    expect(card.getByText('Reason: On leave')).toBeInTheDocument()
    expect(within(screen.getByRole('article', { name: 'Alan Brooks' })).getByText('No tasks yet.')).toBeInTheDocument()
    await userEvent.setup().type(screen.getByLabelText('Search people'), 'frontend')
    expect(screen.queryByRole('article', { name: 'Alan Brooks' })).not.toBeInTheDocument()
  })

  it('puts an escalated task in its own group so the manager sees it', async () => {
    api.getTeamWork.mockResolvedValue({ data: { members: [{ uid: 'u-anika', name: 'Anika Rao', role: 'employee', tasks: [task('9', 'Blocked thing', { status: 'escalated', acceptance: 'accepted' })] }] } })
    setup()
    const card = within(await screen.findByRole('article', { name: 'Anika Rao' }))
    expect(within(card.getByRole('region', { name: 'Escalated to you' })).getByRole('link', { name: 'Blocked thing' })).toBeInTheDocument()
    expect(card.queryByRole('region', { name: 'Accepted' })).not.toBeInTheDocument()
  })

  it('shows an error with a retry, then the empty state', async () => {
    api.getTeamWork.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ data: { members: [] } })
    setup()
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load your team’s work.')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('No one on your team yet')).toBeInTheDocument()
  })

  it('switches to a hierarchy that puts each person under their manager, and remembers the choice', async () => {
    const withOwner = [{ uid: 'u-owner', name: 'Olivia Owner', role: 'pm', tasks: [] }, ...members.map(m => m.uid === 'u-alan' ? { ...m, manager_id: null } : m)]
    api.getTeamWork.mockResolvedValue({ data: { members: withOwner } })
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Hierarchy' }))
    const chart = within(screen.getByLabelText('Team hierarchy'))
    const owner = chart.getByText('Olivia Owner').closest('li')!
    const manager = within(owner).getByText('Alan Brooks').closest('li')!
    expect(within(manager).getByText('Anika Rao')).toBeInTheDocument()
    expect(within(manager).getByText('1 overdue')).toBeInTheDocument()   // one is late; the other late task was declined, so it counts as declined
    expect(localStorage.getItem('meetingos_team_view')).toBe('hierarchy')
    await user.click(screen.getByRole('button', { name: 'List' }))
    expect(screen.getByRole('article', { name: 'Anika Rao' })).toBeInTheDocument()
  })

  it('puts an employee whose manager is not in the company under a “No team yet” branch, not beside the managers', async () => {
    const orphan = { uid: 'u-ravi', name: 'Ravi', role: 'employee', manager_id: 'u-gone', tasks: [] }
    api.getTeamWork.mockResolvedValue({ data: { members: [{ uid: 'u-owner', name: 'Olivia Owner', role: 'pm', tasks: [] }, { uid: 'u-alan', name: 'Alan Brooks', role: 'manager', tasks: [] }, orphan] } })
    localStorage.setItem('meetingos_team_view', 'hierarchy')
    setup()
    const chart = within(await screen.findByLabelText('Team hierarchy'))
    const group = chart.getByText('No team yet').closest('li')!
    expect(within(group).getByText('Ravi')).toBeInTheDocument()
    expect(within(chart.getByText('Alan Brooks').closest('li')!).queryByText('Ravi')).not.toBeInTheDocument()
  })
})
