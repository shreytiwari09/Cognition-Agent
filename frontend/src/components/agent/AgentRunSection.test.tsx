import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import AgentRunSection from './AgentRunSection'

const hook = vi.hoisted(() => ({ useAgentRun: vi.fn() }))
vi.mock('../../hooks/useAgentRun', () => hook)
vi.mock('../../api', () => ({}))
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast: vi.fn() }) }))

describe('AgentRunSection load error', () => {
  it('shows a pending state on "Try again" until the reload finishes', async () => {
    let finish: () => void = () => {}
    const refresh = vi.fn(() => new Promise<null>(resolve => { finish = () => resolve(null) }))
    hook.useAgentRun.mockReturnValue({ loading: false, notFound: false, loadError: 'Could not load the agent run', status: null, refresh })
    render(<AgentRunSection meetingId="m1" meetingStatus="processing" teamMembers={[]} onReload={() => {}} />)

    const button = screen.getByRole('button', { name: 'Try again' })
    await userEvent.click(button)
    const pending = screen.getByRole('button', { name: /Trying again/ })
    expect(pending).toBeDisabled()
    expect(refresh).toHaveBeenCalledTimes(1)
    await act(async () => { finish() })
    expect(screen.getByRole('button', { name: 'Try again' })).toBeEnabled()
  })
})
