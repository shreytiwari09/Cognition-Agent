import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import MeetingsPage from './MeetingsPage'
import type { Meeting } from '../types'

const api = vi.hoisted(() => ({ getMeetings: vi.fn(), getMeeting: vi.fn(), checkOverdueTasks: vi.fn() }))
vi.mock('../api', () => api)
const auth = vi.hoisted(() => ({ user: { uid: 'u1' } }))
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => auth }))

const meeting = (id: string, title: string, status: Meeting['status'], over: Partial<Meeting> = {}): Meeting => ({ id, title, status, date: '2026-01-05T00:00:00+00:00', ...over })
const MEETINGS: Meeting[] = [
  meeting('m1', 'Sprint planning', 'processing'), meeting('m2', 'Design review', 'executing'), meeting('m3', 'Roadmap sync', 'awaiting_approval'),
  meeting('m4', 'Standup Monday', 'completed', { date: '2026-02-10', summary: 'Agreed the beta date.', tasks: [{ id: 't1', title: 'Write release notes', owner_name: 'anika rao', status: 'pending', acceptance: 'declined', deadline: null }] }),
  meeting('m6', 'Vendor call', 'failed'), meeting('m7', 'Offsite prep', 'cancelled'),
]
const setup = () => render(<MemoryRouter><MeetingsPage /></MemoryRouter>)
const titles = () => screen.getAllByRole('row').slice(1).map(r => within(r).getAllByRole('cell')[1].textContent)

beforeEach(() => {
  vi.clearAllMocks()
  api.getMeetings.mockResolvedValue({ data: MEETINGS })
  api.getMeeting.mockResolvedValue({ data: { transcript: 'Anika Rao: I will write the notes.' } })
})

describe('MeetingsPage', () => {
  it('shows each meeting with its date, summary and task assignees', async () => {
    setup()
    const row = (await screen.findByText('Standup Monday')).closest('tr') as HTMLElement
    for (const text of ['m4', 'Feb 10, 2026', 'Agreed the beta date.', 'Write release notes', 'Completed']) expect(within(row).getByText(text)).toBeInTheDocument()
    expect(within(row).getByText('Anika Rao · Pending · Declined')).toBeInTheDocument()
  })

  it('filters by status (executing counts as processing, cancelled as failed), person, date and search', async () => {
    setup()
    await screen.findByText('Sprint planning')
    const filters = within(document.querySelector('.segmented') as HTMLElement)
    expect(filters.getAllByRole('button').map(b => b.textContent)).toEqual(['Needs approval1', 'All6', 'Processing2', 'Completed1', 'Failed2'])
    const user = userEvent.setup()
    await user.click(filters.getByRole('button', { name: /^Processing/ }))
    expect(titles()).toEqual(['Sprint planning', 'Design review'])
    await user.click(filters.getByRole('button', { name: /^Failed/ }))
    expect(titles()).toEqual(['Vendor call', 'Offsite prep'])
    await user.click(filters.getByRole('button', { name: /^All/ }))

    await user.selectOptions(screen.getByLabelText('Person'), 'anika rao')
    expect(titles()).toEqual(['Standup Monday'])
    await user.selectOptions(screen.getByLabelText('Person'), '')

    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-02-01' } })
    expect(titles()).toEqual(['Standup Monday'])
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-01-05' } })
    expect(titles()).toHaveLength(5)

    await user.type(screen.getByLabelText('Search meetings'), 'zzz')
    expect(screen.getByText('No meetings match your search')).toBeInTheDocument()
  })

  it('shows a transcript in place, and offers a retry when it cannot be loaded', async () => {
    api.getMeeting.mockRejectedValueOnce(new Error('offline'))
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Show transcript of Standup Monday' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the transcript.')
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText(/I will write the notes/)).toBeInTheDocument()
    expect(api.getMeeting).toHaveBeenCalledWith('m4')
    await user.click(screen.getByRole('button', { name: 'Hide transcript of Standup Monday' }))
    expect(screen.queryByText(/I will write the notes/)).not.toBeInTheDocument()
  })
})
