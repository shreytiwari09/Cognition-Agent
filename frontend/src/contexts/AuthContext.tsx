import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { onAuthStateChanged, onIdTokenChanged, signOut } from 'firebase/auth'
import { doc, getDoc } from 'firebase/firestore'
import { auth, firestore } from '../firebase'
import type { UserProfile } from '../types'

// The signed-in user: the Firebase user, or just the uid restored from the cached profile
interface AuthUser { uid: string }

interface AuthContextValue {
  user: AuthUser | null
  userProfile: UserProfile | null
  loading: boolean
  logout: () => Promise<void>
  refreshProfile: () => Promise<UserProfile | null>
}

const AuthContext = createContext<AuthContextValue | null>(null)

// Read cached profile synchronously — zero wait on first render
function getCachedProfile(): UserProfile | null {
  try {
    const raw = localStorage.getItem('user')
    return raw ? (JSON.parse(raw) as UserProfile) : null
  } catch {
    return null
  }
}

async function fetchProfile(uid: string): Promise<UserProfile | null> {
  const snap = await getDoc(doc(firestore, 'users', uid))
  if (!snap.exists()) return null
  // Firestore returns untyped DocumentData: this is the boundary where it is shaped into a UserProfile
  const profile = { uid, ...snap.data() } as UserProfile
  localStorage.setItem('user', JSON.stringify(profile))
  return profile
}

// Dev-only preview mode (src/dev/mock.ts) supplies a fake signed-in profile.
// Read at render time: the preview module loads after this file is imported.
const mockProfile = (): UserProfile | null => (import.meta.env.DEV ? globalThis.__MEETINGOS_MOCK_PROFILE__ || null : null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const cached = mockProfile() || getCachedProfile()

  // Start with cached values so the app renders immediately
  const [user,        setUser]        = useState<AuthUser | null>(cached ? { uid: cached.uid } : null)
  const [userProfile, setUserProfile] = useState<UserProfile | null>(cached)
  // loading=false if we already have a cached profile, true otherwise
  const [loading,     setLoading]     = useState(!cached)

  // The uid whose profile refreshProfile() loaded in this page session. A profile that only came from the
  // localStorage cache does not count: it may belong to a workspace that no longer exists
  const refreshedUid = useRef<string | null>(null)

  // Re-read the profile from Firestore, e.g. after creating/joining a company or a role change
  const refreshProfile = useCallback(async () => {
    if (!auth.currentUser) return null
    const profile = await fetchProfile(auth.currentUser.uid)
    refreshedUid.current = profile ? auth.currentUser.uid : null
    setUserProfile(profile)
    return profile
  }, [])

  useEffect(() => {
    if (mockProfile()) return
    // Fires on sign-in, sign-out and every hourly token refresh. api.js uses this cached token
    // for the first requests, before the Firebase SDK has restored the session
    const unsubToken = onIdTokenChanged(auth, async (firebaseUser) => {
      if (firebaseUser) localStorage.setItem('cognition_ext_token', await firebaseUser.getIdToken())
      else localStorage.removeItem('cognition_ext_token')
    })

    const unsubAuth = onAuthStateChanged(auth, async (firebaseUser) => {
      if (firebaseUser) {
        setUser(firebaseUser)
        // Always revalidate the cached profile so role/company changes show up
        try {
          const profile = await fetchProfile(firebaseUser.uid)
          // A demo visitor signs in anonymously before the backend creates their profile; this lookup can finish
          // after refreshProfile() loaded it, so an empty result must not wipe a profile loaded in this session.
          // A cached-only profile is not kept: demo cleanup deletes the user doc, and the visitor must go to /login
          const keep = profile === null && firebaseUser.isAnonymous && refreshedUid.current === firebaseUser.uid
          if (profile === null && !keep) localStorage.removeItem('user')
          setUserProfile(prev => (keep && prev?.uid === firebaseUser.uid ? prev : profile))
        } catch {
          // Keep the cached profile if Firestore is unreachable
        }
      } else {
        // Signed out — clear everything
        refreshedUid.current = null
        setUser(null)
        setUserProfile(null)
        localStorage.removeItem('user')
      }
      setLoading(false)
    })

    return () => { unsubToken(); unsubAuth() }
  }, [])

  const logout = async (): Promise<void> => {
    if (mockProfile()) { localStorage.removeItem('meetingos_mock'); window.location.href = '/'; return }
    await signOut(auth)
    localStorage.removeItem('user')
    localStorage.removeItem('cognition_ext_token')
    refreshedUid.current = null
    setUser(null)
    setUserProfile(null)
  }

  return (
    <AuthContext.Provider value={{ user, userProfile, loading, logout, refreshProfile }}>
      {children}
    </AuthContext.Provider>
  )
}

export const useAuth = (): AuthContextValue => {
  // The provider wraps the whole app (see App.tsx), so a missing context is a programming error
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>')
  return ctx
}
