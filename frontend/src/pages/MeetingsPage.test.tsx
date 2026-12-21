import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import MeetingsPage from './MeetingsPage'
import { ToastProvider } from '../contexts/ToastContext'
import type { Meeting } from '../types'

const api = vi.hoisted(() => ({ getMeetings: vi.fn(), getMeeting: vi.fn(), checkOverdueTasks: vi.fn(), chatMeeting: vi.fn(), regenerateSummary: vi.fn() }))
vi.mock('../api', () => api)
const auth = vi.hoisted(() => ({ user: { uid: 'u1' } as { uid: string }, userProfile: undefined as { role: string } | undefined }))
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => auth }))

const meeting = (id: string, title: string, status: Meeting['status'], over: Partial<Meeting> = {}): Meeting => ({ id, title, status, date: '2026-01-05T00:00:00+00:00', ...over })
const MEETINGS: Meeting[] = [
  meeting('m1', 'Sprint planning', 'processing'), meeting('m2', 'Design review', 'executing'), meeting('m3', 'Roadmap sync', 'awaiting_approval'),
  meeting('m4', 'Standup Monday', 'completed', { date: '2026-02-10', summary: 'Agreed the beta date.', tasks: [{ id: 't1', title: 'Write release notes', owner_name: 'anika rao', status: 'pending', acceptance: 'declined', deadline: null }] }),
  meeting('m6', 'Vendor call', 'failed'), meeting('m7', 'Offsite prep', 'cancelled'),
]
const setup = (path = '/meetings') => render(<ToastProvider><MemoryRouter initialEntries={[path]}><MeetingsPage /></MemoryRouter></ToastProvider>)
const titles = () => screen.getAllByRole('row').slice(1).map(r => within(r).getAllByRole('cell')[1].textContent)

beforeEach(() => {
  vi.clearAllMocks()
  auth.userProfile = undefined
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

  it('shows the minutes of a meeting right under its row, and switches between minutes and transcript', async () => {
    api.getMeeting.mockResolvedValue({ data: { transcript: 'Anika Rao: I will write the notes.', mom: '## Key Decisions\n* Beta ships **Friday**\n## Action Items\n* Write release notes | Anika Rao' } })
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Show minutes of Standup Monday' }))
    expect(await screen.findByRole('heading', { name: 'Key Decisions' })).toBeInTheDocument()
    expect(screen.getByText('Friday')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Action Items' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open the full meeting' })).toHaveAttribute('href', '/meeting/m4')
    // the other panel replaces it rather than stacking
    await user.click(screen.getByRole('button', { name: 'Show transcript of Standup Monday' }))
    expect(await screen.findByText(/I will write the notes/)).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Key Decisions' })).not.toBeInTheDocument()
    expect(api.getMeeting).toHaveBeenCalledTimes(1)   // one fetch serves both
  })

  it('opens the minutes straight from a link on the meeting page, and lets a manager rewrite them', async () => {
    auth.userProfile = { role: 'manager' }
    api.getMeeting.mockResolvedValue({ data: { transcript: 'x', mom: '## Key Decisions\n* Ship Friday' } })
    api.regenerateSummary.mockResolvedValue({ data: {} })
    setup('/meetings?open=minutes:m4')
    expect(await screen.findByRole('heading', { name: 'Key Decisions' })).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: /Regenerate/ }))
    expect(api.regenerateSummary).toHaveBeenCalledWith('m4')
    expect(await screen.findByText('Writing minutes…')).toBeInTheDocument()
  })

  it('does not offer an employee a way to rewrite the minutes', async () => {
    auth.userProfile = { role: 'employee' }
    api.getMeeting.mockResolvedValue({ data: { transcript: null, mom: '## Key Decisions\n* Ship Friday' } })
    setup('/meetings?open=minutes:m4')
    expect(await screen.findByRole('heading', { name: 'Key Decisions' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Regenerate/ })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Copy/ })).toBeInTheDocument()
  })

  it('lets an owner or manager ask any meeting a question from the list, and keeps the button away from employees', async () => {
    auth.userProfile = { role: 'employee' }
    const first = setup()
    await screen.findByText('Standup Monday')
    expect(screen.queryByRole('button', { name: /^Ask / })).not.toBeInTheDocument()
    first.unmount()

    auth.userProfile = { role: 'manager' }
    Element.prototype.scrollIntoView = vi.fn()   // jsdom has no scrolling
    api.chatMeeting.mockResolvedValue({ data: { response: 'Anika Rao is writing the release notes.' } })
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Ask Standup Monday' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Ask this meeting' }))
    expect(dialog.getByText('Standup Monday')).toBeInTheDocument()
    await user.type(dialog.getByRole('textbox'), 'Who has the release notes?{Enter}')
    expect(await dialog.findByText('Anika Rao is writing the release notes.')).toBeInTheDocument()
    expect(api.chatMeeting).toHaveBeenCalledWith('m4', { message: 'Who has the release notes?', history: [] })
    await user.click(dialog.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog', { name: 'Ask this meeting' })).not.toBeInTheDocument()
  })
})
