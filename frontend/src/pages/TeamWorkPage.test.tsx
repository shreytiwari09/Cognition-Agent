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

beforeEach(() => { vi.clearAllMocks(); api.getTeamWork.mockResolvedValue({ data: { members } }) })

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

  it('shows an error with a retry, then the empty state', async () => {
    api.getTeamWork.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ data: { members: [] } })
    setup()
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load your team’s work.')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('No one on your team yet')).toBeInTheDocument()
  })
})
