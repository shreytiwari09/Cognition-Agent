import { Fragment, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { getMeeting, regenerateSummary } from '../api'
import { useAuth } from '../contexts/AuthContext'
import { useToast } from '../contexts/ToastContext'
import { ChatPanel } from '../components/MeetingChatPanel'
import { useMeetings } from '../hooks/useMeetings'
import ErrorBanner from '../components/ErrorBanner'
import Transcript from '../components/Transcript'
import { Markdown } from '../components/Minutes'
import { parseSections } from '../lib/minutes'
import { Chip, EmptyState, Icon, Loading, SectionHeader, Segmented, Spinner } from '../components/ui'
import { detailMessage } from '../lib/errors'
import { MEETING_STATUS, TASK_STATUS, dayKey, meetingDay, titleCase } from '../lib/format'
import type { Meeting } from '../types'

// 'processing' also covers executing, 'failed' also covers cancelled
type StatusFilter = 'all' | 'awaiting_approval' | 'processing' | 'completed' | 'failed'
const FILTER_OF: Record<Meeting['status'], StatusFilter> = {
  processing: 'processing', executing: 'processing', awaiting_approval: 'awaiting_approval', completed: 'completed', failed: 'failed', cancelled: 'failed',
}
const TASKS_SHOWN = 3

const peopleOf = (m: Meeting) => [...(m.participant_names || []), ...(m.tasks || []).map(t => t.owner_name || '')].filter(Boolean)

type Tab = 'minutes' | 'transcript'
interface Loaded { text?: string; mom?: string; error?: string }

// The minutes of a meeting, section by section, right under its row. Owners and managers can copy and rewrite them.
function MinutesBody({ mom, meetingId, canManage, regenerating, onRegenerate }: {
  mom?: string; meetingId: string; canManage: boolean; regenerating: boolean; onRegenerate: () => void
}) {
  const { toast } = useToast()
  const sections = mom && mom.includes('## ') ? parseSections(mom) : []
  const rewrite = canManage && (
    <button type="button" disabled={regenerating} className="btn btn-secondary btn-sm" onClick={onRegenerate}>
      <Icon name={regenerating ? 'progress_activity' : mom ? 'refresh' : 'auto_awesome'} size={16} className={regenerating ? 'anim-spin' : ''} />
      {regenerating ? 'Writing minutes…' : mom ? 'Regenerate' : 'Generate minutes'}
    </button>
  )
  if (!mom) return (
    <div className="flex flex-wrap items-center gap-3">
      <p className="text-body-sm text-ink-2">No minutes yet.</p>{rewrite}
    </div>
  )
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="btn btn-secondary btn-sm" onClick={() => { void navigator.clipboard.writeText(mom); toast('Minutes copied', 'success') }}><Icon name="content_copy" size={16} />Copy</button>
        {rewrite}
        <Link to={`/meeting/${meetingId}`} className="btn btn-ghost btn-sm ml-auto">Open the full meeting</Link>
      </div>
      {sections.length === 0 ? <div className="flex flex-col gap-2"><Markdown lines={mom.split('\n')} /></div> : sections.map(sec => (
        <section key={sec.title}>
          <h3 className="text-label-lg text-ink mb-1.5">{sec.title}</h3>
          <ul className="flex flex-col gap-1.5"><Markdown lines={sec.lines} /></ul>
        </section>
      ))}
    </div>
  )
}

function MeetingRows({ meeting, tab, transcript, onToggle, onRetry, onChat, regenerating, onRegenerate }: {
  meeting: Meeting
  tab: Tab | null          // which panel is open under this row, if any
  transcript: Loaded | undefined
  onToggle: (tab: Tab) => void
  onRetry: () => void
  onChat?: () => void   // only owners and managers can chat with a meeting, and rewrite its minutes
  regenerating: boolean
  onRegenerate: () => void
}) {
  const [allTasks, setAllTasks] = useState(false)
  const st = MEETING_STATUS[meeting.status] || { label: meeting.status, tone: 'info' }
  const tasks = meeting.tasks || []
  const open = tab === 'transcript'
  const panelId = `${tab ?? 'transcript'}-${meeting.id}`
  return (
    <Fragment>
      <tr className="align-top border-t border-surface-container">
        <td className="px-3 py-3 font-mono text-[12px] text-ink-2 whitespace-nowrap"><span className="block max-w-[6.5rem] truncate" title={meeting.id}>{meeting.id}</span></td>
        <td className="px-3 py-3 min-w-40">
          <Link to={`/meeting/${meeting.id}`} className="text-label-lg text-ink hover:text-coral-deep">{meeting.title}</Link>
          {meeting.department && <p className="text-body-sm text-ink-2">{meeting.department}</p>}
        </td>
        <td className="px-3 py-3 text-body-sm text-ink whitespace-nowrap">{meetingDay(meeting.date)}</td>
        <td className="px-3 py-3 text-body-sm text-ink-2 min-w-48 max-w-72"><p className="line-clamp-2">{meeting.summary || 'No summary yet.'}</p></td>
        <td className="px-3 py-3">
          <Chip tone={st.tone} dot pulse={st.pulse}>{st.label}</Chip>
          {(meeting.open_risk_count ?? 0) > 0 && <Link to={`/meeting/${meeting.id}`} className="block mt-1.5"><Chip tone="overdue"><Icon name="report" size={12} />{meeting.open_risk_count} open risk{meeting.open_risk_count === 1 ? '' : 's'}</Chip></Link>}
        </td>
        <td className="px-3 py-3 min-w-52">
          {tasks.length === 0 ? <p className="text-body-sm text-ink-3">No tasks</p> : (
            <ul className="flex flex-col gap-1.5">
              {(allTasks ? tasks : tasks.slice(0, TASKS_SHOWN)).map(t => (
                <li key={t.id} className="text-body-sm text-ink">
                  {t.title}
                  <span className="block text-[12px] text-ink-2">{titleCase(t.owner_name) || 'Unassigned'} · {TASK_STATUS[t.status]?.label || t.status}{t.acceptance === 'declined' ? ' · Declined' : ''}</span>
                </li>
              ))}
            </ul>
          )}
          {tasks.length > TASKS_SHOWN && (
            <button type="button" className="mt-1.5 text-label-md text-coral-deep hover:underline" onClick={() => setAllTasks(v => !v)}>
              {allTasks ? 'Show fewer' : `+${tasks.length - TASKS_SHOWN} more`}
            </button>
          )}
        </td>
        <td className="px-3 py-3"><div className="flex flex-wrap justify-end gap-2 min-w-44">
          {onChat && (
            <button type="button" className="btn btn-outline btn-sm" aria-label={`Ask ${meeting.title}`} onClick={onChat}>
              <Icon name="auto_awesome" size={16} />Ask
            </button>
          )}
          <button type="button" className="btn btn-outline btn-sm" aria-expanded={tab === 'minutes'} aria-controls={`minutes-${meeting.id}`} aria-label={`${tab === 'minutes' ? 'Hide' : 'Show'} minutes of ${meeting.title}`} onClick={() => onToggle('minutes')}>
            <Icon name="summarize" size={16} />{tab === 'minutes' ? 'Hide' : 'Minutes'}
          </button>
          <button type="button" className="btn btn-outline btn-sm" aria-expanded={open} aria-controls={`transcript-${meeting.id}`} aria-label={`${open ? 'Hide' : 'Show'} transcript of ${meeting.title}`} onClick={() => onToggle('transcript')}>
            <Icon name="description" size={16} />{open ? 'Hide' : 'Transcript'}
          </button>
          </div>
        </td>
      </tr>
      {tab && (
        <tr id={panelId}>
          <td colSpan={7} className="px-4 pb-4">
            <div className="tile p-5">
              {!transcript ? <p role="status" className="text-body-sm text-ink-2 flex items-center gap-2"><Spinner size={14} />{tab === 'minutes' ? 'Loading minutes…' : 'Loading transcript…'}</p>
                : transcript.error ? (
                  <p role="alert" className="text-body-sm text-overdue flex flex-wrap items-center gap-3">{transcript.error}<button type="button" className="btn btn-outline btn-sm" onClick={onRetry}>Retry</button></p>
                ) : tab === 'minutes' ? <MinutesBody mom={transcript.mom} meetingId={meeting.id} canManage={!!onChat} regenerating={regenerating} onRegenerate={onRegenerate} />
                  : transcript.text ? <Transcript text={transcript.text} />
                    : <p className="text-body-sm text-ink-2">No transcript is available to you for this meeting.</p>}
            </div>
          </td>
        </tr>
      )}
    </Fragment>
  )
}

export default function MeetingsPage() {
  const { meetings, loading, error, refresh } = useMeetings()
  const navigate = useNavigate()
  const { userProfile } = useAuth()
  const canChat = userProfile?.role === 'pm' || userProfile?.role === 'manager'
  const [chatId, setChatId] = useState('')
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [person, setPerson] = useState('')
  const { toast } = useToast()
  const [params] = useSearchParams()
  const [open, setOpen] = useState<{ id: string; tab: Tab } | null>(null)
  const [regenerating, setRegenerating] = useState('')   // id of the meeting whose minutes are being rewritten
  const poll = useRef<ReturnType<typeof setInterval> | null>(null)
  useEffect(() => () => { if (poll.current) clearInterval(poll.current) }, [])
  const [transcripts, setTranscripts] = useState<Record<string, Loaded>>({})

  const counts = { awaiting: 0, processing: 0, completed: 0, failed: 0 }
  for (const m of meetings) { const f = FILTER_OF[m.status]; if (f === 'awaiting_approval') counts.awaiting += 1; else if (f !== 'all') counts[f] += 1 }

  // One entry per person, whatever case their name was saved in
  const people = [...new Map(meetings.flatMap(peopleOf).map(n => [n.toLowerCase(), titleCase(n)])).entries()].sort((a, b) => a[1].localeCompare(b[1]))

  const q = search.trim().toLowerCase()
  const shown = meetings.filter(m => {
    const day = dayKey(m.date)
    return (statusFilter === 'all' || FILTER_OF[m.status] === statusFilter)
      && (!from || day >= from) && (!to || day <= to)
      && (!person || peopleOf(m).some(n => n.toLowerCase() === person))
      && (!q || [m.id, m.title, m.department, m.summary, ...(m.tasks || []).flatMap(t => [t.title, t.owner_name])].some(v => (v || '').toLowerCase().includes(q)))
  })
  const filtering = !!(q || from || to || person || statusFilter !== 'all')
  const clear = () => { setSearch(''); setStatusFilter('all'); setFrom(''); setTo(''); setPerson('') }

  async function loadTranscript(id: string, tab: Tab = 'transcript') {
    setTranscripts(({ ...next }) => { delete next[id]; return next })
    try {
      const res = await getMeeting(id)
      setTranscripts(prev => ({ ...prev, [id]: { text: res.data.transcript || '', mom: res.data.mom || '' } }))
    } catch (err) {
      setTranscripts(prev => ({ ...prev, [id]: { error: detailMessage(err, `Could not load the ${tab === 'minutes' ? 'minutes' : 'transcript'}.`) } }))
    }
  }

  async function regenerate(id: string) {
    setRegenerating(id)
    toast('The Summary agent is writing the minutes…', 'info', 6000)
    const before = transcripts[id]?.mom
    try {
      await regenerateSummary(id)
      const started = Date.now()
      poll.current = setInterval(async () => {
        try {
          const res = await getMeeting(id)
          const mom = res.data.mom || ''
          if (mom.includes('## ') && mom !== before) {
            if (poll.current) clearInterval(poll.current)
            setTranscripts(prev => ({ ...prev, [id]: { ...prev[id], mom } })); setRegenerating(''); toast('Minutes of Meeting ready', 'success'); refresh()
          } else if (Date.now() - started > 120000) {
            if (poll.current) clearInterval(poll.current)
            setRegenerating(''); toast('The minutes are taking longer than usual. Check back in a minute.', 'info')
          }
        } catch { /* keep polling */ }
      }, 5000)
    } catch {
      setRegenerating(''); toast('Could not start the Summary agent', 'error')
    }
  }

  // The meeting page links here with ?open=minutes:<id>
  useEffect(() => {
    const wanted = params.get('open')
    if (wanted?.startsWith('minutes:')) {
      const id = wanted.slice('minutes:'.length)
      setOpen({ id, tab: 'minutes' })
      void loadTranscript(id, 'minutes')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  function toggle(id: string, tab: Tab) {
    if (open?.id === id && open.tab === tab) { setOpen(null); return }
    setOpen({ id, tab })
    if (!transcripts[id] || transcripts[id].error) void loadTranscript(id, tab)
  }

  return (
    <div>
      <SectionHeader
        title="Meetings"
        subtitle="Each meeting with its summary and tasks. Read the minutes or the transcript right here, or ask it a question."
        actions={<>
          <button onClick={refresh} className="btn btn-secondary"><Icon name="refresh" size={18} />Refresh</button>
          <button onClick={() => navigate('/pm?upload=1')} className="btn btn-primary"><Icon name="cloud_upload" size={18} />Upload transcript</button>
        </>}
      />

      <div className="bento p-2 mb-3 flex flex-col md:flex-row md:items-center justify-between gap-2">
        <Segmented<StatusFilter>
          value={statusFilter} onChange={setStatusFilter} className="overflow-x-auto no-scrollbar"
          options={[
            // A meeting waiting for approval is what a manager has to act on, so its filter comes first when there is one
            ...(counts.awaiting > 0 || statusFilter === 'awaiting_approval' ? [{ value: 'awaiting_approval' as const, label: 'Needs approval', count: counts.awaiting }] : []),
            { value: 'all', label: 'All', count: meetings.length },
            { value: 'processing', label: 'Processing', count: counts.processing },
            { value: 'completed', label: 'Completed', count: counts.completed },
            { value: 'failed', label: 'Failed', count: counts.failed },
          ]}
        />
        <div className="relative md:w-80">
          <Icon name="search" size={18} className="absolute left-4 top-1/2 -translate-y-1/2 text-ink-3" />
          <input className="field pl-11" aria-label="Search meetings" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search title, summary, task, ID…" />
        </div>
      </div>
      <div className="flex flex-wrap items-end gap-3 mb-6">
        <label className="flex flex-col gap-1"><span className="text-label-md text-ink-2">From</span><input type="date" className="field" value={from} onChange={e => setFrom(e.target.value)} /></label>
        <label className="flex flex-col gap-1"><span className="text-label-md text-ink-2">To</span><input type="date" className="field" value={to} onChange={e => setTo(e.target.value)} /></label>
        <label className="flex flex-col gap-1"><span className="text-label-md text-ink-2">Person</span>
          <select className="field" value={person} onChange={e => setPerson(e.target.value)}>
            <option value="">Anyone</option>
            {people.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        {filtering && <button type="button" onClick={clear} className="btn btn-ghost btn-sm mb-1.5">Clear filters</button>}
      </div>

      {error && <ErrorBanner message={error} onRetry={refresh} />}

      {loading ? <Loading label="Loading meetings…" /> : meetings.length === 0 ? (error ? null : (
        <EmptyState icon="mic" title="No meetings yet" text="Upload a transcript and it will show up here."
                    action={<button className="btn btn-primary" onClick={() => navigate('/pm?upload=1')}><Icon name="cloud_upload" size={18} />Upload transcript</button>} />
      )) : shown.length === 0 ? (
        <EmptyState icon="search_off" title="No meetings match your search" action={<button className="btn btn-secondary" onClick={clear}>Clear filters</button>} />
      ) : (
        <div className="bento overflow-x-auto">
          <table className="w-full text-left">
            <thead>
              <tr>{['ID', 'Title', 'Meeting date', 'Summary', 'Status', 'Tasks and assignees', 'Ask or read'].map(h => <th key={h} scope="col" className="text-label-md text-ink-2 px-3 py-2.5 whitespace-nowrap border-b border-black/8 bg-surface-container-low/60">{h}</th>)}</tr>
            </thead>
            <tbody>
              {shown.map(m => <MeetingRows key={m.id} meeting={m} tab={open?.id === m.id ? open.tab : null} transcript={transcripts[m.id]}
                                           onToggle={tab => toggle(m.id, tab)} onRetry={() => void loadTranscript(m.id, open?.id === m.id ? open.tab : 'transcript')}
                                           onChat={canChat ? () => setChatId(m.id) : undefined}
                                           regenerating={regenerating === m.id} onRegenerate={() => void regenerate(m.id)} />)}
            </tbody>
          </table>
        </div>
      )}

      {chatId && (
        <div className="fixed inset-0 z-60 bg-black/30 flex justify-end" onClick={() => setChatId('')}>
          <div className="w-full max-w-md h-full p-4 flex items-start" onClick={e => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Ask this meeting">
            <div className="w-full"><ChatPanel key={chatId} meetingId={chatId} autoFocus onClose={() => setChatId('')}
                                              subtitle={meetings.find(m => m.id === chatId)?.title} /></div>
          </div>
        </div>
      )}
    </div>
  )
}
