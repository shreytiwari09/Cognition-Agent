import { useCallback, useState } from 'react'
import { signInAnonymously } from 'firebase/auth'
import { useNavigate } from 'react-router-dom'
import { startDemoSession } from '../api'
import { auth } from '../firebase'
import { useAuth } from '../contexts/AuthContext'
import { detailMessage, firebaseErrorCode } from '../lib/errors'
import type { Role } from '../types'

const ROLE_HOME: Record<Role, string> = { pm: '/pm', manager: '/pm', employee: '/employee' }

// Dev preview mode (src/dev/mock.ts) has no Firebase: the demo is a mock profile loaded on reload
const inMockMode = () => import.meta.env.DEV && !!localStorage.getItem('meetingos_mock')

export function demoErrorMessage(err: unknown): string {
  // The Anonymous provider is off in the Firebase console until someone enables it
  if (firebaseErrorCode(err) === 'auth/operation-not-allowed') return 'Demo mode is not enabled yet.'
  return detailMessage(err, 'Could not start the demo. Check your connection and try again.')
}

// "Explore the live demo": anonymous Firebase sign-in, then the backend builds a sandbox company for that user
export function useDemoStart() {
  const navigate = useNavigate()
  const { userProfile, refreshProfile, logout } = useAuth()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const start = useCallback(async () => {
    if (inMockMode()) {
      localStorage.setItem('meetingos_mock', 'demo')
      window.location.href = '/pm'
      return
    }
    // Someone who is already in a workspace goes there instead of being swapped into a sandbox
    if (userProfile?.companyId && userProfile.role) { navigate(ROLE_HOME[userProfile.role], { replace: true }); return }
    // A real account that is not in a company yet (for example one still setting up) would be replaced by the demo's
    // anonymous session, which signs it out: ask first
    const current = auth.currentUser
    if (current && !current.isAnonymous) {
      const who = current.email ? ` as ${current.email}` : ''
      if (!confirm(`You are signed in${who}. The demo uses its own temporary account, so you would be signed out first. Sign out and try the demo?`)) return
      try { await logout() } catch (err) { setError(demoErrorMessage(err)); return }
    }
    setLoading(true)
    setError('')
    try {
      // A retry after a failed setup reuses the anonymous user that is already signed in
      if (!auth.currentUser?.isAnonymous) await signInAnonymously(auth)
      await startDemoSession()
      const profile = await refreshProfile()
      if (!profile?.role) throw new Error('The demo workspace is not ready yet.')
      navigate(ROLE_HOME[profile.role], { replace: true })
    } catch (err) {
      setError(demoErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }, [navigate, refreshProfile, userProfile, logout])

  return { start, loading, error }
}
