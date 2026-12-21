import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import RiskList from './RiskList'
import { ToastProvider } from '../contexts/ToastContext'
import type { Risk, TeamMember } from '../types'

const api = vi.hoisted(() => ({ updateRisk: vi.fn(), addMeetingTask: vi.fn() }))
vi.mock('../api', () => api)

const team: TeamMember[] = [{ uid: 'u-ravi', name: 'Ravi', role: 'employee' }, { uid: 'u-asha', name: 'Asha', role: 'manager' }]
const risks: Risk[] = [
  { title: 'Sensor noise', description: 'Nobody owns it', severity: 'high', mitigation: 'Ask hardware' },
  { title: 'Vendor slip', severity: 'low', status: 'resolved', resolved_by: 'Asha', owner_uid: 'u-asha', owner_name: 'Asha' },
]
const onChanged = vi.fn()
const setup = (canAct = true) => render(<ToastProvider><RiskList risks={risks} meetingId="m1" teamMembers={team} canAct={canAct} onChanged={onChanged} /></ToastProvider>)
const card = (name: string) => within(screen.getByRole('article', { name: `Risk: ${name}` }))

beforeEach(() => {
  vi.clearAllMocks()
  api.updateRisk.mockResolvedValue({ data: {} })
  api.addMeetingTask.mockResolvedValue({ data: {} })
})

describe('RiskList', () => {
  it('flags an open risk with no owner and quiets a resolved one', () => {
    setup()
    expect(screen.getByText('1 open')).toBeInTheDocument()
    expect(card('Sensor noise').getAllByText('Open').length).toBeGreaterThan(0)
    expect(card('Sensor noise').getByLabelText('Owner of Sensor noise')).toHaveValue('')
    expect(card('Vendor slip').getAllByText('Resolved').length).toBeGreaterThan(0)
    expect(card('Vendor slip').getByLabelText('Owner of Vendor slip')).toHaveValue('u-asha')
  })

  it('lets a manager assign an owner, start handling, resolve and reopen', async () => {
    setup()
    const user = userEvent.setup()
    await user.selectOptions(card('Sensor noise').getByLabelText('Owner of Sensor noise'), 'u-ravi')
    expect(api.updateRisk).toHaveBeenLastCalledWith('m1', 0, { owner_uid: 'u-ravi' })
    await user.click(card('Sensor noise').getByRole('button', { name: 'Handling' }))
    expect(api.updateRisk).toHaveBeenLastCalledWith('m1', 0, { status: 'mitigating' })
    await user.click(card('Sensor noise').getByRole('button', { name: 'Resolved' }))
    expect(api.updateRisk).toHaveBeenLastCalledWith('m1', 0, { status: 'resolved' })
    await user.click(card('Vendor slip').getByRole('button', { name: 'Open' }))
    expect(api.updateRisk).toHaveBeenLastCalledWith('m1', 1, { status: 'open' })
    expect(onChanged).toHaveBeenCalledTimes(4)
  })

  it('turns a risk into a task for a chosen person, and marks the risk as being handled', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(card('Sensor noise').getByRole('button', { name: /Create task/ }))
    const make = card('Sensor noise').getAllByRole('button', { name: /Create task/ })[1]
    expect(make).toBeDisabled()   // nobody chosen yet
    await user.selectOptions(card('Sensor noise').getByLabelText('Give the task to'), 'u-ravi')
    await user.click(make)
    expect(api.addMeetingTask).toHaveBeenCalledWith('m1', expect.objectContaining({ title: 'Mitigate: Sensor noise', assignee: 'u-ravi', risk_index: 0 }))
    expect(api.updateRisk).toHaveBeenCalledWith('m1', 0, { owner_uid: 'u-ravi', status: 'mitigating' })
  })

  it('shows the alert but no actions to someone who cannot act on it', () => {
    setup(false)
    expect(card('Sensor noise').getByText('Open')).toBeInTheDocument()
    expect(card('Sensor noise').getByText('No owner yet')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Resolved' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Owner of Sensor noise')).not.toBeInTheDocument()
  })
})
