import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import DemoButton from './DemoButton'

const m = vi.hoisted(() => ({
  signInAnonymously: vi.fn(), startDemoSession: vi.fn(), refreshProfile: vi.fn(), navigate: vi.fn(), logout: vi.fn(),
  fbAuth: { currentUser: null as { isAnonymous: boolean; email?: string } | null },
}))
vi.mock('firebase/auth', () => ({ signInAnonymously: m.signInAnonymously }))
vi.mock('../firebase', () => ({ auth: m.fbAuth }))
vi.mock('../api', () => ({ startDemoSession: m.startDemoSession }))
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ userProfile: null, refreshProfile: m.refreshProfile, logout: m.logout }) }))
vi.mock('react-router-dom', async orig => ({ ...(await orig<typeof import('react-router-dom')>()), useNavigate: () => m.navigate }))

const firebaseError = (code: string) => Object.assign(new Error(code), { code })
const setup = () => render(<MemoryRouter><DemoButton /></MemoryRouter>)

beforeEach(() => { vi.clearAllMocks(); m.fbAuth.currentUser = null; localStorage.clear() })

describe('DemoButton', () => {
  it('explains that demo mode is not enabled when anonymous sign-in is off', async () => {
    m.signInAnonymously.mockRejectedValue(firebaseError('auth/operation-not-allowed'))
    setup()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Explore the live demo' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Demo mode is not enabled yet.')
    expect(m.startDemoSession).not.toHaveBeenCalled()
    expect(m.navigate).not.toHaveBeenCalled()
    // The same alert offers a retry
    expect(screen.getByRole('button', { name: 'Try again' })).toBeEnabled()
  })

  it('signs in anonymously, starts the session, refreshes the profile and opens the dashboard', async () => {
    m.signInAnonymously.mockResolvedValue({})
    m.startDemoSession.mockResolvedValue({ data: { company_id: 'co1' } })
    m.refreshProfile.mockResolvedValue({ uid: 'u1', role: 'pm', companyId: 'co1' })
    setup()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Explore the live demo' }))
    await vi.waitFor(() => expect(m.navigate).toHaveBeenCalledWith('/pm', { replace: true }))
    expect(m.signInAnonymously).toHaveBeenCalledTimes(1)
    expect(m.startDemoSession).toHaveBeenCalledTimes(1)
  })

  it('shows the backend message when the session fails and reuses the anonymous user on retry', async () => {
    m.signInAnonymously.mockImplementation(async () => { m.fbAuth.currentUser = { isAnonymous: true } })
    m.startDemoSession.mockRejectedValueOnce({ response: { status: 409, data: { detail: 'Already in a company.' } } })
    m.startDemoSession.mockResolvedValueOnce({ data: { company_id: 'co1' } })
    m.refreshProfile.mockResolvedValue({ uid: 'u1', role: 'pm', companyId: 'co1' })
    setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Explore the live demo' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Already in a company.')
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await vi.waitFor(() => expect(m.navigate).toHaveBeenCalledWith('/pm', { replace: true }))
    expect(m.signInAnonymously).toHaveBeenCalledTimes(1)
    expect(m.startDemoSession).toHaveBeenCalledTimes(2)
  })

  it('asks a signed-in real user to sign out first, and leaves their session alone when they decline', async () => {
    m.fbAuth.currentUser = { isAnonymous: false, email: 'olivia@example.com' }
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false)
    setup()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Explore the live demo' }))
    expect(confirmSpy).toHaveBeenCalledWith(expect.stringContaining('olivia@example.com'))
    expect(m.logout).not.toHaveBeenCalled()
    expect(m.signInAnonymously).not.toHaveBeenCalled()
    expect(m.startDemoSession).not.toHaveBeenCalled()
  })

  it('signs the real user out and then starts the demo when they agree', async () => {
    m.fbAuth.currentUser = { isAnonymous: false }
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    m.logout.mockImplementation(async () => { m.fbAuth.currentUser = null })
    m.signInAnonymously.mockResolvedValue({})
    m.startDemoSession.mockResolvedValue({ data: { company_id: 'co1' } })
    m.refreshProfile.mockResolvedValue({ uid: 'u1', role: 'pm', companyId: 'co1' })
    setup()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Explore the live demo' }))
    await vi.waitFor(() => expect(m.navigate).toHaveBeenCalledWith('/pm', { replace: true }))
    expect(m.logout).toHaveBeenCalledTimes(1)
    expect(m.logout.mock.invocationCallOrder[0]).toBeLessThan(m.signInAnonymously.mock.invocationCallOrder[0])
  })
})
