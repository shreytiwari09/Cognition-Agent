import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { checkOverdueTasks, decideTask, getMeetings, getMyTasks, updateTaskProgress, updateTaskStatus } from '../api'
import { detailMessage } from '../lib/errors'
import { useAuth } from '../contexts/AuthContext'
import { useToast } from '../contexts/ToastContext'
import { AvatarStack, Chip, EmptyState, Icon, Loading, ProgressBar, Segmented } from '../components/ui'
import { ROLE_LABEL, daysUntil, duration, greeting, shortDate, relativeDay } from '../lib/format'
import type { ToastType } from '../contexts/ToastContext'
import type { Meeting, Task, TaskStatus } from '../types'

type Filter = 'all' | 'accept' | 'pending' | 'done' | 'overdue'

function isOverdue(t: Task) {
  if (t.status === 'done') return false
  if (t.status === 'overdue' || t.status === 'escalated') return true
  const d = daysUntil(t.deadline_date || t.deadline)
  return d !== null && d < 0
}

function DueChip({ task }: { task: Task }) {
  if (task.status === 'done') return <Chip tone="done" dot>Done</Chip>
  if (task.status === 'escalated') return <Chip tone="escalated" dot>Escalated</Chip>
  const d = daysUntil(task.deadline_date || task.deadline)
  if (d === null) return <Chip tone="info">No deadline</Chip>
  if (d < 0) return <Chip tone="overdue" dot>Overdue · {-d} day{d === -1 ? '' : 's'} late</Chip>
  if (d === 0) return <Chip tone="coral" dot>Due today</Chip>
  return <Chip tone={d <= 3 ? 'pending' : 'outline'} dot>Due in {d} day{d === 1 ? '' : 's'}</Chip>
}

// How much of the time between getting a task and its deadline has passed (0-1), or null without dates
function timeUsed(task: Task) {
  const created = task.createdAt ? new Date(task.createdAt) : null
  const due = task.deadline_date ? new Date(`${task.deadline_date}T23:59:59`) : null
  if (!created || !due || Number.isNaN(created.getTime()) || Number.isNaN(due.getTime()) || due <= created) return null
  return Math.min(1, Math.max(0, (Date.now() - created.getTime()) / (due.getTime() - created.getTime())))
}

function AcceptBanner({ onDecide, busy, boss }: { onDecide: (accept: boolean, reason?: string) => void; busy: boolean; boss: string | null }) {
  const [declining, setDeclining] = useState(false)
  const [reason, setReason] = useState('')
  return (
    <div className="rounded-card bg-coral-wash p-3 mb-3">
      <p className="text-label-lg text-ink flex items-center gap-2"><Icon name="assignment_ind" size={18} className="text-coral" />New task for you</p>
      <p className="text-body-sm text-ink-2 mt-0.5">{`Accept it to confirm you’ll do it by the deadline, or decline${boss ? ` and tell ${boss} why` : ''}.`}</p>
      {declining ? (
        <form className="mt-3 flex flex-col gap-2" onSubmit={e => { e.preventDefault(); onDecide(false, reason) }}>
          <input autoFocus className="field bg-white" value={reason} onChange={e => setReason(e.target.value)} placeholder="Why can’t you take it? e.g. I’m on leave next week" />
          <div className="flex gap-2 justify-end">
            <button type="button" onClick={() => setDeclining(false)} className="btn btn-ghost btn-sm">Back</button>
            <button disabled={busy || reason.trim().length < 3} className="btn btn-danger btn-sm">Decline task</button>
          </div>
        </form>
      ) : (
        <div className="flex gap-2 mt-3">
          <button disabled={busy} onClick={() => onDecide(true)} className="btn btn-primary btn-sm"><Icon name="check" size={16} />Accept</button>
          <button disabled={busy} onClick={() => setDeclining(true)} className="btn btn-outline btn-sm">Decline</button>
        </div>
      )}
    </div>
  )
}

function ProgressEditor({ task, onSave, busy, onCancel }: {
  task: Task
  onSave: (value: number, note: string) => Promise<void>
  busy: boolean
  onCancel: () => void
}) {
  const [value, setValue] = useState(task.progress || 0)
  const [note, setNote] = useState('')
  return (
    <form className="mt-4 tile p-4 flex flex-col gap-3" onSubmit={e => { e.preventDefault(); onSave(value, note) }}>
      <div className="flex items-center justify-between">
        <span className="eyebrow text-ink-2">Progress</span>
        <span className="text-label-lg text-ink">{value}%</span>
      </div>
      <input type="range" min="0" max="100" step="10" value={value} onChange={e => setValue(Number(e.target.value))} className="w-full accent-[#ff5722]" />
      <input className="field bg-white" value={note} onChange={e => setNote(e.target.value)} placeholder="Short update, e.g. Designs done, building now" maxLength={500} />
      <div className="flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="btn btn-ghost btn-sm">Cancel</button>
        <button disabled={busy} className="btn btn-primary btn-sm">Save update</button>
      </div>
    </form>
  )
}

function WorkCard({ task, meetingTitle, onStatus, onDecide, onProgress, busy, onOpenMeeting, boss }: {
  task: Task
  meetingTitle?: string
  onStatus: (status: TaskStatus) => void
  onDecide: (accept: boolean, reason?: string) => void
  onProgress: (progress: number, note: string) => Promise<void>
  busy: boolean
  onOpenMeeting: () => void
  boss: string | null   // who this person escalates to and declines to: their manager, the owner, or nobody (the owner)
}) {
  const [editingProgress, setEditingProgress] = useState(false)
  const [open, setOpen] = useState(false)
  const detailsId = `details-${task.id}`
  const overdue = isOverdue(task)
  const done = task.status === 'done'
  const raw = task.deadline_date || task.deadline
  const used = done ? null : timeUsed(task)
  const awaitingAcceptance = task.acceptance === 'pending' && !done
  return (
    <li className={`px-4 py-4 border-t border-black/8 first:border-t-0 ${awaitingAcceptance ? 'bg-coral-wash/50' : ''}`}>
      {awaitingAcceptance && <AcceptBanner busy={busy} onDecide={onDecide} boss={boss} />}
      <div className="grid md:grid-cols-[minmax(0,1fr)_14rem] gap-x-6 gap-y-1.5">
        <div className="min-w-0">
          <p className={`text-label-lg text-ink ${done ? 'line-through decoration-ink-3' : ''}`}>{task.title}</p>
          <p className="text-[12px] text-ink-2 mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5">
            {meetingTitle && (
              <button onClick={onOpenMeeting} className="hover:text-coral-deep flex items-center gap-1"><Icon name="forum" size={14} />From “{meetingTitle}”</button>
            )}
            {!done && (task.progress ?? 0) > 0 && <span>{task.progress}% done</span>}
          </p>
        </div>
        <div className="flex flex-col md:items-end gap-1 text-[12px]">
          <p className="text-ink-3">Deadline</p>
          <DueChip task={task} />
          {daysUntil(raw) !== null && <span className="text-ink-2">{relativeDay(raw) === shortDate(raw) ? shortDate(raw) : `${relativeDay(raw)}, ${shortDate(raw)}`}</span>}
          {task.acceptance === 'declined' && <Chip tone="overdue">{boss ? `Declined, waiting for ${boss}` : 'Declined'}</Chip>}
        </div>
      </div>

      {open && (
        <div id={detailsId} className="mt-3 tile p-4 flex flex-col gap-3">
          {task.description && <div><p className="text-label-md text-ink-2">Summary</p><p className="text-body-sm text-ink mt-0.5">{task.description}</p></div>}
          {task.evidence_quote && (
            <div>
              <p className="text-label-md text-ink-2">What was said</p>
              <p className="text-body-sm text-ink-2 mt-0.5 border-l-2 border-black/15 pl-3 italic">
                “{task.evidence_quote}”{task.speaker ? <span className="not-italic text-ink-3">, {task.speaker}</span> : null}
              </p>
            </div>
          )}
          {used !== null && (
            <div className="max-w-md">
              <div className="flex justify-between text-[12px] text-ink-2 mb-1"><span>Time used</span><span>{Math.round(used * 100)}% of the time to the deadline</span></div>
              <ProgressBar value={used} tone={used >= 1 ? 'overdue' : used > 0.75 ? 'pending' : 'dark'} height={4} />
            </div>
          )}
          {!done && (task.progress ?? 0) > 0 && (
            <div className="max-w-md">
              <div className="flex justify-between text-[12px] mb-1"><span className="text-ink-2">Your progress{task.progressNote ? `: “${task.progressNote}”` : ''}</span><span className="text-ink font-semibold">{task.progress}%</span></div>
              <ProgressBar value={(task.progress ?? 0) / 100} tone="coral" height={4} />
            </div>
          )}
          {task.confidence !== undefined && task.confidence !== null && <p className="text-[12px] text-ink-2 flex items-center gap-1">The agent is {Math.round(task.confidence)}% confident it read this right<Icon name="verified" size={14} className="text-done" /></p>}
        </div>
      )}
      {editingProgress && <ProgressEditor task={task} busy={busy} onCancel={() => setEditingProgress(false)}
                                          onSave={async (v, n) => { await onProgress(v, n); setEditingProgress(false) }} />}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {done ? (
          <>
            <span className="text-label-md text-done flex items-center gap-1"><Icon name="check_circle" size={16} />Completed</span>
            <button disabled={busy} onClick={() => onStatus('pending')} className="btn btn-outline btn-sm">Reopen</button>
          </>
        ) : (
          <>
            <button disabled={busy} onClick={() => onStatus('done')} className="btn btn-primary btn-sm"><Icon name="check" size={16} />Mark done</button>
            {!editingProgress && <button disabled={busy} onClick={() => setEditingProgress(true)} className="btn btn-outline btn-sm"><Icon name="trending_up" size={16} />Update progress</button>}
            {boss && (task.status !== 'escalated'
              ? <button disabled={busy} onClick={() => onStatus('escalated')} className={`btn btn-sm ${overdue ? 'btn-danger' : 'btn-ghost'}`}><Icon name="flag" size={16} />Escalate</button>
              : <span className="text-label-md text-escalated flex items-center gap-1"><Icon name="flag" size={16} />Escalated to {boss}</span>)}
          </>
        )}
        <button type="button" onClick={() => setOpen(v => !v)} aria-expanded={open} aria-controls={detailsId} className="btn btn-ghost btn-sm ml-auto">
          <Icon name={open ? 'expand_less' : 'expand_more'} size={16} />{open ? 'Hide details' : 'Details'}
        </button>
      </div>
    </li>
  )
}

export default function EmployeeDashboard() {
  const { userProfile, user } = useAuth()
  const { toast } = useToast()
  const navigate = useNavigate()
  const [tasks, setTasks] = useState<Task[]>([])
  const [meetings, setMeetings] = useState<Meeting[]>([])
  const [loading, setLoading] = useState(true)
  const [filter, setFilter] = useState<Filter>('all')
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [welcomeDismissed, setWelcomeDismissed] = useState(true)
  const isStaff = userProfile?.role === 'pm' || userProfile?.role === 'manager'
  // Who a task is escalated to or declined to. The owner has nobody above them.
  const boss = userProfile?.role === 'employee' ? 'your manager' : userProfile?.role === 'manager' ? 'the owner' : null

  useEffect(() => {
    if (!user) return
    checkOverdueTasks().catch(() => {}).finally(fetchTasks)
    getMeetings().then(res => setMeetings(res.data)).catch(() => {})
    try { setWelcomeDismissed(localStorage.getItem(`welcome_dismissed_${user.uid}`) === '1') } catch { setWelcomeDismissed(false) }
  }, [user])

  async function fetchTasks() {
    try {
      const res = await getMyTasks()
      setTasks(res.data)
    } finally {
      setLoading(false)
    }
  }

  async function run(task: Task, action: () => Promise<unknown>, success: string, tone: ToastType = 'success') {
    setBusy(task.id)
    try {
      await action()
      toast(success, tone)
      await fetchTasks()
    } catch (err) {
      toast(detailMessage(err, 'Could not update the task'), 'error')
    } finally {
      setBusy(null)
    }
  }

  async function handleStatus(task: Task, status: TaskStatus) {
    setBusy(task.id)
    try {
      await updateTaskStatus(task.id, { status })
      const labels: Partial<Record<TaskStatus, string>> = { done: 'marked as done', escalated: `escalated to ${boss ?? 'the owner'}`, pending: 'reopened' }
      toast(`“${task.title}” ${labels[status] || status}`, status === 'done' ? 'success' : 'info')
      await fetchTasks()
    } catch (err) {
      toast(detailMessage(err, 'Could not update the task'), 'error')
    } finally {
      setBusy(null)
    }
  }

  const meetingTitles = useMemo(() => Object.fromEntries(meetings.map(m => [m.id, m.title])), [meetings])
  const groups = useMemo(() => ({
    pending: tasks.filter(t => t.status !== 'done' && !isOverdue(t)),
    done: tasks.filter(t => t.status === 'done'),
    overdue: tasks.filter(isOverdue),
  }), [tasks])
  const dueThisWeek = groups.pending.filter(t => { const d = daysUntil(t.deadline_date || t.deadline); return d !== null && d <= 7 }).length
  const rate = tasks.length ? groups.done.length / tasks.length : 0
  const nextDays = groups.pending.map(t => daysUntil(t.deadline_date || t.deadline)).filter((d): d is number => d !== null && d >= 0)
  const nextDueTask = nextDays.length ? groups.pending.find(t => daysUntil(t.deadline_date || t.deadline) === Math.min(...nextDays)) : undefined
  const nextDue = nextDueTask ? (() => { const raw = nextDueTask.deadline_date || nextDueTask.deadline; return relativeDay(raw) === shortDate(raw) ? shortDate(raw) : `${relativeDay(raw)}, ${shortDate(raw)}` })() : ''
  const weekStart = (() => { const d = new Date(); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() - ((d.getDay() + 6) % 7)); return d })()
  const lastWeekStart = new Date(weekStart.getTime() - 7 * 86400000)
  const doneIn = (from: Date, to: Date) => groups.done.filter(t => t.completedAt && new Date(t.completedAt) >= from && new Date(t.completedAt) < to).length
  const doneThisWeek = doneIn(weekStart, new Date(8.64e15))
  const doneLastWeek = doneIn(lastWeekStart, weekStart)
  const weekDelta = doneThisWeek - doneLastWeek
  const awaiting = tasks.filter(t => t.acceptance === 'pending' && t.status !== 'done')
  const myByMeeting = tasks.reduce<Record<string, { total: number; overdue: number; done: number }>>((acc, t) => {
    const m = acc[t.meeting_id] || (acc[t.meeting_id] = { total: 0, overdue: 0, done: 0 })
    m.total++; if (isOverdue(t)) m.overdue++; if (t.status === 'done') m.done++
    return acc
  }, {})

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase()
    const base = filter === 'all' ? tasks : filter === 'accept' ? tasks.filter(t => t.acceptance === 'pending' && t.status !== 'done') : groups[filter]
    const rank = (t: Task) => (t.status === 'done' ? 1e6 : t.acceptance === 'pending' ? -1e6 : isOverdue(t) ? -1e5 : daysUntil(t.deadline_date || t.deadline) ?? 1e5)
    return base
      .filter(t => !q || t.title.toLowerCase().includes(q) || (t.evidence_quote || '').toLowerCase().includes(q))
      .sort((a, b) => rank(a) - rank(b))
  }, [tasks, groups, filter, search])

  if (loading) return <Loading label="Loading your work…" />

  const firstName = (userProfile?.name || '').split(' ')[0]

  return (
    <div>
      {!welcomeDismissed && (
        <div className="bento p-4 mb-5 flex items-start gap-3">
          <div className="w-9 h-9 rounded-lg bg-coral text-white flex items-center justify-center shrink-0"><Icon name="auto_awesome" size={20} /></div>
          <div className="flex-1">
            <p className="text-label-lg text-ink">Your tasks come from what was said in meetings</p>
            <p className="text-body-sm text-ink-2 mt-0.5">After each meeting, the meeting agent turns spoken commitments into tasks, with the exact words they came from. Mark them done as you finish{boss ? `, or escalate to ${boss} if you’re blocked` : ''}.</p>
          </div>
          <button className="btn btn-ghost btn-sm" onClick={() => { setWelcomeDismissed(true); try { localStorage.setItem(`welcome_dismissed_${user?.uid}`, '1') } catch { /* private mode */ } }}>
            Got it <Icon name="close" size={16} />
          </button>
        </div>
      )}

      <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-3 mb-5">
        <div className="min-w-0">
          <h1 className="text-headline-lg text-ink">{greeting()}, <span className="capitalize">{firstName}</span></h1>
          <p className="text-body-md text-ink-2 mt-1">{userProfile?.role && ROLE_LABEL[userProfile.role]}, {tasks.length} task{tasks.length === 1 ? '' : 's'} assigned to you from meetings</p>
        </div>
      </div>

      <div className="bento mb-5 grid grid-cols-2 md:grid-cols-4 divide-x divide-black/8 [&>div]:p-4">
        <div className="col-span-2 md:col-span-1 border-b md:border-b-0 border-black/8">
          <p className="text-label-md text-ink-2">Tasks done</p>
          <p className="text-headline-md text-ink tabular-nums mt-1">{groups.done.length} <span className="text-body-md text-ink-2 font-normal">of {tasks.length} tasks</span></p>
          <div className="mt-2"><ProgressBar value={rate} tone="done" height={4} /></div>
          <p className="text-[12px] text-ink-2 mt-1.5">{doneThisWeek} finished this week{(doneThisWeek > 0 || doneLastWeek > 0) ? `, ${weekDelta >= 0 ? 'up' : 'down'} ${Math.abs(weekDelta)} vs last week` : ''}</p>
        </div>
        <div>
          <p className="text-label-md text-ink-2">Open tasks</p>
          <p className="text-headline-md text-ink tabular-nums mt-1">{groups.pending.length}</p>
          <p className="text-[12px] text-ink-2 mt-1.5">{nextDue ? `Next deadline: ${nextDue}` : 'No deadlines set'}{dueThisWeek ? `, ${dueThisWeek} due this week` : ''}</p>
        </div>
        <div>
          <p className="text-label-md text-ink-2">Overdue tasks</p>
          <p className={`text-headline-md tabular-nums mt-1 ${groups.overdue.length ? 'text-overdue' : 'text-ink'}`}>{groups.overdue.length}</p>
          {groups.overdue.length > 0
            ? <button onClick={() => setFilter('overdue')} className="text-[12px] font-semibold text-coral-deep hover:underline mt-1.5">Show overdue tasks</button>
            : <p className="text-[12px] text-ink-2 mt-1.5">No task is past its deadline</p>}
        </div>
        <div>
          <p className="text-label-md text-ink-2">Completion rate</p>
          <p className="text-headline-md text-ink tabular-nums mt-1">{Math.round(rate * 100)}%</p>
          <p className="text-[12px] text-ink-2 mt-1.5">of all tasks assigned to you</p>
        </div>
      </div>

      {awaiting.length > 0 && (
        <div className="rounded-card bg-coral-wash border border-coral/25 px-4 py-2.5 mb-4 flex items-center justify-between gap-3">
          <p className="text-label-lg text-ink flex items-center gap-2"><Icon name="assignment_ind" className="text-coral" />
            {awaiting.length} new task{awaiting.length > 1 ? 's' : ''} waiting for you to accept</p>
          <button onClick={() => setFilter('accept')} className="btn btn-primary btn-sm">Review</button>
        </div>
      )}

      <div className="bento p-2 mb-4 flex flex-col md:flex-row md:items-center justify-between gap-2">
        <Segmented<Filter> value={filter} onChange={setFilter} className="overflow-x-auto no-scrollbar" options={[
          { value: 'all', label: 'All tasks', count: tasks.length },
          ...(awaiting.length ? [{ value: 'accept' as const, label: 'To accept', count: awaiting.length }] : []),
          { value: 'pending', label: 'Pending', count: groups.pending.length },
          { value: 'done', label: 'Completed', count: groups.done.length },
          { value: 'overdue', label: 'Overdue', count: groups.overdue.length },
        ]} />
        <div className="relative md:w-72">
          <Icon name="search" size={18} className="absolute left-4 top-1/2 -translate-y-1/2 text-ink-3" />
          <input className="field pl-11" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search tasks or quotes…" />
        </div>
      </div>

      {tasks.length === 0 ? (
        <EmptyState icon="task_alt" title="No tasks yet" text="Tasks appear here once a meeting you were part of has been processed." />
      ) : visible.length === 0 ? (
        <EmptyState icon="filter_alt_off" title="Nothing here" action={<button className="btn btn-secondary" onClick={() => { setFilter('all'); setSearch('') }}>Show everything</button>} />
      ) : (
        <ul className="bento overflow-hidden">
          {visible.map(t => (
            <WorkCard key={t.id} task={t} meetingTitle={meetingTitles[t.meeting_id]} busy={busy === t.id} boss={boss}
                      onStatus={status => handleStatus(t, status)} onOpenMeeting={() => navigate(`/meeting/${t.meeting_id}`)}
                      onDecide={(accept, reason) => run(t, () => decideTask(t.id, accept, reason),
                                                         accept ? `Accepted “${t.title}”` : boss ? `Declined. ${boss[0].toUpperCase()}${boss.slice(1)} has been told why.` : 'Declined.', accept ? 'success' : 'info')}
                      onProgress={(progress, note) => run(t, () => updateTaskProgress(t.id, { progress, note }), progress === 100 ? `“${t.title}” completed` : `Progress saved: ${progress}%`)} />
          ))}
        </ul>
      )}

      {meetings.length > 0 && (
        <section className="mt-8" aria-label={isStaff ? 'Recent meetings' : 'Meetings you were part of'}>
          <div className="mb-3">
            <h2 className="text-headline-sm text-ink">{isStaff ? 'Recent meetings' : 'Meetings you were part of'}</h2>
            <p className="text-body-sm text-ink-2">Open one to read the minutes, decisions and risks.</p>
          </div>
          <ul className="bento overflow-hidden">
            {meetings.slice(0, 8).map(m => {
              const mine = myByMeeting[m.id]
              return (
                <li key={m.id} className="border-t border-black/8 first:border-t-0">
                  <button onClick={() => navigate(`/meeting/${m.id}`)} className="w-full px-4 py-3 text-left hover:bg-surface-container-low transition-colors grid grid-cols-[minmax(0,1fr)_auto] md:grid-cols-[minmax(0,1fr)_7rem_9rem_auto] items-center gap-x-4 gap-y-1">
                    <span className="min-w-0">
                      <span className="block text-label-lg text-ink truncate">{m.title}</span>
                      <span className="block text-[12px] text-ink-2 truncate">{[m.department, m.duration_minutes ? duration(m.duration_minutes, m.duration_estimated) : '', m.source === 'extension' ? 'Google Meet' : ''].filter(Boolean).join(', ')}</span>
                    </span>
                    <span className="hidden md:block text-body-sm text-ink-2">{relativeDay(m.date)}</span>
                    <span className="hidden md:block">{(m.participant_names?.length ?? 0) > 0 && <AvatarStack names={m.participant_names} max={4} size={24} />}</span>
                    <span className="flex items-center gap-2 justify-end">
                      {!mine ? <span className="text-[12px] text-ink-3">No tasks for you</span>
                        : mine.overdue ? <Chip tone="overdue">{mine.total} task{mine.total > 1 ? 's' : ''}, {mine.overdue} overdue</Chip>
                        : mine.done === mine.total ? <Chip tone="done">All {mine.total} done</Chip>
                        : <Chip tone="outline">{mine.total} task{mine.total > 1 ? 's' : ''}, {mine.done} done</Chip>}
                      <Icon name="chevron_right" size={18} className="text-ink-3" />
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </section>
      )}

      {isStaff && (
        <div className="rounded-card bg-panel text-white px-4 py-3 mt-8 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-4">
            <div className="w-9 h-9 rounded-lg bg-white/10 flex items-center justify-center"><Icon name="extension" size={20} /></div>
            <div>
              <p className="text-label-lg">Chrome extension: hands-free meeting capture</p>
              <p className="text-body-sm text-ink-3">Join a Google Meet and commitments are logged automatically, with speaker names.</p>
            </div>
          </div>
          <button onClick={() => navigate('/connect-extension')} className="btn btn-sm bg-white text-ink hover:bg-surface-container">Check extension status</button>
        </div>
      )}
    </div>
  )
}
