import { useEffect, useMemo, useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import TaskCard from '../components/TaskCard'
import AgentRunSection from '../components/agent/AgentRunSection'
import { addMeetingTask, getCompanyTeam, getMeeting, reassignTask, updateTaskStatus, validateTask } from '../api'
import { detailMessage, detailText } from '../lib/errors'
import { useAuth } from '../contexts/AuthContext'
import { useToast } from '../contexts/ToastContext'
import { AvatarStack, Chip, EmptyState, EvidenceQuote, Icon, Loading, Segmented } from '../components/ui'
import { useDocumentTitle, usePageMeta } from '../lib/pageMeta'
import PipelineCard from '../components/PipelineCard'
import RiskList from '../components/RiskList'
import { ChatPanel } from '../components/MeetingChatPanel'
import { MEETING_STATUS, SEVERITY, dateTime, duration, meetingWhen } from '../lib/format'
import type { Audit, MeetingDetailData, MeetingStatus, NewTaskInput, Risk, RiskSeverity, Task, TaskEdits, TeamMember, Tone } from '../types'

type Tab = 'tasks' | 'logs'   // minutes and transcript live on the Meetings page
type TaskFilter = 'all' | 'review' | 'open' | 'done'

// Statuses that show the live agent run panel at the top of the page
const ACTIVE_STATUSES: MeetingStatus[] = ['processing', 'awaiting_approval', 'executing', 'failed', 'cancelled']
// The agent is still working, or waiting for a person: there are no tasks to list yet
const AGENT_BUSY: MeetingStatus[] = ['processing', 'awaiting_approval', 'executing']

const AGENT_COLORS: Record<string, string> = {
  'Input Guard': '#0f766e', 'Extraction Agent': '#7c3aed', 'Planning Agent': '#1d4ed8', 'Research Tools': '#0369a1',
  'Scoring & Audit': '#15803d', 'Human Approval': '#b45309', 'Task Writer': '#c2410c', 'Learning Agent': '#4d7c0f',
  'Meeting Summary Specialist': '#be185d', System: '#a1a1aa',
}

function exportMarkdown(meeting: MeetingDetailData) {
  const lines = [`# ${meeting.title}`, '', `${meetingWhen(meeting.date)} · ${meeting.participants.map(p => p.name).join(', ')}`, '']
  if (meeting.mom) lines.push(meeting.mom, '')
  if (meeting.tasks.length) {
    lines.push('## Tasks')
    for (const t of meeting.tasks) lines.push(`- **${t.title}** — ${t.assigned_to || 'unassigned'}${t.deadline ? `, due ${t.deadline}` : ''}${t.evidence_quote ? `\n  > “${t.evidence_quote}” — ${t.speaker || ''}` : ''}`)
    lines.push('')
  }
  const blob = new Blob([lines.join('\n')], { type: 'text/markdown' })
  const a = Object.assign(document.createElement('a'), {
    href: URL.createObjectURL(blob), download: `${meeting.title.replace(/[^\w]+/g, '-').toLowerCase() || 'meeting'}.md`,
  })
  a.click()
  URL.revokeObjectURL(a.href)
}

function EfficiencyCard({ tasks }: { tasks: Task[] }) {
  const score = tasks.length ? Math.round(tasks.reduce((s, t) => s + (t.confidence || 0), 0) / tasks.length) : 0
  const actionable = tasks.filter(t => t.owner_uid && t.deadline_date).length
  const flagged = tasks.filter(t => t.needs_review && t.validated === 'pending').length
  const color = score >= 75 ? '#15803d' : score >= 50 ? '#f59e0b' : '#dc2626'
  const label = score >= 75 ? 'Clear, owned commitments' : score >= 50 ? 'Some tasks need detail' : 'Many vague commitments'
  return (
    <div className="bento p-6">
      <p className="eyebrow text-ink-2">Meeting efficiency</p>
      <div className="flex items-center gap-5 mt-4">
        <div className="relative w-20 h-20 shrink-0">
          <svg viewBox="0 0 80 80" className="w-20 h-20 -rotate-90">
            <circle cx="40" cy="40" r="34" fill="none" style={{ stroke: 'var(--color-subtle)' }} strokeWidth="8" />
            <circle cx="40" cy="40" r="34" fill="none" stroke={color} strokeWidth="8" strokeLinecap="round" strokeDasharray={`${score * 2.136} 213.6`} />
          </svg>
          <span className="absolute inset-0 flex items-center justify-center text-headline-md text-ink">{tasks.length ? score : '—'}</span>
        </div>
        <div>
          <p className="text-label-lg text-ink">{tasks.length ? label : 'No tasks yet'}</p>
          <p className="text-body-sm text-ink-2 mt-0.5">Average confidence across clarity, owner, deadline and evidence.</p>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 mt-5 pt-4 border-t border-surface-container">
        <div><p className="eyebrow text-ink-3">Actionable</p><p className="text-label-lg text-ink mt-0.5">{actionable} of {tasks.length} <span className="text-ink-2 font-medium">owner + date</span></p></div>
        <div><p className="eyebrow text-ink-3">To review</p><p className={`text-label-lg mt-0.5 ${flagged ? 'text-coral-deep' : 'text-ink'}`}>{flagged} flagged</p></div>
      </div>
    </div>
  )
}


const RISK_SEVERITY: Record<RiskSeverity, { label: string; tone: Tone }> = { high: { label: 'High', tone: 'overdue' }, medium: { label: 'Medium', tone: 'pending' }, low: { label: 'Low', tone: 'info' } }

function InsightList({ title, icon, items, tone, empty }: {
  title: string
  icon: string
  items: Risk[]
  tone?: 'risk'
  empty: string
}) {
  const color = tone === 'risk' ? 'bg-overdue-bg text-overdue' : 'bg-forest-soft text-forest'
  return (
    <div className="bento p-6">
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2.5">
          <div className={`w-9 h-9 rounded-full flex items-center justify-center ${color}`}><Icon name={icon} size={18} /></div>
          <p className="text-headline-sm text-ink">{title}</p>
        </div>
        <Chip tone={tone === 'risk' ? 'overdue' : 'done'}>{items.length}</Chip>
      </div>
      {items.length === 0 ? <p className="text-body-md text-ink-3">{empty}</p> : (
        <div className="flex flex-col gap-3">
          {items.map((d, i) => (
            <div key={i} className="tile p-4">
              <div className="flex items-start justify-between gap-2">
                <p className="text-label-lg text-ink">{i + 1}. {d.title}</p>
                {tone === 'risk' && d.severity && <Chip tone={RISK_SEVERITY[d.severity]?.tone} className="shrink-0">{RISK_SEVERITY[d.severity]?.label} severity</Chip>}
              </div>
              {d.description && <p className="text-body-sm text-ink-2 mt-1">{d.description}</p>}
              {tone === 'risk' && d.mitigation && (
                <p className="text-body-sm text-ink mt-2 flex gap-1.5 bg-white rounded-xl px-3 py-2"><Icon name="shield" size={16} className="text-forest shrink-0 mt-px" /><span><b className="font-semibold">Mitigation:</b> {d.mitigation}</span></p>
              )}
              {d.evidence_quote && <div className="mt-2.5"><EvidenceQuote compact quote={d.evidence_quote} speaker={d.speaker} tone={tone === 'risk' ? 'overdue' : 'done'} /></div>}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function AuditCard({ audit }: { audit?: Audit | null }) {
  if (!audit) return null
  const findings = audit.findings || []
  return (
    <div className="bento p-6">
      <div className="flex items-start justify-between gap-3 mb-3">
        <div className="flex items-center gap-2.5">
          <Icon name={audit.passed ? 'verified' : 'gpp_maybe'} className={audit.passed ? 'text-forest' : 'text-coral'} fill />
          <p className="text-headline-sm text-ink">Audit & compliance verdict</p>
        </div>
        <Chip tone={audit.passed ? 'done' : 'pending'}>{audit.passed ? 'Passed' : `${findings.filter(f => f.severity !== 'info').length} to resolve`}</Chip>
      </div>
      {audit.summary && <p className="text-body-md text-ink-2">{audit.summary}</p>}
      {findings.length > 0 && (
        <div className="flex flex-col gap-2 mt-4">
          {findings.map((f, i) => {
            const sev = SEVERITY[f.severity] || SEVERITY.info
            return (
              <div key={i} className="flex gap-3 items-start tile px-4 py-3">
                <Chip tone={sev.tone} className="mt-0.5">{sev.label}</Chip>
                <div className="min-w-0">
                  {f.task_title && <p className="text-label-md text-ink">{f.task_title}</p>}
                  <p className="text-body-sm text-ink-2">{f.message}{f.source === 'automated' && <span className="text-ink-3"> · automated check</span>}</p>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

function AddTaskForm({ meetingId, teamMembers, onAdded, onCancel }: {
  meetingId: string
  teamMembers: TeamMember[]
  onAdded: () => void
  onCancel: () => void
}) {
  const { toast } = useToast()
  const [form, setForm] = useState<NewTaskInput>({ title: '', description: '', assignee: '', deadline: '', evidence_quote: '' })
  const [busy, setBusy] = useState(false)
  const set = (key: keyof NewTaskInput) => (e: ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setForm({ ...form, [key]: e.target.value })
  async function submit(e: FormEvent) {
    e.preventDefault()
    if (form.title.trim().length < 3) return toast('Give the task a short title.', 'warning')
    if (!form.assignee) return toast('Choose who should do it.', 'warning')
    setBusy(true)
    try {
      await addMeetingTask(meetingId, form)
      toast('Task added. The assignee will be asked to accept it.', 'success')
      onAdded()
    } catch (err) {
      toast(detailText(err) || 'Could not add the task', 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="bento p-6 ring-2 ring-coral/25 anim-fade-up">
      <div className="flex items-center justify-between mb-4">
        <p className="text-headline-sm text-ink flex items-center gap-2"><Icon name="add_task" className="text-coral" />Add a task</p>
        <button type="button" onClick={onCancel} className="btn btn-ghost btn-sm" aria-label="Cancel"><Icon name="close" size={18} /></button>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <label className="flex flex-col gap-1.5 md:col-span-2">
          <span className="eyebrow text-ink-2">Task</span>
          <input autoFocus className="field" value={form.title} onChange={set('title')} placeholder="e.g. Send the revised pricing to legal" />
        </label>
        <label className="flex flex-col gap-1.5">
          <span className="eyebrow text-ink-2">Assignee</span>
          <select className="field" value={form.assignee} onChange={set('assignee')}>
            <option value="">Choose a person…</option>
            {teamMembers.map(m => <option key={m.uid} value={m.uid}>{m.name}{m.jobTitle ? ` · ${m.jobTitle}` : ''}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1.5">
          <span className="eyebrow text-ink-2">Deadline <span className="normal-case tracking-normal font-medium text-ink-3">· optional</span></span>
          <input className="field" type="date" value={form.deadline} onChange={set('deadline')} min={new Date().toISOString().slice(0, 10)} />
        </label>
        <label className="flex flex-col gap-1.5 md:col-span-2">
          <span className="eyebrow text-ink-2">Details <span className="normal-case tracking-normal font-medium text-ink-3">· optional</span></span>
          <textarea className="field min-h-[80px]" value={form.description} onChange={set('description')} placeholder="What needs to happen, and what “done” looks like" />
        </label>
        <label className="flex flex-col gap-1.5 md:col-span-2">
          <span className="eyebrow text-ink-2">Quote from the meeting <span className="normal-case tracking-normal font-medium text-ink-3">· optional</span></span>
          <input className="field" value={form.evidence_quote} onChange={set('evidence_quote')} placeholder="Paste what was said, if you want it shown as evidence" />
        </label>
      </div>
      <div className="flex justify-end gap-2 mt-5">
        <button type="button" onClick={onCancel} className="btn btn-secondary">Cancel</button>
        <button disabled={busy} className="btn btn-primary"><Icon name="add" size={18} />{busy ? 'Adding…' : 'Add task'}</button>
      </div>
    </form>
  )
}

export { ChatPanel }   // the panel lives in components/MeetingChatPanel; the Meetings list uses it too

// One slim strip instead of five stacked cards: what the meeting produced, the one-line synopsis, and the shortcuts
function OverviewBar({ meeting, canReview, onMinutes, hasRun, runOpen, onToggleRun }: {
  meeting: MeetingDetailData; canReview: boolean; onMinutes: () => void; hasRun: boolean; runOpen: boolean; onToggleRun: () => void
}) {
  const openRisks = meeting.risks.filter(r => (r.status ?? 'open') !== 'resolved').length
  const escalated = meeting.tasks.filter(t => t.status === 'escalated').length
  const findings = meeting.audit?.findings?.length ?? 0
  const text = meeting.validation_summary || meeting.audit?.summary
  return (
    <div className="bento px-5 py-4 flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <Chip tone="info">{meeting.tasks.length} task{meeting.tasks.length === 1 ? '' : 's'}</Chip>
        {escalated > 0 && <Chip tone="escalated"><Icon name="flag" size={12} />{escalated} escalated</Chip>}
        {openRisks > 0
          ? <Chip tone="overdue"><Icon name="report" size={12} />{openRisks} open risk{openRisks === 1 ? '' : 's'}</Chip>
          : meeting.risks.length > 0 && <Chip tone="done"><Icon name="check" size={12} />Risks handled</Chip>}
        {meeting.decisions.length > 0 && <Chip tone="done">{meeting.decisions.length} decision{meeting.decisions.length === 1 ? '' : 's'}</Chip>}
        {canReview && meeting.audit && <Chip tone={meeting.audit.passed ? 'done' : 'pending'}>{meeting.audit.passed ? 'Audit passed' : `${findings} audit finding${findings === 1 ? '' : 's'}`}</Chip>}
        <div className="ml-auto flex flex-wrap gap-2">
          {meeting.mom && <button type="button" onClick={onMinutes} className="btn btn-secondary btn-sm"><Icon name="summarize" size={16} />Read minutes</button>}
          {meeting.mom && <button type="button" onClick={() => exportMarkdown(meeting)} className="btn btn-outline btn-sm"><Icon name="download" size={16} />Export</button>}
          {hasRun && <button type="button" onClick={onToggleRun} aria-expanded={runOpen} className="btn btn-ghost btn-sm"><Icon name={runOpen ? 'expand_less' : 'expand_more'} size={16} />{runOpen ? 'Hide agent run' : 'Agent run'}</button>}
        </div>
      </div>
      {text && <p className="text-body-sm text-ink-2 line-clamp-2">{text}</p>}
    </div>
  )
}

export default function MeetingDetail() {
  const { id = '' } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const focusTask = params.get('task')   // a notification or a link pointed at one task
  const [flash, setFlash] = useState('')
  const [runOpen, setRunOpen] = useState(false)
  const { toast } = useToast()
  const { userProfile } = useAuth()
  const isStaff = userProfile?.role !== 'employee'
  const [meeting, setMeeting] = useState<MeetingDetailData | null>(null)
  const [teamMembers, setTeamMembers] = useState<TeamMember[]>([])
  const [tab, setTab] = useState<Tab>('tasks')
  const [taskFilter, setTaskFilter] = useState<TaskFilter>('all')
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [chatDrawer, setChatDrawer] = useState(false)
  const [chatOpen, setChatOpen] = useState(true)
  const [adding, setAdding] = useState(false)
  const { setCrumb } = usePageMeta()
  useDocumentTitle(meeting?.title)
  useEffect(() => { setCrumb(meeting?.title || null); return () => setCrumb(null) }, [meeting?.title, setCrumb])
  useEffect(() => {
    if (!chatDrawer) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setChatDrawer(false) }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [chatDrawer])

  // Back returns to wherever you came from inside the app, or your dashboard on a direct visit
  const goBack = () => (window.history.state?.idx > 0 ? navigate(-1) : navigate(isStaff ? '/meetings' : '/employee'))

  useEffect(() => {
    fetchMeeting()
    if (isStaff) getCompanyTeam().then(res => setTeamMembers(res.data)).catch(() => {})
  }, [id, isStaff])

  useEffect(() => {
    if (meeting?.status !== 'processing' && meeting?.status !== 'awaiting_approval' && meeting?.status !== 'executing') return
    const t = setInterval(fetchMeeting, 6000)
    return () => clearInterval(t)
  }, [meeting?.status])

  async function fetchMeeting() {
    try {
      const res = await getMeeting(id)
      setMeeting(res.data)
    } catch {
      setMeeting(null)
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }

  async function handleValidate(taskId: string, decision: 'approved' | 'rejected', edits: TaskEdits = {}) {
    try {
      await validateTask(taskId, { validated: decision, ...edits })
      toast(edits.edited_assigned_to ? `Task reassigned to ${edits.edited_assigned_to}` : `Task ${decision}`, decision === 'approved' ? 'success' : 'warning')
      fetchMeeting()
    } catch (err) {
      toast(detailMessage(err, 'Could not update the task'), 'error')
    }
  }

  async function handleSendBack(taskId: string) {
    try {
      await updateTaskStatus(taskId, { status: 'in_progress' })
      toast('Escalation cleared. The task is back with its owner.', 'success')
      fetchMeeting()
    } catch (err) {
      toast(detailMessage(err, 'Could not send the task back'), 'error')
    }
  }

  async function handleReassign(taskId: string, uid: string) {
    try {
      await reassignTask(taskId, uid)
      const who = teamMembers.find(m => m.uid === uid)?.name || 'them'
      toast(`Reassigned to ${who}. They'll be asked to accept it.`, 'success')
      fetchMeeting()
    } catch (err) {
      toast(detailMessage(err, 'Could not reassign the task'), 'error')
    }
  }

  const tasks = useMemo(() => {
    const all = meeting?.tasks || []
    if (taskFilter === 'review') return all.filter(t => t.needs_review && t.validated === 'pending')
    if (taskFilter === 'open') return all.filter(t => t.status !== 'done')
    if (taskFilter === 'done') return all.filter(t => t.status === 'done')
    return all
  }, [meeting, taskFilter])
  const sortedTasks = useMemo(() => [...tasks].sort((a, b) => Number(b.status === 'escalated') - Number(a.status === 'escalated')), [tasks])   // escalations first

  // A link or notification can point at one task: show the tasks, scroll to it and flash it
  const loaded = !!meeting
  useEffect(() => {
    if (!focusTask || !loaded) return
    setTab('tasks'); setTaskFilter('all')
    const go = setTimeout(() => {
      document.getElementById(`task-${focusTask}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      setFlash(focusTask)
    }, 120)
    const off = setTimeout(() => setFlash(''), 3000)
    return () => { clearTimeout(go); clearTimeout(off) }
  }, [focusTask, loaded])

  if (loading) return <Loading label="Loading meeting…" />
  if (!meeting) {
    return <EmptyState icon="search_off" title="Meeting not found" text="It may have been removed, or you may not have access to it."
                       action={<button className="btn btn-primary" onClick={goBack}>Go back</button>} />
  }

  const canReview = isStaff && meeting.view === 'full'
  const st = MEETING_STATUS[meeting.status] || { label: meeting.status, tone: 'info' }
  const reviewCount = meeting.tasks.filter(t => t.needs_review && t.validated === 'pending').length
  const tabs: { value: Tab; label: string; count?: number }[] = [
    { value: 'tasks', label: 'Tasks', count: meeting.tasks.length },
    ...(canReview ? [{ value: 'logs' as const, label: 'Agent logs', count: meeting.logs.length }] : []),
  ]
  const readMinutes = () => navigate(`/meetings?open=minutes:${id}`)

  return (
    <div>
      {/* Header */}
      <div className="flex flex-col xl:flex-row xl:items-end justify-between gap-5 mb-8">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2 mb-3">
            <button onClick={goBack} className="btn btn-outline btn-sm"><Icon name="arrow_back" size={16} />Back</button>
            {meeting.department && <Chip tone="outline">{meeting.department}</Chip>}
            <Chip tone={st.tone} dot pulse={st.pulse}>{st.label}</Chip>
            <span className="text-body-sm text-ink-2 flex items-center gap-1"><Icon name="schedule" size={15} />{meetingWhen(meeting.date)}{meeting.duration_minutes ? ` · ${duration(meeting.duration_minutes, meeting.duration_estimated)}` : ''}</span>
            {!canReview && <Chip tone="info"><Icon name="visibility" size={12} />Participant view</Chip>}
          </div>
          <h1 className="text-headline-lg text-ink">{meeting.title}</h1>
          {meeting.participants.length > 0 && (
            <div className="flex items-center gap-3 mt-3">
              <AvatarStack names={meeting.participants.map(p => p.name)} max={5} />
              <span className="text-body-sm text-ink-2 truncate">{meeting.participants.map(p => p.name).join(', ')}</span>
            </div>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2.5 shrink-0">
          <button onClick={() => { setRefreshing(true); fetchMeeting() }} className="btn btn-secondary"><Icon name="refresh" size={18} className={refreshing ? 'anim-spin' : ''} />Refresh</button>
          {canReview && <button onClick={() => setChatDrawer(true)} className="btn btn-primary xl:hidden"><Icon name="auto_awesome" size={18} />Ask your meeting</button>}
          {canReview && !chatOpen && <button onClick={() => setChatOpen(true)} className="btn btn-primary hidden xl:inline-flex"><Icon name="auto_awesome" size={18} />Ask your meeting</button>}
        </div>
      </div>

      {!canReview && meeting.status === 'processing' && (
        <div className="rounded-bento bg-coral-wash p-5 mb-6 flex items-center gap-4">
          <Icon name="progress_activity" className="text-coral anim-spin" size={26} />
          <div>
            <p className="text-label-lg text-ink">The agent is working on this meeting</p>
            <p className="text-body-sm text-ink-2">Tasks, decisions and minutes appear here automatically in a couple of minutes.</p>
          </div>
        </div>
      )}
      {!canReview && (meeting.status === 'awaiting_approval' || meeting.status === 'executing') && (
        <div className="rounded-bento bg-coral-wash p-5 mb-6 flex items-center gap-4">
          <Icon name="hourglass_top" className="text-coral" size={26} />
          <div>
            <p className="text-label-lg text-ink">The agent is still preparing this meeting</p>
            <p className="text-body-sm text-ink-2">Your tasks appear here once a reviewer has approved the plan.</p>
          </div>
        </div>
      )}
      {!canReview && meeting.status === 'failed' && (
        <div className="rounded-bento bg-overdue-bg p-5 mb-6 flex items-center gap-4">
          <Icon name="error" className="text-overdue" size={26} />
          <div>
            <p className="text-label-lg text-ink">Processing failed</p>
            <p className="text-body-sm text-ink-2">{canReview ? 'The Agent logs tab has the reason. Upload the transcript again to retry.' : 'A reviewer has been notified in the audit trail.'}</p>
          </div>
        </div>
      )}

      {/* Live agent run (steps, Stop / Retry, approval cards). Members never see it. */}
      {canReview && ACTIVE_STATUSES.includes(meeting.status) && (
        <div className="mb-6"><AgentRunSection key={id} meetingId={id} meetingStatus={meeting.status} teamMembers={teamMembers} onReload={fetchMeeting} /></div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
        <div className="xl:col-span-8 flex flex-col gap-6 min-w-0">
          {!AGENT_BUSY.includes(meeting.status) && (meeting.mom || meeting.tasks.length > 0 || meeting.risks.length > 0) && (
            <OverviewBar meeting={meeting} canReview={canReview} onMinutes={readMinutes} hasRun={canReview && !!meeting.run} runOpen={runOpen} onToggleRun={() => setRunOpen(v => !v)} />
          )}
          {runOpen && canReview && meeting.run && (
            <>
              <AgentRunSection key={id} meetingId={id} meetingStatus={meeting.status} teamMembers={teamMembers} onReload={fetchMeeting} />
              <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
                <div className="lg:col-span-2"><EfficiencyCard tasks={meeting.tasks} /></div>
                <div className="lg:col-span-3"><PipelineCard meeting={meeting} /></div>
              </div>
            </>
          )}

          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            {tabs.length > 1 ? <Segmented value={tab} onChange={setTab} options={tabs} className="self-start" /> : <span />}
            {tab === 'tasks' && (meeting.tasks.length > 0 || canReview) && (
              <div className="flex items-center gap-2 flex-wrap sm:justify-end">
              {meeting.tasks.length > 0 && <Segmented<TaskFilter> value={taskFilter} onChange={setTaskFilter} options={[
                { value: 'all', label: 'All' },
                ...(canReview ? [{ value: 'review' as const, label: 'To review', count: reviewCount }] : []),
                { value: 'open', label: 'Open' }, { value: 'done', label: 'Done' },
              ]} />}
              {canReview && !AGENT_BUSY.includes(meeting.status) && !adding && (
                <button onClick={() => setAdding(true)} className="btn btn-primary btn-sm"><Icon name="add" size={16} />Add task</button>
              )}
              </div>
            )}
          </div>

          {tab === 'tasks' && (
            <>
              {adding && <AddTaskForm meetingId={id} teamMembers={teamMembers} onCancel={() => setAdding(false)} onAdded={() => { setAdding(false); fetchMeeting() }} />}
              {meeting.tasks.length === 0 ? (
                !AGENT_BUSY.includes(meeting.status) && <EmptyState icon="checklist" title={canReview ? 'No tasks were extracted' : 'You have no tasks from this meeting'}
                                                       text={canReview ? 'Nobody committed to anything specific, or the transcript was too short.' : undefined} />
              ) : tasks.length === 0 ? (
                <EmptyState icon="filter_alt_off" title="No tasks in this view" action={<button className="btn btn-secondary" onClick={() => setTaskFilter('all')}>Show all</button>} />
              ) : (
                <div className="flex flex-col gap-4">
                  {sortedTasks.map(t => (
                    <TaskCard key={t.id} task={t} index={meeting.tasks.indexOf(t)} canReview={canReview} onValidate={handleValidate}
                              onReassign={canReview ? handleReassign : undefined} onSendBack={canReview ? handleSendBack : undefined}
                              highlighted={flash === t.id} teamMembers={teamMembers} />
                  ))}
                </div>
              )}
              {(meeting.decisions.length > 0 || meeting.risks.length > 0) && (
                <div className="flex flex-col gap-6">
                  <RiskList risks={meeting.risks} meetingId={id} teamMembers={teamMembers} canAct={canReview} onChanged={fetchMeeting} />
                  <InsightList title="Key decisions" icon="gavel" items={meeting.decisions} empty="No decisions were recorded." />
                </div>
              )}
              {canReview && <AuditCard audit={meeting.audit} />}
            </>
          )}

          {tab === 'logs' && canReview && (
            <div className="bento p-6">
              <p className="eyebrow text-ink-2 mb-5">Agent audit trail · {meeting.logs.length} events</p>
              {meeting.logs.length === 0 ? <p className="text-body-md text-ink-3">No events yet.</p> : (
                <ol className="flex flex-col">
                  {meeting.logs.map((log, i) => {
                    const color = AGENT_COLORS[log.agent] || (log.agent?.endsWith('(Human)') ? '#15803d' : '#a1a1aa')
                    return (
                      <li key={i} className="flex gap-4">
                        <div className="flex flex-col items-center">
                          <span className="w-3 h-3 rounded-full mt-1 shrink-0 ring-4 ring-white" style={{ background: color }} />
                          {i < meeting.logs.length - 1 && <span className="w-px flex-1 bg-surface-container-high my-1" />}
                        </div>
                        <div className="pb-5 min-w-0">
                          <p className="text-label-md" style={{ color }}>{log.agent} <span className="text-ink-3 font-medium ml-1">{dateTime(log.timestamp)}</span></p>
                          <p className="text-body-md text-ink-2 mt-0.5">{log.action}</p>
                        </div>
                      </li>
                    )
                  })}
                </ol>
              )}
            </div>
          )}
        </div>

        {canReview && (
          <div className="xl:col-span-4 flex flex-col gap-6">
            {/* Hidden rather than unmounted when closed, so the conversation survives */}
            <div className={chatOpen ? 'hidden xl:block xl:sticky xl:top-24' : 'hidden'}><ChatPanel meetingId={id} onClose={() => setChatOpen(false)} /></div>
          </div>
        )}
      </div>

      {chatDrawer && (
        <div className="xl:hidden fixed inset-0 z-60 bg-black/30 flex justify-end" onClick={() => setChatDrawer(false)}>
          <div className="w-full max-w-md h-full p-4" onClick={e => e.stopPropagation()}>
            <ChatPanel meetingId={id} onClose={() => setChatDrawer(false)} autoFocus />
          </div>
        </div>
      )}
    </div>
  )
}
