import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import Login from './Login'

const m = vi.hoisted(() => ({
  sendPasswordResetEmail: vi.fn(), signInWithPopup: vi.fn(), providerParams: [] as unknown[],
  fbAuth: { currentUser: null },
}))
vi.mock('firebase/auth', () => ({
  createUserWithEmailAndPassword: vi.fn(), signInWithEmailAndPassword: vi.fn(), sendEmailVerification: vi.fn(),
  sendPasswordResetEmail: m.sendPasswordResetEmail, signInWithPopup: m.signInWithPopup,
  GoogleAuthProvider: class { setCustomParameters(p: unknown) { m.providerParams.push(p) } }, getAdditionalUserInfo: vi.fn(), signOut: vi.fn(),
  onAuthStateChanged: () => () => {},
}))
vi.mock('firebase/firestore', () => ({ doc: vi.fn(), setDoc: vi.fn(), getDoc: vi.fn(), serverTimestamp: vi.fn() }))
vi.mock('../firebase', () => ({ auth: m.fbAuth, firestore: {} }))
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ refreshProfile: vi.fn() }) }))
vi.mock('../components/DemoButton', () => ({ default: () => null }))

const firebaseError = (code: string) => Object.assign(new Error(code), { code })
const setup = () => render(<MemoryRouter><Login /></MemoryRouter>)

beforeEach(() => { vi.clearAllMocks() })

describe('Login: forgot password', () => {
  it('asks for an email address first', async () => {
    setup()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Forgot password?' }))
    expect(await screen.findByText(/Type your email address above/)).toBeInTheDocument()
    expect(m.sendPasswordResetEmail).not.toHaveBeenCalled()
  })

  it('sends a reset link to the typed address and says so', async () => {
    m.sendPasswordResetEmail.mockResolvedValue(undefined)
    setup()
    const user = userEvent.setup()
    await user.type(screen.getByPlaceholderText('you@company.com'), 'priya@example.com')
    await user.click(screen.getByRole('button', { name: 'Forgot password?' }))
    expect(m.sendPasswordResetEmail).toHaveBeenCalledWith(m.fbAuth, 'priya@example.com')
    expect(await screen.findByText(/we sent a link to reset the password/)).toBeInTheDocument()
  })

  it('gives the same answer for an address with no account', async () => {
    m.sendPasswordResetEmail.mockRejectedValue(firebaseError('auth/user-not-found'))
    setup()
    const user = userEvent.setup()
    await user.type(screen.getByPlaceholderText('you@company.com'), 'nobody@example.com')
    await user.click(screen.getByRole('button', { name: 'Forgot password?' }))
    expect(await screen.findByText(/we sent a link to reset the password/)).toBeInTheDocument()
  })

  it('shows other failures, such as an invalid address', async () => {
    m.sendPasswordResetEmail.mockRejectedValue(firebaseError('auth/invalid-email'))
    setup()
    const user = userEvent.setup()
    await user.type(screen.getByPlaceholderText('you@company.com'), 'not-an-email')
    await user.click(screen.getByRole('button', { name: 'Forgot password?' }))
    expect(await screen.findByText('Invalid email address.')).toBeInTheDocument()
  })
})

describe('Login: Google account choice', () => {
  it('always asks Google which account to use, so logging out and in again does not reuse the old one', async () => {
    m.signInWithPopup.mockRejectedValue(firebaseError('auth/popup-closed-by-user'))
    vi.spyOn(console, 'error').mockImplementation(() => {})
    setup()
    await userEvent.setup().click(screen.getByRole('button', { name: /Sign in with Google/ }))
    expect(m.providerParams).toContainEqual({ prompt: 'select_account' })
  })
})

describe('Login: Google sign-in problems are shown, not swallowed', () => {
  it('tells the user when the Google window closed early', async () => {
    m.signInWithPopup.mockRejectedValue(firebaseError('auth/popup-closed-by-user'))
    vi.spyOn(console, 'error').mockImplementation(() => {})
    setup()
    await userEvent.setup().click(screen.getByRole('button', { name: /Sign in with Google/ }))
    expect(await screen.findByText(/The Google window closed before sign-in finished/)).toBeInTheDocument()
  })
})
