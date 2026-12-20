import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import CalendarPage from './CalendarPage'
import { toDayKey } from '../lib/format'

const api = vi.hoisted(() => ({ getMeetings: vi.fn(), checkOverdueTasks: vi.fn() }))
vi.mock('../api', () => api)
const auth = vi.hoisted(() => ({ user: { uid: 'u1' } }))
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => auth }))

describe('CalendarPage', () => {
  it('puts meetings and deadlines on their days and opens the meeting on click', async () => {
    const now = new Date()
    const tenth = toDayKey(new Date(now.getFullYear(), now.getMonth(), 10))
    const twelfth = toDayKey(new Date(now.getFullYear(), now.getMonth(), 12))
    api.getMeetings.mockResolvedValue({ data: [{ id: 'm1', title: 'Sprint planning', status: 'completed', date: `${tenth}T00:00:00+00:00`,
      tasks: [{ id: 't1', title: 'Ship it', owner_name: 'anika rao', status: 'pending', deadline: twelfth }, { id: 't2', title: 'Someday', status: 'pending', deadline: 'next week' }] }] })
    render(<MemoryRouter><Routes><Route path="/" element={<CalendarPage />} /><Route path="/meeting/:id" element={<p>Meeting page</p>} /></Routes></MemoryRouter>)

    const meeting = await screen.findByRole('link', { name: 'Meeting: Sprint planning' })
    const deadline = screen.getByRole('link', { name: 'Task deadline: Ship it · Anika Rao' })
    expect(meeting.closest('[data-day]')).toHaveAttribute('data-day', tenth)
    expect(deadline.closest('[data-day]')).toHaveAttribute('data-day', twelfth)
    expect(meeting.className).not.toBe(deadline.className)
    expect(screen.queryByText('Someday')).not.toBeInTheDocument()

    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Next month' }))
    expect(screen.getByRole('status')).toHaveTextContent('No meetings or deadlines')
    await user.click(screen.getByRole('button', { name: 'Today' }))
    await user.click(screen.getByRole('link', { name: 'Task deadline: Ship it · Anika Rao' }))
    expect(screen.getByText('Meeting page')).toBeInTheDocument()
  })
})
