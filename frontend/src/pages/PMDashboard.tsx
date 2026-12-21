import { useEffect, useMemo, useRef, useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { uploadTranscript, getCompanyTeam, getRunQuota, getDemoSamples } from '../api'
import { detailText, httpStatus } from '../lib/errors'
import { useAuth } from '../contexts/AuthContext'
import { useToast } from '../contexts/ToastContext'
import { useMeetings } from '../hooks/useMeetings'
import OnboardingChecklist from '../components/OnboardingChecklist'
import FollowupsInbox from '../components/agent/FollowupsInbox'
import MeetingCard from '../components/MeetingCard'
import ErrorBanner from '../components/ErrorBanner'
import type { ChecklistAction } from '../components/OnboardingChecklist'
import { Chip, EmptyState, Icon, Loading, SectionHeader } from '../components/ui'
import { DEPARTMENTS, dayDate, dayKey, relativeDay, titleCase, toDayKey } from '../lib/format'
import type { DemoSample, Quota, TeamMember } from '../types'

interface UploadForm {
  title: string
  department: string
  participants: string
  transcript: string
  team_manager_id: string
  duration: string
  meeting_date: string
}

const emptyForm = (): UploadForm => ({ title: '', department: '', participants: '', transcript: '', team_manager_id: '', duration: '', meeting_date: toDayKey(new Date()) })
const RECENT = 5
const DUE_SHOWN = 8

function UploadPanel({ isOwner, isDemo, managers, onClose, onUploaded }: {
  isOwner: boolean
  isDemo: boolean
  managers: TeamMember[]
  onClose: () => void
  onUploaded: () => void
}) {
  const { toast } = useToast()
  const [form, setForm] = useState(emptyForm)
  const [submitting, setSubmitting] = useState(false)
  const [quota, setQuota] = useState<Quota | null>(null)
  const [samples, setSamples] = useState<DemoSample[]>([])
  const [sampleId, setSampleId] = useState('')
  const runsLeft = quota ? Math.max(0, quota.limit - quota.runs_today) : null
  const set = (key: keyof UploadForm) => (e: ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setForm({ ...form, [key]: e.target.value })
  const dirty = form.transcript.trim().length > 0
  const panelRef = useRef<HTMLFormElement>(null)

  // The form opens at the top of the page: bring it into view and put the cursor in it
  useEffect(() => {
    panelRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    panelRef.current?.querySelector('input')?.focus({ preventScroll: true })
  }, [])

  // How many agent runs are left today (a quiet failure just hides the line), and the sample transcripts for demo workspaces
  useEffect(() => {
    getRunQuota().then(res => setQuota(res.data)).catch(() => {})
    if (isDemo) getDemoSamples().then(res => setSamples(res.data.samples)).catch(() => {})
  }, [isDemo])

  function pickSample(sample: DemoSample) {
    const participants = sample.participants.map(p => p.name).join(', ')
    const unchanged = form.title === sample.title && form.participants === participants && form.transcript === sample.transcript
    if (sampleId === sample.id && unchanged) return   // already showing exactly this sample: nothing to replace
    // Anything typed (or edited after picking a sample, even this same one) is lost, so ask first
    if (dirty && !confirm('Replace the transcript you were writing with this sample?')) return
    setSampleId(sample.id)
    setForm({ ...form, title: sample.title, participants, transcript: sample.transcript })
  }

  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  function close() {
    if (!dirty || confirm('Discard the transcript you were writing?')) onClose()
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (runsLeft === 0) return
    if (form.transcript.trim().length < 20) return toast('Paste a transcript of at least a few lines.', 'warning')
    setSubmitting(true)
    try {
      const participants = form.participants.split(',').map(p => p.trim()).filter(Boolean).map(name => ({ name }))
      await uploadTranscript({
        title: form.title.trim() || 'Untitled Meeting', department: form.department.trim() || 'General',
        transcript: form.transcript, participants, team_manager_id: form.team_manager_id || null,
        duration_minutes: Number(form.duration) > 0 ? Math.round(Number(form.duration)) : null,
        meeting_date: form.meeting_date || toDayKey(new Date()),
      })
      toast('Meeting uploaded. The meeting agent is processing it now.', 'success')
      setForm(emptyForm())
      onUploaded()
    } catch (err) {
      // A 429 carries the backend's own explanation of the daily limit
      const limitFallback = httpStatus(err) === 429 ? 'You have used all of today’s agent runs. Try again tomorrow.' : ''
      toast(detailText(err) || limitFallback || 'Upload failed. Check your connection.', httpStatus(err) === 429 ? 'warning' : 'error')
      if (httpStatus(err) === 429) setQuota(q => q && { ...q, runs_today: q.limit })
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <form ref={panelRef} onSubmit={submit} className="bento p-6 sm:p-8 mb-8 anim-fade-up scroll-mt-24">
      <div className="flex items-start justify-between gap-4 pb-5 mb-6 border-b border-surface-container">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-full bg-coral-soft text-coral-deep flex items-center justify-center"><Icon name="upload_file" /></div>
          <div>
            <p className="text-headline-sm text-ink">Upload a transcript</p>
            <p className="text-body-sm text-ink-2">The meeting agent extracts tasks, decisions and risks, each backed by a quote.</p>
          </div>
        </div>
        <button type="button" onClick={close} className="btn btn-ghost btn-sm" aria-label="Close"><Icon name="close" size={18} /></button>
      </div>
      {isDemo && samples.length > 0 && (
        <div className="mb-6">
          <p className="eyebrow text-ink-2 mb-2">Use a sample transcript</p>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {samples.map(sm => (
              <button key={sm.id} type="button" onClick={() => pickSample(sm)} aria-pressed={sampleId === sm.id}
                      className={`text-left rounded-tile border p-4 transition-colors hover:bg-surface-container-low ${sampleId === sm.id ? 'border-coral bg-coral-wash' : 'border-surface-container bg-white'}`}>
                <span className="block text-label-lg text-ink">{sm.title}</span>
                <span className="block text-body-sm text-ink-2 mt-1">{sm.description}</span>
              </button>
            ))}
          </div>
        </div>
      )}
      <div className={`grid grid-cols-1 gap-4 ${isOwner ? 'md:grid-cols-3' : 'md:grid-cols-2'}`}>
        <label className="flex flex-col gap-1.5">
          <span className="eyebrow text-ink-2">Meeting title</span>
          <input className="field" value={form.title} onChange={set('title')} placeholder="e.g. Sprint 42 planning" />
        </label>
        <label className="flex flex-col gap-1.5">
          <span className="eyebrow text-ink-2">Department</span>
          <input className="field" list="upload-departments" value={form.department} onChange={set('department')} placeholder="e.g. Engineering" />
          <datalist id="upload-departments">{DEPARTMENTS.map(d => <option key={d} value={d} />)}</datalist>
        </label>
        {isOwner && (
          <label className="flex flex-col gap-1.5">
            <span className="eyebrow text-ink-2">Team</span>
            <select className="field" value={form.team_manager_id} onChange={set('team_manager_id')}>
              <option value="">Company-wide (owners and attendees)</option>
              {managers.map(m => <option key={m.uid} value={m.uid}>Team of {m.name}</option>)}
            </select>
          </label>
        )}
      </div>
      <div className="grid grid-cols-1 md:grid-cols-[1fr_180px_180px] gap-4 mt-4">
      <label className="flex flex-col gap-1.5">
        <span className="eyebrow text-ink-2">Participants <span className="normal-case tracking-normal font-medium text-ink-3">· full names as in your team, comma-separated</span></span>
        <input className="field" value={form.participants} onChange={set('participants')} placeholder="Rahul Verma, Priya Sharma, Anika Rao" />
      </label>
      <label className="flex flex-col gap-1.5">
        <span className="eyebrow text-ink-2">Meeting date</span>
        <input className="field" type="date" max={toDayKey(new Date())} value={form.meeting_date} onChange={set('meeting_date')} />
      </label>
      <label className="flex flex-col gap-1.5">
        <span className="eyebrow text-ink-2">Length <span className="normal-case tracking-normal font-medium text-ink-3">· minutes</span></span>
        <input className="field" type="number" min="1" max="600" value={form.duration} onChange={set('duration')} placeholder="Auto" />
      </label>
      </div>
      <label className="flex flex-col gap-1.5 mt-4">
        <span className="eyebrow text-ink-2">Transcript</span>
        <textarea className="field min-h-[180px] resize-y leading-relaxed" value={form.transcript} onChange={set('transcript')}
                  placeholder={'Priya: Rahul, can you finish the Stripe webhooks by Friday?\nRahul: Yes, I will have it done by Friday.'} />
      </label>
      <div className="flex flex-wrap items-center justify-end gap-x-4 gap-y-2.5 mt-6">
        {quota && (
          <p role="status" className={`text-body-sm mr-auto ${runsLeft === 0 ? 'text-overdue' : 'text-ink-2'}`}>
            {runsLeft === 0
              ? `You have used all ${quota.limit} agent runs for today. The limit resets tomorrow, so upload this transcript then.`
              : `${runsLeft} of ${quota.limit} agent runs left today`}
          </p>
        )}
        <button type="button" onClick={close} className="btn btn-secondary">Cancel</button>
        <button type="submit" disabled={submitting || runsLeft === 0} className="btn btn-primary">
          <Icon name={submitting ? 'progress_activity' : 'auto_awesome'} size={18} className={submitting ? 'anim-spin' : ''} />
          {submitting ? 'Uploading…' : 'Send to the agent'}
        </button>
      </div>
    </form>
  )
}

// One figure with its label and what it means, as its own card
function Kpi({ label, value, unit, sub, tone }: { label: string; value: number | string; unit?: string; sub: string; tone?: 'coral' | 'overdue' | 'done' }) {
  const color = tone === 'coral' ? 'text-action-ink' : tone === 'overdue' ? 'text-overdue' : tone === 'done' ? 'text-done' : 'text-ink'
  return (
    <div className="bento p-4">
      <p className="text-label-md text-ink-2">{label}</p>
      <p className={`text-headline-lg tabular-nums mt-1 ${color}`}>{value}{unit && <span className="text-body-md font-normal text-ink-2 ml-1.5">{unit}</span>}</p>
      <p className="text-[12px] text-ink-2 mt-1 leading-snug">{sub}</p>
    </div>
  )
}

interface Workload { name: string; done: number; open: number; late: number }

// Who carries how much, as stacked horizontal bars: finished, on track, late or escalated
function WorkloadChart({ rows }: { rows: Workload[] }) {
  const max = Math.max(1, ...rows.map(r => r.done + r.open + r.late))
  return (
    <div className="bento p-5 h-full">
      <div className="flex items-center justify-between gap-3 mb-4">
        <h2 className="text-headline-sm text-ink">Workload by person</h2>
        <div className="flex flex-wrap gap-3 text-[12px] text-ink-2">
          <span className="flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-sm bg-done" />Done</span>
          <span className="flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-sm bg-ink-3" />On track</span>
          <span className="flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-sm bg-overdue" />Late or escalated</span>
        </div>
      </div>
      {rows.length === 0 ? <p className="text-body-md text-ink-3">No tasks have been assigned yet.</p> : (
        <ul className="flex flex-col gap-3">
          {rows.map(r => {
            const total = r.done + r.open + r.late
            return (
              <li key={r.name} className="grid grid-cols-[7rem_minmax(0,1fr)_3.5rem] items-center gap-3" title={`${r.name}: ${r.done} done, ${r.open} on track, ${r.late} late or escalated`}>
                <span className="text-body-sm text-ink truncate">{r.name}</span>
                <span className="flex h-3 rounded-full overflow-hidden bg-surface-container" style={{ width: `${(total / max) * 100}%`, minWidth: '0.75rem' }}>
                  {r.done > 0 && <span className="bg-done" style={{ flex: r.done }} />}
                  {r.open > 0 && <span className="bg-ink-3" style={{ flex: r.open }} />}
                  {r.late > 0 && <span className="bg-overdue" style={{ flex: r.late }} />}
                </span>
                <span className="text-[12px] text-ink-2 tabular-nums text-right">{total} task{total === 1 ? '' : 's'}</span>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

// Where every task stands, as a ring with the total in the middle
function StatusRing({ done, open, late, escalated }: { done: number; open: number; late: number; escalated: number }) {
  const total = done + open + late + escalated
  const parts = [
    { label: 'Done', n: done, cls: 'stroke-done', dot: 'bg-done' },
    { label: 'On track', n: open, cls: 'stroke-ink-3', dot: 'bg-ink-3' },
    { label: 'Overdue', n: late, cls: 'stroke-overdue', dot: 'bg-overdue' },
    { label: 'Escalated', n: escalated, cls: 'stroke-escalated', dot: 'bg-escalated' },
  ]
  let offset = 25   // start at 12 o'clock
  return (
    <div className="bento p-5 h-full">
      <h2 className="text-headline-sm text-ink mb-4">Task status</h2>
      <div className="flex items-center gap-5">
        <div className="relative w-32 h-32 shrink-0">
          <svg viewBox="0 0 36 36" className="w-full h-full -rotate-0" role="img" aria-label={`${total} tasks: ${done} done, ${open} on track, ${late} overdue, ${escalated} escalated`}>
            <circle cx="18" cy="18" r="15.9155" fill="none" strokeWidth="4" className="stroke-surface-container" />
            {total > 0 && parts.filter(p => p.n > 0).map(p => {
              const pct = (p.n / total) * 100
              const el = <circle key={p.label} cx="18" cy="18" r="15.9155" fill="none" strokeWidth="4" className={p.cls} strokeDasharray={`${pct} ${100 - pct}`} strokeDashoffset={offset} />
              offset -= pct
              return el
            })}
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-headline-md text-ink tabular-nums leading-none">{total}</span>
            <span className="text-[12px] text-ink-2">tasks</span>
          </div>
        </div>
        <ul className="flex flex-col gap-1.5 text-body-sm min-w-0">
          {parts.map(p => (
            <li key={p.label} className="flex items-center gap-2"><span className={`w-2.5 h-2.5 rounded-sm shrink-0 ${p.dot}`} /><span className="text-ink-2">{p.label}</span><span className="text-ink tabular-nums ml-auto pl-3">{p.n}</span></li>
          ))}
        </ul>
      </div>
    </div>
  )
}

export default function PMDashboard() {
  const { meetings, loading, error, refresh, fetchMeetings } = useMeetings({ checkOverdue: true })
  const [team, setTeam] = useState<TeamMember[]>([])
  const [params, setParams] = useSearchParams()
  const showUpload = params.get('upload') === '1'
  const navigate = useNavigate()
  const { user, userProfile } = useAuth()
  // The signed-in user is known before this page renders (see ProtectedRoute)
  const [dismissed, setDismissed] = useState(() => {
    try { return localStorage.getItem(`onboarding_dismissed_${user?.uid}`) === '1' } catch { return false }
  })
  const isOwner = userProfile?.role === 'pm'

  useEffect(() => {
    if (!user) return
    getCompanyTeam().then(res => setTeam(res.data)).catch(() => {})
  }, [user])

  const setUpload = (open: boolean) => setParams(open ? { upload: '1' } : {}, { replace: true })
  const awaiting = meetings.filter(m => m.status === 'awaiting_approval')
  const recent = meetings.filter(m => m.status !== 'awaiting_approval').slice(0, RECENT)
  const allTasks = meetings.flatMap(m => m.tasks || [])
  const doneTasks = allTasks.filter(t => t.status === 'done').length
  const openTasks = allTasks.length - doneTasks
  const riskMeetings = meetings.filter(m => (m.open_risk_count ?? 0) > 0)
  const openRisks = riskMeetings.reduce((s, m) => s + (m.open_risk_count ?? 0), 0)
  const managers = team.filter(m => m.role === 'manager')

  // Open tasks that are late or due within a week, soonest first
  const due = useMemo(() => {
    const today = toDayKey(new Date())
    const weekEnd = dayDate(today)
    weekEnd.setDate(weekEnd.getDate() + 7)
    const last = toDayKey(weekEnd)
    return meetings
      .flatMap(m => (m.tasks || []).map(t => ({ ...t, meetingId: m.id, meetingTitle: m.title, day: dayKey(t.deadline) })))
      .filter(t => t.status !== 'done' && (t.status === 'escalated' || t.status === 'overdue' || (t.day && t.day <= last)))
      .map(t => ({ ...t, escalated: t.status === 'escalated', late: t.status === 'overdue' || t.day < today }))
      .sort((a, b) => Number(b.escalated) - Number(a.escalated) || a.day.localeCompare(b.day))   // escalations first
  }, [meetings])
  const lateOrEscalated = due.filter(t => t.late || t.escalated).length

  // Every task, bucketed once: finished, escalated, overdue (by status or by date), or on track
  const todayKey = toDayKey(new Date())
  const bucketOf = (t: { status: string; deadline?: string | null }) =>
    t.status === 'done' ? 'done' : t.status === 'escalated' ? 'escalated' : (t.status === 'overdue' || (dayKey(t.deadline) && dayKey(t.deadline) < todayKey)) ? 'late' : 'open'
  const buckets = { done: 0, open: 0, late: 0, escalated: 0 }
  const byOwner = new Map<string, Workload>()
  for (const t of allTasks) {
    const b = bucketOf(t)
    buckets[b] += 1
    const name = titleCase(t.owner_name) || 'Unassigned'
    const row = byOwner.get(name) || { name, done: 0, open: 0, late: 0 }
    if (b === 'done') row.done += 1; else if (b === 'open') row.open += 1; else row.late += 1
    byOwner.set(name, row)
  }
  const workload = [...byOwner.values()].sort((a, b) => (b.late + b.open) - (a.late + a.open) || (b.done + b.open + b.late) - (a.done + a.open + a.late)).slice(0, 6)

  const onboarding = (
    <OnboardingChecklist
      role={userProfile?.role} team={team} meetingCount={meetings.length} dismissed={dismissed}
      onAction={(action: ChecklistAction) => action === 'upload' ? setUpload(true) : navigate(action === 'extension' ? '/connect-extension' : '/manager?tab=members')}
      onDismiss={() => { setDismissed(true); try { localStorage.setItem(`onboarding_dismissed_${user?.uid}`, '1') } catch { /* private mode */ } }}
    />
  )

  return (
    <div>
      <SectionHeader
        title="Dashboard"
        subtitle="What needs your attention first, then how things are going."
        actions={<>
          <button onClick={refresh} className="btn btn-secondary"><Icon name="refresh" size={18} />Refresh</button>
          <button onClick={() => setUpload(!showUpload)} className="btn btn-primary"><Icon name="cloud_upload" size={18} />Upload transcript</button>
        </>}
      />

      {showUpload && <UploadPanel isOwner={isOwner} isDemo={!!userProfile?.isDemo} managers={managers} onClose={() => setUpload(false)}
                                  onUploaded={() => { setUpload(false); setTimeout(fetchMeetings, 1500) }} />}

      {meetings.length === 0 && onboarding}

      {error && <ErrorBanner message={error} onRetry={refresh} />}

      {loading ? <Loading label="Loading meetings…" /> : meetings.length === 0 ? (error ? null : (
        <EmptyState icon="mic" title="No meetings yet"
                    text="Upload a transcript, or connect the Chrome extension to capture Google Meet automatically."
                    action={<div className="flex gap-2.5 justify-center">
                      <button className="btn btn-primary" onClick={() => setUpload(true)}><Icon name="cloud_upload" size={18} />Upload transcript</button>
                      <button className="btn btn-secondary" onClick={() => navigate('/connect-extension')}><Icon name="extension" size={18} />Connect extension</button>
                    </div>} />
      )) : (
        <div className="flex flex-col gap-8">
          {/* 1. The figures that matter, each labelled */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            <Kpi label="Awaiting your approval" value={awaiting.length} unit={awaiting.length === 1 ? 'meeting' : 'meetings'} tone={awaiting.length ? 'coral' : undefined}
                 sub={awaiting.length ? 'The agent has a plan to review' : 'Nothing to review right now'} />
            <Kpi label="Open tasks" value={openTasks} unit={`of ${allTasks.length}`} sub={`${doneTasks} finished so far`} />
            <Kpi label="Overdue or escalated" value={lateOrEscalated} unit={lateOrEscalated === 1 ? 'task' : 'tasks'} tone={lateOrEscalated ? 'overdue' : 'done'}
                 sub={lateOrEscalated ? 'Needs a push or a decision' : 'Everything is on track'} />
            <Kpi label="Open risks" value={openRisks} unit={openRisks === 1 ? 'risk' : 'risks'} tone={openRisks ? 'overdue' : 'done'}
                 sub={openRisks ? `Across ${riskMeetings.length} meeting${riskMeetings.length === 1 ? '' : 's'}` : 'None raised or all handled'} />
          </div>

          {/* 2. How the work is spread */}
          <div className="grid lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)] gap-4">
            <WorkloadChart rows={workload} />
            <StatusRing {...buckets} escalated={buckets.escalated} />
          </div>

          {/* 3. The queues: what to open next */}
          <div className="grid lg:grid-cols-2 xl:grid-cols-3 gap-x-6 gap-y-6 items-start">
            <section aria-label="Needs your approval">
              <div className="flex items-center justify-between gap-3 mb-2">
                <h2 className="text-headline-sm text-ink">Needs your approval</h2>
                <Chip tone={awaiting.length ? 'coral' : 'outline'}>{awaiting.length}</Chip>
              </div>
              {awaiting.length === 0 ? <p className="bento px-4 py-3 text-body-md text-ink-2">Nothing is waiting for your approval.</p> : (
                <ul className="bento divide-y divide-black/8 overflow-hidden">
                  {awaiting.map(m => (
                    <li key={m.id}>
                      <Link to={`/meeting/${m.id}`} className="flex items-center justify-between gap-3 px-4 py-2.5 hover:bg-surface-container-low">
                        <span className="min-w-0">
                          <span className="block text-label-lg text-ink truncate">{m.title}</span>
                          <span className="block text-body-sm text-ink-2 truncate">{[m.department, `${m.task_count ?? 0} proposed`].filter(Boolean).join(', ')}</span>
                        </span>
                        <Chip tone="coral" className="shrink-0">Review plan</Chip>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section aria-label="Due or overdue">
              <div className="flex items-center justify-between gap-3 mb-2">
                <h2 className="text-headline-sm text-ink">Escalated, due or overdue</h2>
                <Chip tone={lateOrEscalated ? 'overdue' : 'outline'}>{due.length}</Chip>
              </div>
              {due.length === 0 ? <p className="bento px-4 py-3 text-body-md text-ink-2">Nothing is escalated, late or due in the next 7 days.</p> : (
                <ul className="bento divide-y divide-black/8 overflow-hidden">
                  {due.slice(0, DUE_SHOWN).map(t => (
                    <li key={t.id}>
                      <Link to={`/meeting/${t.meetingId}?task=${t.id}`} className="block px-4 py-2.5 hover:bg-surface-container-low">
                        <span className="flex items-start justify-between gap-3">
                          <span className="block text-label-lg text-ink min-w-0">{t.title}</span>
                          {t.escalated
                            ? <Chip tone="escalated" className="shrink-0">Escalated</Chip>
                            : <Chip tone={t.late ? 'overdue' : 'pending'} className="shrink-0">{t.late ? 'Overdue' : 'Due'}{t.day ? ` · ${relativeDay(dayDate(t.day))}` : ''}</Chip>}
                        </span>
                        <span className="block text-body-sm text-ink-2 mt-0.5 truncate">{[titleCase(t.owner_name) || 'Unassigned', t.meetingTitle].join(', ')}</span>
                      </Link>
                    </li>
                  ))}
                  {due.length > DUE_SHOWN && <li className="px-4 py-2.5 text-body-sm text-ink-2">{due.length - DUE_SHOWN} more. See the Calendar for all deadlines.</li>}
                </ul>
              )}
            </section>

            <section aria-label="Open risks">
              <div className="flex items-center justify-between gap-3 mb-2">
                <h2 className="text-headline-sm text-ink">Open risks</h2>
                <Chip tone={openRisks ? 'overdue' : 'outline'}>{openRisks}</Chip>
              </div>
              {riskMeetings.length === 0 ? <p className="bento px-4 py-3 text-body-md text-ink-2">No risk is waiting for an owner or a decision.</p> : (
                <ul className="bento divide-y divide-black/8 overflow-hidden">
                  {riskMeetings.map(m => (
                    <li key={m.id}>
                      <Link to={`/meeting/${m.id}`} className="flex items-center justify-between gap-3 px-4 py-2.5 hover:bg-surface-container-low">
                        <span className="block text-label-lg text-ink truncate min-w-0">{m.title}</span>
                        <Chip tone="overdue" className="shrink-0"><Icon name="report" size={12} />{m.open_risk_count} open</Chip>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          {/* 4. What happened recently */}
          <section aria-label="Recent meetings">
            <div className="flex items-center justify-between gap-3 mb-2">
              <h2 className="text-headline-sm text-ink">Recent meetings</h2>
              <Link to="/meetings" className="btn btn-ghost btn-sm">All meetings<Icon name="arrow_forward" size={16} /></Link>
            </div>
            {recent.length === 0 ? <p className="bento px-4 py-3 text-body-md text-ink-2">No other meetings yet.</p> : (
              <div className="bento divide-y divide-black/8 overflow-hidden">{recent.map(m => <MeetingCard key={m.id} meeting={m} onOpen={() => navigate(`/meeting/${m.id}`)} />)}</div>
            )}
          </section>

          {onboarding}
        </div>
      )}

      <div className="mt-8"><FollowupsInbox /></div>
    </div>
  )
}
