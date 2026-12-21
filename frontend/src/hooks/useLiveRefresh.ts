import { useEffect, useRef } from 'react'

// Calls `refresh` every `ms` while the tab is visible, and again right away when the user comes back to the tab.
// Used where another person's action (someone accepting an invite) should show up without a manual reload.
export function useLiveRefresh(refresh: () => void, ms = 10000) {
  const latest = useRef(refresh)
  useEffect(() => { latest.current = refresh })
  useEffect(() => {
    const tick = () => { if (document.visibilityState === 'visible') latest.current() }
    const timer = setInterval(tick, ms)
    window.addEventListener('focus', tick)
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(timer)
      window.removeEventListener('focus', tick)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [ms])
}
