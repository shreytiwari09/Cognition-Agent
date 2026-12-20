import { Fragment, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { getMeeting } from '../api'
import { useMeetings } from '../hooks/useMeetings'
import ErrorBanner from '../components/ErrorBanner'
import Transcript from '../components/Transcript'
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

interface Loaded { text?: string; error?: string }

function MeetingRows({ meeting, open, transcript, onToggle, onRetry }: {
  meeting: Meeting
  open: boolean
  transcript: Loaded | undefined
  onToggle: () => void
  onRetry: () => void
}) {
  const [allTasks, setAllTasks] = useState(false)
  const st = MEETING_STATUS[meeting.status] || { label: meeting.status, tone: 'info' }
  const tasks = meeting.tasks || []
  const panelId = `transcript-${meeting.id}`
  return (
    <Fragment>
      <tr className="align-top border-t border-surface-container">
        <td className="px-4 py-4 font-mono text-[11px] text-ink-2 break-all w-24">{meeting.id}</td>
        <td className="px-4 py-4 min-w-44">
          <Link to={`/meeting/${meeting.id}`} className="text-label-lg text-ink hover:text-coral-deep">{meeting.title}</Link>
          {meeting.department && <p className="text-body-sm text-ink-2">{meeting.department}</p>}
        </td>
        <td className="px-4 py-4 text-body-sm text-ink whitespace-nowrap">{meetingDay(meeting.date)}</td>
        <td className="px-4 py-4 text-body-sm text-ink-2 min-w-56"><p className="line-clamp-3">{meeting.summary || 'No summary yet.'}</p></td>
        <td className="px-4 py-4"><Chip tone={st.tone} dot pulse={st.pulse}>{st.label}</Chip></td>
        <td className="px-4 py-4 min-w-60">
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
        <td className="px-4 py-4 text-right">
          <button type="button" className="btn btn-outline btn-sm" aria-expanded={open} aria-controls={panelId} aria-label={`${open ? 'Hide' : 'Show'} transcript of ${meeting.title}`} onClick={onToggle}>
            <Icon name="description" size={16} />{open ? 'Hide' : 'Transcript'}
          </button>
        </td>
      </tr>
      {open && (
        <tr id={panelId}>
          <td colSpan={7} className="px-4 pb-4">
            <div className="tile p-5">
              {!transcript ? <p role="status" className="text-body-sm text-ink-2 flex items-center gap-2"><Spinner size={14} />Loading transcript…</p>
                : transcript.error ? (
                  <p role="alert" className="text-body-sm text-overdue flex flex-wrap items-center gap-3">{transcript.error}<button type="button" className="btn btn-outline btn-sm" onClick={onRetry}>Retry</button></p>
                ) : transcript.text ? <Transcript text={transcript.text} />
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
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [person, setPerson] = useState('')
  const [openId, setOpenId] = useState('')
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

  async function loadTranscript(id: string) {
    setTranscripts(({ ...next }) => { delete next[id]; return next })
    try {
      const res = await getMeeting(id)
      setTranscripts(prev => ({ ...prev, [id]: { text: res.data.transcript || '' } }))
    } catch (err) {
      setTranscripts(prev => ({ ...prev, [id]: { error: detailMessage(err, 'Could not load the transcript.') } }))
    }
  }

  function toggle(id: string) {
    if (openId === id) { setOpenId(''); return }
    setOpenId(id)
    if (!transcripts[id] || transcripts[id].error) void loadTranscript(id)
  }

  return (
    <div>
      <SectionHeader
        eyebrow={<><Icon name="forum" size={15} />Every meeting</>}
        title="Meetings"
        subtitle="Each meeting with its summary, tasks and transcript. Open one to see minutes, decisions and risks."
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
        <label className="flex flex-col gap-1"><span className="eyebrow text-ink-2">From</span><input type="date" className="field" value={from} onChange={e => setFrom(e.target.value)} /></label>
        <label className="flex flex-col gap-1"><span className="eyebrow text-ink-2">To</span><input type="date" className="field" value={to} onChange={e => setTo(e.target.value)} /></label>
        <label className="flex flex-col gap-1"><span className="eyebrow text-ink-2">Person</span>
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
              <tr>{['ID', 'Title', 'Meeting date', 'Summary', 'Status', 'Tasks and assignees', 'Transcript'].map(h => <th key={h} scope="col" className="eyebrow text-ink-3 px-4 py-3">{h}</th>)}</tr>
            </thead>
            <tbody>
              {shown.map(m => <MeetingRows key={m.id} meeting={m} open={openId === m.id} transcript={transcripts[m.id]}
                                           onToggle={() => toggle(m.id)} onRetry={() => void loadTranscript(m.id)} />)}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
