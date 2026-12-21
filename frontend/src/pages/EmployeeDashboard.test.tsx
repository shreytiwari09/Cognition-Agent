import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import EmployeeDashboard from './EmployeeDashboard'
import { ToastProvider } from '../contexts/ToastContext'
import type { Task } from '../types'

const api = vi.hoisted(() => ({ checkOverdueTasks: vi.fn(), decideTask: vi.fn(), getMeetings: vi.fn(), getMyTasks: vi.fn(), updateTaskProgress: vi.fn(), updateTaskStatus: vi.fn() }))
vi.mock('../api', () => api)
const auth = vi.hoisted(() => ({ user: { uid: 'u1' }, userProfile: { role: 'employee', name: 'Ravi Kumar' } as { role: string; name: string } }))
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => auth }))

const inDays = (n: number) => { const d = new Date(); d.setDate(d.getDate() + n); return d.toISOString().slice(0, 10) }
const task = (over: Partial<Task>): Task => ({
  id: 't1', meeting_id: 'm1', title: 'Fix the BMS threshold', description: 'Fix the voltage threshold on unit 4.', status: 'pending', acceptance: 'accepted',
  deadline_date: inDays(2), deadline: inDays(2), evidence_quote: 'I will fix it by Friday.', speaker: 'Ravi', confidence: 90, ...over,
} as Task)

const setup = () => render(<ToastProvider><MemoryRouter><EmployeeDashboard /></MemoryRouter></ToastProvider>)

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  auth.userProfile = { role: 'employee', name: 'Ravi Kumar' }
  api.checkOverdueTasks.mockResolvedValue({ data: {} })
  api.getMeetings.mockResolvedValue({ data: [{ id: 'm1', title: 'Sprint 1', status: 'completed', date: '2026-01-05' }] })
  api.getMyTasks.mockResolvedValue({ data: [task({}), task({ id: 't2', title: 'Late thing', deadline_date: inDays(-3), deadline: inDays(-3) })] })
})

describe('EmployeeDashboard', () => {
  it('labels every figure with what it counts, including the next deadline', async () => {
    setup()
    await screen.findByText('Fix the BMS threshold')
    for (const label of ['Tasks done', 'Open tasks', 'Overdue tasks', 'Completion rate']) expect(screen.getByText(label)).toBeInTheDocument()
    expect(screen.getByText(/of 2 tasks/)).toBeInTheDocument()
    expect(screen.getByText(/Next deadline:/)).toBeInTheDocument()
    expect(screen.getByText(/2 tasks assigned to you from meetings/)).toBeInTheDocument()
  })

  it('keeps the task line short and tucks the summary, quote and confidence behind Details', async () => {
    setup()
    const user = userEvent.setup()
    await screen.findByText('Fix the BMS threshold')
    expect(screen.queryByText('Fix the voltage threshold on unit 4.')).not.toBeInTheDocument()
    expect(screen.getAllByText('Deadline').length).toBeGreaterThan(0)
    await user.click(screen.getAllByRole('button', { name: 'Details' })[0])
    expect(screen.getAllByText(/Fix the voltage threshold|I will fix it by Friday/).length).toBeGreaterThan(0)
    expect(screen.getByText(/90% confident/)).toBeInTheDocument()
    await user.click(screen.getAllByRole('button', { name: 'Hide details' })[0])
    expect(screen.queryByText(/90% confident/)).not.toBeInTheDocument()
  })

  it('lets an employee escalate to their manager but gives the owner no manager to escalate to', async () => {
    setup()
    await screen.findByText('Fix the BMS threshold')
    expect(screen.getAllByRole('button', { name: /Escalate/ }).length).toBe(2)
    expect(screen.getByText(/escalate to your manager if you’re blocked/)).toBeInTheDocument()
  })

  it('shows the owner no escalate button and no manager wording', async () => {
    auth.userProfile = { role: 'pm', name: 'Shrey' }
    api.getMyTasks.mockResolvedValue({ data: [task({ acceptance: 'pending' })] })
    setup()
    await screen.findByText('Fix the BMS threshold')
    expect(screen.queryByRole('button', { name: /Escalate/ })).not.toBeInTheDocument()
    expect(screen.queryByText(/your manager/)).not.toBeInTheDocument()
    expect(screen.getByText(/or decline\./)).toBeInTheDocument()
  })
})
