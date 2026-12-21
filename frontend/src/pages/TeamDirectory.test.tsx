import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import TeamDirectory from './TeamDirectory'

const api = vi.hoisted(() => ({ getCompanyDirectory: vi.fn() }))
vi.mock('../api', () => api)
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ userProfile: { uid: 'u-ravi', role: 'employee' } }) }))

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  api.getCompanyDirectory.mockResolvedValue({ data: [
    { uid: 'u-owner', name: 'Olivia Owner', role: 'pm', jobTitle: 'Founder' },
    { uid: 'u-asha', name: 'Asha', role: 'manager', jobTitle: 'Engineering Manager', department: 'Engineering' },
    { uid: 'u-ravi', name: 'Ravi', role: 'employee', jobTitle: 'Firmware Engineer', managerId: 'u-asha' },
  ] })
})

describe('TeamDirectory (the employee Team tab)', () => {
  it('lists who is on the team and who they report to, marks the reader, and shows no tasks', async () => {
    render(<TeamDirectory />)
    expect(await screen.findByText('Olivia Owner')).toBeInTheDocument()
    expect(screen.getByText('(you)')).toBeInTheDocument()
    expect(screen.getByText(/Firmware Engineer, Team of Asha/)).toBeInTheDocument()
    expect(screen.queryByText(/open|overdue|No tasks/i)).not.toBeInTheDocument()
  })

  it('draws the hierarchy with the owner on top and employees under their manager, still without task counts', async () => {
    render(<TeamDirectory />)
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Hierarchy' }))
    const chart = within(screen.getByLabelText('Team hierarchy'))
    const manager = chart.getByText('Asha').closest('li')!
    expect(within(manager).getByText('Ravi')).toBeInTheDocument()
    expect(within(chart.getByText('Olivia Owner').closest('li')!).getByText('Asha')).toBeInTheDocument()
    expect(screen.queryByText(/No tasks yet/)).not.toBeInTheDocument()
  })
})
