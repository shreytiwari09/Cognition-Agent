import { useCallback, useEffect, useReducer, useRef, useState } from 'react'
import { approveRun, cancelRun, getRun, retryRun, streamRun } from '../api'
import { detailMessage, httpStatus } from '../lib/errors'
import { initialRunView, isActive, runViewReducer } from '../lib/agentRun'
import type { RunView } from '../lib/agentRun'
import type { ApprovalDecision, RunEvent, RunInfo, RunStatus, ScoredAction } from '../types'

// How many times in a row a stream may end without the run having finished (and without new events) before we give up
const MAX_RECONNECTS = 5
const reconnectDelay = (attempt: number) => Math.min(1000 * 2 ** attempt, 8000)

export interface UseAgentRunOptions {
  // Nothing is fetched or streamed while false (e.g. a collapsed section)
  enabled?: boolean
  // Called when the run reaches a resting state (awaiting approval, done, failed, cancelled), so the page can reload tasks and minutes
  onChange?: () => void
}

export interface AgentRun {
  loading: boolean
  // The run record could not be found: the meeting predates the agent
  notFound: boolean
  // Loading the run failed (not a 404): shown with a "Try again" that calls refresh()
  loadError: string | null
  status: RunStatus | null
  run: RunInfo | null
  // The proposed actions while status is awaiting_approval
  plan: ScoredAction[] | null
  view: RunView
  // The live connection was lost and the retries ran out
  streamError: string | null
  // True while stop / retry / approve is in flight
  busy: boolean
  stop: () => Promise<void>
  retry: () => Promise<void>
  approve: (decisions: ApprovalDecision[]) => Promise<void>
  refresh: () => Promise<RunStatus | null>
  reconnect: () => void
}

export function useAgentRun(meetingId: string, { enabled = true, onChange }: UseAgentRunOptions = {}): AgentRun {
  const [view, dispatch] = useReducer(runViewReducer, undefined, initialRunView)
  const [status, setStatus] = useState<RunStatus | null>(null)
  const [run, setRun] = useState<RunInfo | null>(null)
  const [plan, setPlan] = useState<ScoredAction[] | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [notFound, setNotFound] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [streamError, setStreamError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  // Bumped to force a new stream connection (resume after a stream that ended early, or a manual reconnect)
  const [connectKey, setConnectKey] = useState(0)

  const lastSeqRef = useRef(0)
  const runNumberRef = useRef<number | null>(null)
  const replayedRef = useRef(false)
  const reconnectsRef = useRef(0)
  const reconnectTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  // Whether the previous connect-effect run saw an active run, and whether its stream already ended on its own
  const wasActiveRef = useRef(false)
  const cleanCloseRef = useRef(false)
  const abortRef = useRef<AbortController | null>(null)
  const onChangeRef = useRef(onChange)
  useEffect(() => { onChangeRef.current = onChange }, [onChange])
  useEffect(() => () => { if (reconnectTimer.current) clearTimeout(reconnectTimer.current) }, [])

  const refresh = useCallback(async (): Promise<RunStatus | null> => {
    try {
      const res = await getRun(meetingId)
      const next = res.data
      // A different run number means a fresh run (retry with no checkpoint): its seq starts over
      if (next.run && runNumberRef.current !== null && next.run.run_number !== runNumberRef.current) {
        dispatch({ type: 'reset' })
        lastSeqRef.current = 0
        replayedRef.current = false
      }
      runNumberRef.current = next.run?.run_number ?? runNumberRef.current
      setStatus(next.status)
      setRun(next.run)
      setPlan(next.plan?.actions ?? null)
      setNotFound(false)
      setLoadError(null)
      return next.status
    } catch (err) {
      if (httpStatus(err) === 404) setNotFound(true)
      else setLoadError(detailMessage(err, 'Could not load the agent run'))
      return null
    } finally {
      setLoaded(true)
    }
  }, [meetingId])

  // Being enabled loads the run. The hook belongs to one meeting: the page keys its section by meeting id.
  useEffect(() => {
    if (!enabled) return
    void refresh()
  }, [enabled, refresh])

  const handleEvent = useCallback((event: RunEvent) => {
    // Tokens are live-only and carry no resume point. Any genuinely new event means the connection is healthy.
    if (event.type !== 'token' && event.seq > lastSeqRef.current) {
      lastSeqRef.current = event.seq
      reconnectsRef.current = 0
    }
    dispatch({ type: 'event', event })
  }, [])

  // Connect while the run is active. For a run at rest, replay its stored events once so the timeline can be shown,
  // and once more when it just moved from active to rest without its stream finishing (Stop, or the page's polling
  // saw the new status first), so events after lastSeq are not lost.
  useEffect(() => {
    if (!enabled || !loaded || notFound || !status) return
    const active = isActive(status)
    const wasActive = wasActiveRef.current
    wasActiveRef.current = active
    if (!active) {
      const firstReplay = !replayedRef.current && lastSeqRef.current === 0
      const catchUp = wasActive && !cleanCloseRef.current
      cleanCloseRef.current = false
      if (!firstReplay && !catchUp) return
    } else {
      cleanCloseRef.current = false
    }
    const ctrl = new AbortController()
    abortRef.current = ctrl
    void streamRun(meetingId, {
      after: lastSeqRef.current,
      signal: ctrl.signal,
      onEvent: handleEvent,
      onError: err => setStreamError(err.message || 'The live connection was lost'),
      onClose: () => {
        if (ctrl.signal.aborted) return
        replayedRef.current = true
        if (!active) return
        // The stream ended on its own: the run either reached a resting state or the server closed it early
        cleanCloseRef.current = true
        void refresh().then(next => {
          // A failed refresh (null) says nothing about the run: treat it like a stream that ended early
          if (next === null || isActive(next)) {
            if (reconnectsRef.current < MAX_RECONNECTS) {
              const delay = reconnectDelay(reconnectsRef.current)
              reconnectsRef.current += 1
              reconnectTimer.current = setTimeout(() => setConnectKey(k => k + 1), delay)
            } else {
              setStreamError('The live connection ended before the run finished')
            }
          } else {
            reconnectsRef.current = 0
            onChangeRef.current?.()
          }
        })
      },
    })
    return () => {
      ctrl.abort()
      if (reconnectTimer.current) { clearTimeout(reconnectTimer.current); reconnectTimer.current = null }
    }
  }, [enabled, loaded, notFound, status, meetingId, connectKey, handleEvent, refresh])

  const stop = useCallback(async () => {
    setBusy(true)
    abortRef.current?.abort()
    try {
      await cancelRun(meetingId)
      setStatus('cancelled')
      dispatch({ type: 'cancelled' })   // no node or tool call is still "running", whatever the stream says next
      await refresh()
      onChangeRef.current?.()
    } catch (err) {
      if (httpStatus(err) === 409) { // the run had already ended (nothing to stop), or is still winding down: show where it is
        const next = await refresh()
        onChangeRef.current?.()
        if (next === null || isActive(next)) setConnectKey(k => k + 1)   // still going: the stream was aborted above, listen again
        return
      }
      setConnectKey(k => k + 1) // the cancel failed, so the run is still going: listen again
      throw err
    } finally {
      setBusy(false)
    }
  }, [meetingId, refresh])

  const retry = useCallback(async () => {
    setBusy(true)
    try {
      await retryRun(meetingId)
      setStreamError(null)
      reconnectsRef.current = 0
      replayedRef.current = true
      // The status change (back to processing / executing) opens the new stream
      await refresh()
      onChangeRef.current?.()
    } finally {
      setBusy(false)
    }
  }, [meetingId, refresh])

  const approve = useCallback(async (decisions: ApprovalDecision[]) => {
    setBusy(true)
    try {
      await approveRun(meetingId, decisions)
      setStreamError(null)
      reconnectsRef.current = 0
      replayedRef.current = true
      // The status change (back to processing / executing) opens the new stream
      await refresh()
      onChangeRef.current?.()
    } finally {
      setBusy(false)
    }
  }, [meetingId, refresh])

  const reconnect = useCallback(() => {
    setStreamError(null)
    reconnectsRef.current = 0
    void refresh().then(() => setConnectKey(k => k + 1))
  }, [refresh])

  return { loading: !loaded, notFound, loadError, status, run, plan: plan ?? view.plan, view, streamError, busy, stop, retry, approve, refresh, reconnect }
}
