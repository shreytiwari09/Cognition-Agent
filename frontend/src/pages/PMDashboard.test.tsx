import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import PMDashboard from './PMDashboard'
import { ToastProvider } from '../contexts/ToastContext'
import type { DemoSample, Meeting } from '../types'

const api = vi.hoisted(() => ({
  getMeetings: vi.fn(), uploadTranscript: vi.fn(), checkOverdueTasks: vi.fn(), getCompanyTeam: vi.fn(), getRunQuota: vi.fn(), getDemoSamples: vi.fn(),
}))
vi.mock('../api', () => api)
vi.mock('../components/agent/FollowupsInbox', () => ({ default: () => null }))

const auth = vi.hoisted(() => ({ isDemo: false }))
vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { uid: 'u1' }, userProfile: { uid: 'u1', name: 'Olivia', email: '', role: 'pm', companyId: 'c1', isDemo: auth.isDemo } }),
}))

const meeting = (id: string, title: string, status: Meeting['status']): Meeting => ({ id, title, status, date: '2026-01-05T09:00:00Z', task_count: 2 })
const MEETINGS: Meeting[] = [
  meeting('m1', 'Sprint planning', 'processing'), meeting('m2', 'Design review', 'executing'), meeting('m3', 'Roadmap sync', 'awaiting_approval'),
  meeting('m4', 'Standup Monday', 'completed'), meeting('m5', 'Standup Tuesday', 'completed'),
  meeting('m6', 'Vendor call', 'failed'), meeting('m7', 'Offsite prep', 'cancelled'),
]
const SAMPLES: DemoSample[] = [
  { id: 's1', title: 'Weekly engineering sync', description: 'Uses BMS.', participants: [{ name: 'Rahul Verma' }, { name: 'Sara Khan' }], transcript: 'Rahul Verma: Morning everyone, quick one today about BMS.' },
  { id: 's2', title: 'Product review', description: 'Orion beta.', participants: [{ name: 'Priya Nair' }], transcript: 'Priya Nair: Let us review the Orion beta feedback today.' },
]

function setup(path = '/pm') {
  render(<MemoryRouter initialEntries={[path]}><ToastProvider><PMDashboard /></ToastProvider></MemoryRouter>)
}
const transcriptBox = () => screen.getByPlaceholderText(/Priya: Rahul, can you finish/) as HTMLTextAreaElement
const titleBox = () => screen.getByPlaceholderText('e.g. Sprint 42 planning') as HTMLInputElement

beforeEach(() => {
  vi.clearAllMocks()
  Element.prototype.scrollIntoView = vi.fn()   // jsdom has none; the upload panel scrolls itself into view
  auth.isDemo = false
  api.getMeetings.mockResolvedValue({ data: MEETINGS })
  api.checkOverdueTasks.mockResolvedValue({ data: {} })
  api.getCompanyTeam.mockResolvedValue({ data: [] })
  api.getRunQuota.mockResolvedValue({ data: { runs_today: 2, limit: 10 } })
  api.getDemoSamples.mockResolvedValue({ data: { samples: SAMPLES } })
})

describe('PMDashboard overview', () => {
  it('puts meetings awaiting approval first, then only the latest few others', async () => {
    setup()
    const approval = await screen.findByRole('region', { name: 'Needs your approval' })
    expect(within(approval).getByText('Roadmap sync')).toBeInTheDocument()
    const recent = within(screen.getByRole('region', { name: 'Recent meetings' }))
    expect(recent.getByText('Sprint planning')).toBeInTheDocument()
    expect(recent.queryByText('Roadmap sync')).not.toBeInTheDocument()
    expect(recent.queryByText('Offsite prep')).not.toBeInTheDocument()   // sixth: it is on the Meetings page
    expect(recent.getByRole('link', { name: /All meetings/ })).toHaveAttribute('href', '/meetings')
  })

  it('lists open tasks that are late or due this week, and leaves out done and far-off ones', async () => {
    const soon = new Date(Date.now() + 2 * 86400000).toISOString().slice(0, 10)
    const task = (id: string, title: string, deadline: string | null, status: 'pending' | 'done' = 'pending') => ({ id, title, owner_name: 'anika rao', status, deadline })
    api.getMeetings.mockResolvedValue({ data: [{ ...MEETINGS[3], tasks: [
      task('a', 'Late report', '2020-01-02'), task('b', 'Ship soon', soon), task('c', 'Far away', '2999-01-01'),
      task('d', 'Already finished', '2020-01-02', 'done'), task('e', 'No date', null),
    ] }] })
    setup()
    const due = within(await screen.findByRole('region', { name: 'Due or overdue' }))
    expect(due.getAllByRole('listitem').map(li => li.textContent)).toEqual([expect.stringContaining('Late report'), expect.stringContaining('Ship soon')])
    expect(due.getByText(/^Overdue/)).toBeInTheDocument()
  })

  it('sends the meeting date with an upload, today unless changed', async () => {
    api.uploadTranscript.mockResolvedValue({ data: {} })
    setup('/pm?upload=1')
    const user = userEvent.setup()
    const date = await screen.findByLabelText('Meeting date')
    const now = new Date()
    const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
    expect(date).toHaveValue(today)
    fireEvent.change(date, { target: { value: '2026-01-05' } })
    await user.type(transcriptBox(), 'Priya: Rahul, please send the report by Friday.')
    await user.click(screen.getByRole('button', { name: /Send to the agent/ }))
    await waitFor(() => expect(api.uploadTranscript).toHaveBeenCalledWith(expect.objectContaining({ meeting_date: '2026-01-05' })))
  })
})

describe('PMDashboard upload panel', () => {
  it('disables the send button and says so when no agent runs are left today', async () => {
    api.getRunQuota.mockResolvedValue({ data: { runs_today: 10, limit: 10 } })
    setup('/pm?upload=1')
    expect(await screen.findByText(/You have used all 10 agent runs for today/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Send to the agent/ })).toBeDisabled()
    await userEvent.setup().type(transcriptBox(), 'Priya: Rahul, please send the report by Friday.')
    expect(screen.getByRole('button', { name: /Send to the agent/ })).toBeDisabled()
    expect(api.uploadTranscript).not.toHaveBeenCalled()
  })

  it('shows how many runs are left while there are some', async () => {
    setup('/pm?upload=1')
    expect(await screen.findByText('8 of 10 agent runs left today')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Send to the agent/ })).toBeEnabled()
  })

  it('shows the backend explanation on a 429 and then blocks further uploads', async () => {
    api.uploadTranscript.mockRejectedValue({ response: { status: 429, data: { detail: 'Daily agent run limit reached (10/day).' } } })
    setup('/pm?upload=1')
    await screen.findByText('8 of 10 agent runs left today')
    const user = userEvent.setup()
    await user.type(transcriptBox(), 'Priya: Rahul, please send the report by Friday.')
    await user.click(screen.getByRole('button', { name: /Send to the agent/ }))
    expect(await screen.findByText('Daily agent run limit reached (10/day).')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: /Send to the agent/ })).toBeDisabled())
    expect(screen.getByText(/You have used all 10 agent runs for today/)).toBeInTheDocument()
  })

  it('falls back to its own 429 message when the server sends none', async () => {
    api.uploadTranscript.mockRejectedValue({ response: { status: 429, data: {} } })
    setup('/pm?upload=1')
    await screen.findByText('8 of 10 agent runs left today')
    const user = userEvent.setup()
    await user.type(transcriptBox(), 'Priya: Rahul, please send the report by Friday.')
    await user.click(screen.getByRole('button', { name: /Send to the agent/ }))
    expect(await screen.findByText('You have used all of today’s agent runs. Try again tomorrow.')).toBeInTheDocument()
  })

  it('offers no sample picker in a real workspace', async () => {
    setup('/pm?upload=1')
    await screen.findByText('8 of 10 agent runs left today')
    expect(screen.queryByText('Use a sample transcript')).not.toBeInTheDocument()
    expect(api.getDemoSamples).not.toHaveBeenCalled()
  })

  it('fills the form from a sample and confirms before overwriting edits', async () => {
    auth.isDemo = true
    const confirmSpy = vi.spyOn(window, 'confirm')
    setup('/pm?upload=1')
    const user = userEvent.setup()
    const first = await screen.findByRole('button', { name: /Weekly engineering sync/ })
    await user.click(first)
    expect(titleBox().value).toBe('Weekly engineering sync')
    expect(transcriptBox().value).toBe(SAMPLES[0].transcript)
    expect(screen.getByPlaceholderText(/Rahul Verma, Priya Sharma/)).toHaveValue('Rahul Verma, Sara Khan')
    expect(first).toHaveAttribute('aria-pressed', 'true')
    expect(confirmSpy).not.toHaveBeenCalled()    // nothing was typed yet

    await user.click(first)                       // the same sample, unchanged: nothing to replace, nothing to ask
    expect(confirmSpy).not.toHaveBeenCalled()

    await user.type(transcriptBox(), ' My own addition.')
    confirmSpy.mockReturnValue(false)
    await user.click(first)                       // the same sample after editing: asks, and keeps the edit when declined
    expect(confirmSpy).toHaveBeenCalledTimes(1)
    expect(transcriptBox().value).toContain('My own addition.')

    confirmSpy.mockReturnValue(true)
    await user.click(first)                       // accepted: back to the sample's text
    expect(confirmSpy).toHaveBeenCalledTimes(2)
    expect(transcriptBox().value).toBe(SAMPLES[0].transcript)

    confirmSpy.mockClear()
    confirmSpy.mockReturnValue(false)
    await user.click(screen.getByRole('button', { name: /Product review/ }))   // another sample over a filled form also asks
    expect(confirmSpy).toHaveBeenCalledTimes(1)
    expect(titleBox().value).toBe('Weekly engineering sync')
  })
})
