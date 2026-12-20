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
import { Chip, EmptyState, Icon, Loading, ProgressBar, SectionHeader, StatCard } from '../components/ui'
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
  const processing = meetings.filter(m => m.status === 'processing' || m.status === 'executing').length
  const completed = meetings.filter(m => m.status === 'completed').length
  const failed = meetings.filter(m => m.status === 'failed' || m.status === 'cancelled').length
  const recent = meetings.filter(m => m.status !== 'awaiting_approval').slice(0, RECENT)
  const totalTasks = meetings.reduce((s, m) => s + (m.task_count || 0), 0)
  const flagged = meetings.reduce((s, m) => s + (m.flagged_count || 0), 0)
  const managers = team.filter(m => m.role === 'manager')

  // Open tasks that are late or due within a week, soonest first
  const due = useMemo(() => {
    const today = toDayKey(new Date())
    const weekEnd = dayDate(today)
    weekEnd.setDate(weekEnd.getDate() + 7)
    const last = toDayKey(weekEnd)
    return meetings
      .flatMap(m => (m.tasks || []).map(t => ({ ...t, meetingId: m.id, meetingTitle: m.title, day: dayKey(t.deadline) })))
      .filter(t => t.status !== 'done' && (t.status === 'overdue' || (t.day && t.day <= last)))
      .map(t => ({ ...t, late: t.status === 'overdue' || t.day < today }))
      .sort((a, b) => a.day.localeCompare(b.day))
  }, [meetings])

  return (
    <div>
      <SectionHeader
        eyebrow={<><Icon name="verified_user" size={15} />AI meeting intelligence</>}
        title="Dashboard"
        subtitle="What needs your approval, what happened recently and what is due."
        actions={<>
          <button onClick={refresh} className="btn btn-secondary"><Icon name="refresh" size={18} />Refresh</button>
          <button onClick={() => setUpload(!showUpload)} className="btn btn-primary"><Icon name="cloud_upload" size={18} />Upload transcript</button>
        </>}
      />

      {showUpload && <UploadPanel isOwner={isOwner} isDemo={!!userProfile?.isDemo} managers={managers} onClose={() => setUpload(false)}
                                  onUploaded={() => { setUpload(false); setTimeout(fetchMeetings, 1500) }} />}

      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-5 mb-8">
        <StatCard title="Total meetings" icon="forum" value={meetings.length} sub={isOwner ? 'across the company' : 'for your team'} />
        <StatCard hero title="AI processing" icon="smart_toy" value={processing} unit="active"
                  sub={processing ? 'The agent is extracting and planning commitments.'
                    : awaiting.length ? `${awaiting.length} waiting for your approval.` : 'Nothing in the queue right now.'} />
        <StatCard title="Completed & audited" icon="verified" value={completed} tone="done"
                  sub={failed ? `${failed} failed or stopped. Open it to see why.` : 'every one was scored and approved before saving'}>
          <div className="mt-3"><ProgressBar value={meetings.length ? completed / meetings.length : 0} tone="done" /></div>
        </StatCard>
        <StatCard title="Tasks extracted" icon="checklist" value={totalTasks}
                  sub={flagged ? `${flagged} flagged for your review` : 'each one backed by a transcript quote'} />
      </div>

      <FollowupsInbox />

      <OnboardingChecklist
        role={userProfile?.role} team={team} meetingCount={meetings.length} dismissed={dismissed}
        onAction={(action: ChecklistAction) => action === 'upload' ? setUpload(true) : navigate(action === 'extension' ? '/connect-extension' : '/manager?tab=members')}
        onDismiss={() => { setDismissed(true); try { localStorage.setItem(`onboarding_dismissed_${user?.uid}`, '1') } catch { /* private mode */ } }}
      />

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
          <section aria-label="Needs your approval">
            <h2 className="text-headline-md text-ink mb-4">Needs your approval</h2>
            {awaiting.length === 0 ? <p className="bento p-6 text-body-md text-ink-2">Nothing is waiting for your approval.</p> : (
              <div className="flex flex-col gap-4">{awaiting.map(m => <MeetingCard key={m.id} meeting={m} onOpen={() => navigate(`/meeting/${m.id}`)} />)}</div>
            )}
          </section>

          <section aria-label="Due or overdue">
            <h2 className="text-headline-md text-ink mb-4">Due or overdue</h2>
            {due.length === 0 ? <p className="bento p-6 text-body-md text-ink-2">Nothing is late or due in the next 7 days.</p> : (
              <ul className="bento divide-y divide-surface-container overflow-hidden">
                {due.slice(0, DUE_SHOWN).map(t => (
                  <li key={t.id}>
                    <Link to={`/meeting/${t.meetingId}`} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 hover:bg-surface-container-low">
                      <span className="min-w-0">
                        <span className="block text-label-lg text-ink">{t.title}</span>
                        <span className="block text-body-sm text-ink-2">{[titleCase(t.owner_name) || 'Unassigned', t.meetingTitle].join(' · ')}</span>
                      </span>
                      <Chip tone={t.late ? 'overdue' : 'pending'}>{t.late ? 'Overdue' : 'Due'}{t.day ? ` · ${relativeDay(dayDate(t.day))}` : ''}</Chip>
                    </Link>
                  </li>
                ))}
                {due.length > DUE_SHOWN && <li className="px-5 py-3 text-body-sm text-ink-2">{due.length - DUE_SHOWN} more. See the Calendar for all deadlines.</li>}
              </ul>
            )}
          </section>

          <section aria-label="Recent meetings">
            <div className="flex items-center justify-between gap-3 mb-4">
              <h2 className="text-headline-md text-ink">Recent meetings</h2>
              <Link to="/meetings" className="btn btn-ghost btn-sm">All meetings<Icon name="arrow_forward" size={16} /></Link>
            </div>
            {recent.length === 0 ? <p className="bento p-6 text-body-md text-ink-2">No other meetings yet.</p> : (
              <div className="flex flex-col gap-4">{recent.map(m => <MeetingCard key={m.id} meeting={m} onOpen={() => navigate(`/meeting/${m.id}`)} />)}</div>
            )}
          </section>
        </div>
      )}
    </div>
  )
}
