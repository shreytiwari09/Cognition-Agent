import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AuthProvider, useAuth } from './AuthContext'

const m = vi.hoisted(() => ({
  authCb: null as null | ((u: unknown) => Promise<void>),
  getDoc: vi.fn(),
  fbAuth: { currentUser: null as null | { uid: string; isAnonymous: boolean } },
}))
vi.mock('../firebase', () => ({ auth: m.fbAuth, firestore: {} }))
vi.mock('firebase/auth', () => ({
  onIdTokenChanged: vi.fn(() => () => {}),
  onAuthStateChanged: vi.fn((_auth: unknown, cb: (u: unknown) => Promise<void>) => { m.authCb = cb; return () => {} }),
  signOut: vi.fn(),
}))
vi.mock('firebase/firestore', () => ({ doc: vi.fn((_db: unknown, _c: string, uid: string) => uid), getDoc: m.getDoc }))

const profileDoc = { exists: () => true, data: () => ({ name: 'Demo Owner', role: 'pm', companyId: 'co1', isDemo: true }) }
const missingDoc = { exists: () => false, data: () => undefined }
const anon = { uid: 'anon1', isAnonymous: true }

function Probe() {
  const { userProfile, refreshProfile } = useAuth()
  return <><p>{userProfile ? `profile:${userProfile.companyId}` : 'no profile'}</p><button onClick={() => { refreshProfile() }}>refresh</button></>
}
const mount = () => render(<AuthProvider><Probe /></AuthProvider>)

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  m.authCb = null
  m.fbAuth.currentUser = null
})

describe('AuthProvider and anonymous demo visitors', () => {
  it('keeps a profile that refreshProfile loaded in this session when a late lookup finds nothing', async () => {
    let resolveListener: (doc: typeof missingDoc) => void = () => {}
    // The listener's lookup (first call) is slow; refreshProfile's lookup (second call) finds the new profile
    m.getDoc.mockImplementationOnce(() => new Promise(r => { resolveListener = r }))
    m.getDoc.mockResolvedValueOnce(profileDoc)
    mount()
    m.fbAuth.currentUser = anon
    let listener: Promise<void> = Promise.resolve()
    act(() => { listener = m.authCb!(anon) })
    await userEvent.setup().click(screen.getByRole('button', { name: 'refresh' }))
    expect(await screen.findByText('profile:co1')).toBeInTheDocument()

    await act(async () => { resolveListener(missingDoc); await listener })
    expect(screen.getByText('profile:co1')).toBeInTheDocument()
  })

  it('clears a profile that only came from the localStorage cache when the user doc is gone', async () => {
    localStorage.setItem('user', JSON.stringify({ uid: 'anon1', name: 'Demo Owner', role: 'pm', companyId: 'co1', isDemo: true }))
    m.getDoc.mockResolvedValue(missingDoc)
    mount()
    // The cached profile renders first
    expect(screen.getByText('profile:co1')).toBeInTheDocument()
    m.fbAuth.currentUser = anon
    await act(async () => { await m.authCb!(anon) })
    await waitFor(() => expect(screen.getByText('no profile')).toBeInTheDocument())
    expect(localStorage.getItem('user')).toBeNull()
  })
})
