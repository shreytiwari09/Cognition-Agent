import { useCallback, useEffect, useState } from 'react'
import { approveFollowups, listFollowups, runFollowups } from '../../api'
import { useToast } from '../../contexts/ToastContext'
import { detailMessage } from '../../lib/errors'
import { shortDate } from '../../lib/format'
import { Avatar, Chip, Icon } from '../ui'
import type { FollowupAction, FollowupDecision, FollowupDraft, FollowupOtherRun, FollowupRun, Tone } from '../../types'

const POLL_MS = 5000

const ACTION_META: Record<FollowupAction, { label: string; tone: Tone }> = {
  nudge:    { label: 'Nudge',    tone: 'pending' },
  escalate: { label: 'Escalate', tone: 'overdue' },
  wait:     { label: 'Wait',     tone: 'outline' },
}

type Choice = 'approve' | 'reject'

const isPending = (run: FollowupRun | null | undefined): run is FollowupRun =>
  !!run && run.status === 'awaiting_approval' && run.drafts.length > 0

// Failed while posting: the drafts can be approved again (what was already posted stays posted)
const isSendFailed = (run: FollowupRun | null | undefined): run is FollowupRun =>
  !!run && run.status === 'failed' && !!run.send_failed && run.drafts.length > 0

// One draft: the agent's message stays editable until it is posted
function DraftCard({ draft, message, choice, onMessage, onChoice }: {
  draft: FollowupDraft
  message: string
  choice: Choice | undefined
  onMessage: (text: string) => void
  onChoice: (choice: Choice) => void
}) {
  const meta = ACTION_META[draft.action] || ACTION_META.nudge
  const days = draft.days_overdue
  // "Wait" means the agent decided not to chase yet: nothing to post, so there is nothing to approve
  if (draft.action === 'wait') {
    return (
      <li className="rounded-tile border border-surface-container bg-surface-container-low p-4">
        <div className="flex flex-wrap items-center gap-2">
          <Chip tone={meta.tone}>{meta.label}</Chip>
          <p className="text-label-lg text-ink min-w-0 break-words">{draft.task_title}</p>
          {days > 0 && <Chip tone="overdue" className="ml-auto">{days} {days === 1 ? 'day' : 'days'} overdue</Chip>}
        </div>
        {draft.assignee_name && (
          <p className="flex items-center gap-2 text-body-sm text-ink-2 mt-2"><Avatar name={draft.assignee_name} size={22} />{draft.assignee_name}</p>
        )}
        <p className="text-body-sm text-ink mt-2 flex items-center gap-1.5"><Icon name="schedule" size={16} className="text-ink-2" />No follow-up needed yet.</p>
        {draft.reason && <p className="text-body-sm text-ink-2 mt-1"><b className="text-ink">Why:</b> {draft.reason}</p>}
      </li>
    )
  }
  return (
    <li className={`rounded-tile border p-4 transition-colors ${choice === 'reject' ? 'border-surface-container bg-surface-container-low opacity-70' : choice === 'approve' ? 'border-done bg-white' : 'border-surface-container bg-white'}`}>
      <div className="flex flex-wrap items-center gap-2">
        <Chip tone={meta.tone}>{meta.label}</Chip>
        <p className="text-label-lg text-ink min-w-0 break-words">{draft.task_title}</p>
        {days > 0 && <Chip tone="overdue" className="ml-auto">{days} {days === 1 ? 'day' : 'days'} overdue</Chip>}
      </div>
      {draft.assignee_name && (
        <p className="flex items-center gap-2 text-body-sm text-ink-2 mt-2"><Avatar name={draft.assignee_name} size={22} />{draft.assignee_name}</p>
      )}
      <div className="md:grid md:grid-cols-[minmax(0,1fr)_auto] md:items-end gap-3 mt-3">
      <label className="flex flex-col gap-1.5">
        <span className="eyebrow text-ink-2">Message to post</span>
        <textarea className="field min-h-[56px] resize-y" aria-label={`Message for ${draft.task_title}`} value={message} onChange={e => onMessage(e.target.value)} />
      </label>
      <div className="flex gap-2 mt-3 md:mt-0">
        <button type="button" aria-pressed={choice === 'approve'} aria-label={`Approve: ${draft.task_title}`} onClick={() => onChoice('approve')}
                className={`btn btn-sm ${choice === 'approve' ? 'btn-primary' : 'btn-outline'}`}><Icon name="check" size={16} />Approve</button>
        <button type="button" aria-pressed={choice === 'reject'} aria-label={`Reject: ${draft.task_title}`} onClick={() => onChoice('reject')}
                className={`btn btn-sm ${choice === 'reject' ? 'btn-dark' : 'btn-outline'}`}><Icon name="close" size={16} />Reject</button>
      </div>
      </div>
      {draft.reason && <p className="text-body-sm text-ink-2 mt-2"><b className="text-ink">Why:</b> {draft.reason}</p>}
    </li>
  )
}

function DraftReview({ run, onSubmitted, again = false }: { run: FollowupRun; onSubmitted: () => void; again?: boolean }) {
  const { toast } = useToast()
  const [messages, setMessages] = useState<Record<string, string>>(() => Object.fromEntries(run.drafts.map(d => [d.id, d.message])))
  const [choices, setChoices] = useState<Record<string, Choice>>({})
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  // Only drafts that would post a message need a decision; "wait" drafts are shown for information
  const actionable = run.drafts.filter(d => d.action !== 'wait')
  const approved = actionable.filter(d => choices[d.id] === 'approve').length
  const decided = Object.keys(choices).length

  // Approved with an unchanged message is a plain approve; a changed message is an edit.
  // Undecided drafts and "wait" drafts are sent as rejected, so nothing is posted for them.
  function buildDecisions(): FollowupDecision[] {
    return run.drafts.map(d => {
      if (d.action === 'wait' || choices[d.id] !== 'approve') return { draft_id: d.id, decision: 'reject' }
      const text = (messages[d.id] ?? d.message).trim()
      return text !== d.message.trim() ? { draft_id: d.id, decision: 'edit', message: text } : { draft_id: d.id, decision: 'approve' }
    })
  }

  async function submit() {
    setSubmitting(true)
    setError('')
    try {
      const res = await approveFollowups(run.run_id, buildDecisions())
      const n = res.data.posted
      toast(actionable.length === 0 ? 'Dismissed' : `Posted ${n} ${n === 1 ? 'follow-up' : 'follow-ups'} to team chat`, 'success')
      onSubmitted()
    } catch (err) {
      setError(detailMessage(err, 'Could not post the follow-ups. Your edits are kept, try again.'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div>
      <ul className="flex flex-col gap-3">
        {run.drafts.map(d => (
          <DraftCard key={d.id} draft={d} message={messages[d.id] ?? d.message} choice={choices[d.id]}
                     onMessage={text => setMessages({ ...messages, [d.id]: text })}
                     onChoice={c => setChoices({ ...choices, [d.id]: c })} />
        ))}
      </ul>
      {error && <p role="alert" className="mt-4 rounded-2xl bg-overdue-bg text-overdue px-4 py-3 text-body-sm">{error}</p>}
      <div className="flex flex-wrap items-center justify-between gap-3 mt-4">
        <p className="text-body-sm text-ink-2">
          {actionable.length > 0 ? `${approved} to post · drafts you do not approve are not posted` : 'Nothing to post. Dismiss this check to run a new one.'}
        </p>
        <div className="flex gap-2">
          {actionable.length > 0 && <button type="button" className="btn btn-secondary btn-sm"
                  onClick={() => setChoices(Object.fromEntries(actionable.map(d => [d.id, 'approve' as const])))}>Approve all</button>}
          <button type="button" className="btn btn-primary btn-sm" disabled={submitting || (actionable.length > 0 && decided === 0)} onClick={submit}>
            <Icon name={submitting ? 'progress_activity' : 'send'} size={16} className={submitting ? 'anim-spin' : ''} />
            {submitting ? 'Posting…' : actionable.length === 0 ? 'Dismiss' : again ? 'Approve again' : 'Submit decisions'}
          </button>
        </div>
      </div>
    </div>
  )
}

function pendingCopy(drafts: FollowupDraft[]): string {
  const n = drafts.filter(d => d.action !== 'wait').length
  if (n === 0) return 'The agent found overdue work but does not think anyone needs a nudge yet'
  return `${n} ${n === 1 ? 'follow-up needs' : 'follow-ups need'} your approval`
}

function lastRunSummary(run: FollowupRun): { icon: string; text: string; failed?: boolean } {
  const when = shortDate(run.created_at)
  if (run.status === 'failed') return { icon: 'error', text: `The last check on ${when} failed${run.error ? `: ${run.error}` : ''}.`, failed: true }
  if (run.drafts.length === 0) return { icon: 'task_alt', text: `No overdue work needs a nudge${when ? ` · ${when}` : ''}` }
  if (typeof run.posted === 'number') return { icon: 'task_alt', text: `Posted ${run.posted} ${run.posted === 1 ? 'follow-up' : 'follow-ups'}${when ? ` · ${when}` : ''}` }
  return { icon: 'task_alt', text: `${run.drafts.length} ${run.drafts.length === 1 ? 'draft' : 'drafts'} reviewed${when ? ` · ${when}` : ''}` }
}

export default function FollowupsInbox() {
  const { toast } = useToast()
  const [runs, setRuns] = useState<FollowupRun[] | null>(null)
  const [others, setOthers] = useState<FollowupOtherRun[]>([])
  const [loadError, setLoadError] = useState('')
  const [starting, setStarting] = useState(false)

  const load = useCallback(async () => {
    try {
      const res = await listFollowups()
      setRuns(res.data.runs)
      setOthers(res.data.other_open_runs ?? [])
      setLoadError('')
    } catch (err) {
      setLoadError(detailMessage(err, 'Could not load follow-ups.'))
    }
  }, [])

  useEffect(() => { load() }, [load])

  // Newest first, whatever order the server used
  const latest = runs && [...runs].sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))[0]
  const running = latest?.status === 'running'

  useEffect(() => {
    if (!running) return
    const t = setInterval(load, POLL_MS)
    return () => clearInterval(t)
  }, [running, load])

  async function start() {
    setStarting(true)
    try {
      await runFollowups()
      await load()
    } catch (err) {
      toast(detailMessage(err, 'Could not start the follow-up check.'), 'error')
    } finally {
      setStarting(false)
    }
  }

  const resend = isSendFailed(latest)
  const busy = starting || running || isPending(latest) || resend
  const summary = latest && !isPending(latest) && !resend && !running ? lastRunSummary(latest) : null
  const notes = [...new Set(latest?.warnings ?? [])]

  return (
    <section className="bento p-4 mb-5 anim-fade-up" aria-label="Follow-ups">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-coral-soft text-coral-deep flex items-center justify-center"><Icon name="forward_to_inbox" size={18} /></div>
          <div>
            <p className="text-label-lg text-ink">Follow-ups</p>
            <p className="text-body-sm text-ink-2">The agent drafts nudges for overdue work. Nothing is posted until you approve it.</p>
          </div>
        </div>
        <button className="btn btn-outline btn-sm" disabled={busy} onClick={start}>
          <Icon name={starting || running ? 'progress_activity' : 'play_arrow'} size={18} className={starting || running ? 'anim-spin' : ''} />
          {running ? 'Checking…' : 'Run follow-up check'}
        </button>
      </div>

      {loadError && (
        <div role="alert" className="mt-5 rounded-2xl bg-overdue-bg text-overdue px-4 py-3 text-body-sm flex items-center gap-3">
          <Icon name="error" size={18} /><span className="flex-1">{loadError}</span>
          <button className="btn btn-sm btn-outline" onClick={load}>Retry</button>
        </div>
      )}

      {running && <p role="status" className="mt-5 text-body-sm text-ink-2">Checking for overdue work. This usually takes under a minute.</p>}

      {isPending(latest) && (
        <div className="mt-5 pt-5 border-t border-surface-container">
          <p className="text-label-lg text-ink mb-3">{pendingCopy(latest.drafts)}</p>
          <DraftReview key={latest.run_id} run={latest} onSubmitted={load} />
        </div>
      )}

      {resend && (
        <div className="mt-5 pt-5 border-t border-surface-container">
          <p role="alert" className="text-label-lg text-ink mb-1 flex items-center gap-2"><Icon name="error" size={18} className="text-overdue" />Some follow-ups could not be posted</p>
          <p className="text-body-sm text-ink-2 mb-3">{latest.error ? `${latest.error} ` : ''}Messages that were already posted stay posted. Approve again to send the rest.</p>
          <DraftReview key={latest.run_id} run={latest} onSubmitted={load} again />
        </div>
      )}

      {notes.length > 0 && (
        <ul className="mt-4 flex flex-col gap-0.5" aria-label="Follow-up notes">
          {notes.map(w => <li key={w} className="text-body-sm text-ink-2">{w}</li>)}
        </ul>
      )}

      {others.length > 0 && (
        <ul className="mt-4 flex flex-col gap-1" aria-label="Other open checks">
          {others.map(o => (
            <li key={o.run_id} className="text-body-sm text-ink-2 flex items-center gap-2">
              <Icon name="hourglass_top" size={16} />
              {o.status === 'running'
                ? `A check started by ${o.started_by || 'a teammate'} is running.`
                : `A check started by ${o.started_by || 'a teammate'} is waiting for approval.`}
            </li>
          ))}
        </ul>
      )}

      {summary && (
        <p className={`mt-5 text-body-sm flex items-center gap-2 ${summary.failed ? 'text-overdue' : 'text-ink-2'}`}>
          <Icon name={summary.icon} size={16} />{summary.text}
        </p>
      )}
      {runs && runs.length === 0 && !loadError && <p className="mt-5 text-body-sm text-ink-2">No follow-up check has run yet.</p>}
    </section>
  )
}
