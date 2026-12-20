import { useCallback, useEffect, useState } from 'react'
import { checkOverdueTasks, getMeetings } from '../api'
import { useAuth } from '../contexts/AuthContext'
import { detailMessage } from '../lib/errors'
import type { Meeting } from '../types'

// The meeting list, refreshed quietly: every 5s while the agent is working, else every 20s
export function useMeetings({ checkOverdue = false } = {}) {
  const { user } = useAuth()
  const [meetings, setMeetings] = useState<Meeting[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const fetchMeetings = useCallback(async () => {
    try {
      const res = await getMeetings()
      setMeetings(res.data)
      setError('')
    } catch (err) {
      setError(detailMessage(err, 'Failed to load meetings.'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!user) return
    if (checkOverdue) checkOverdueTasks().catch(() => {}).finally(fetchMeetings)
    else void fetchMeetings()
  }, [user, checkOverdue, fetchMeetings])

  useEffect(() => {
    if (!user) return
    const working = meetings.some(m => m.status === 'processing' || m.status === 'executing')
    const interval = setInterval(fetchMeetings, working ? 5000 : 20000)
    return () => clearInterval(interval)
  }, [meetings, user, fetchMeetings])

  const refresh = useCallback(() => { setLoading(true); void fetchMeetings() }, [fetchMeetings])
  return { meetings, loading, error, refresh, fetchMeetings }
}
