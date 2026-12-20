import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getTeamWork } from '../api'
import ErrorBanner from '../components/ErrorBanner'
import { Avatar, Chip, EmptyState, Icon, Loading, SectionHeader } from '../components/ui'
import { detailMessage } from '../lib/errors'
import { ROLE_LABEL, dayDate, dayKey, shortDate } from '../lib/format'
import type { TeamWorkMember, TeamWorkTask, Tone } from '../types'

type Group = 'overdue' | 'waiting' | 'accepted' | 'declined' | 'done'
const GROUPS: { value: Group; label: string; tone: Tone }[] = [
  { value: 'overdue', label: 'Overdue', tone: 'overdue' },
  { value: 'waiting', label: 'Waiting to accept', tone: 'pending' },
  { value: 'accepted', label: 'Accepted', tone: 'info' },
  { value: 'declined', label: 'Declined', tone: 'escalated' },
  { value: 'done', label: 'Done', tone: 'done' },
]

// Each task sits in one group: finished first, then refused (it needs a new owner), then late
const groupOf = (t: TeamWorkTask): Group =>
  t.status === 'done' ? 'done' : t.acceptance === 'declined' ? 'declined' : t.overdue ? 'overdue' : t.acceptance === 'accepted' ? 'accepted' : 'waiting'

function TaskRow({ task }: { task: TeamWorkTask }) {
  const day = dayKey(task.deadline)
  const meta = [
    task.meeting_title,
    day ? `Due ${shortDate(dayDate(day))}` : task.deadline,
    task.progress ? `${task.progress}%` : '',
    groupOf(task) === 'overdue' && task.acceptance !== 'accepted' ? 'Not accepted yet' : '',
  ].filter(Boolean).join(' · ')
  return (
    <li className="text-body-sm">
      {task.meeting_id ? <Link to={`/meeting/${task.meeting_id}`} className="text-ink font-semibold hover:text-coral-deep">{task.title}</Link> : <span className="text-ink font-semibold">{task.title}</span>}
      {meta && <p className="text-[12px] text-ink-2">{meta}</p>}
      {task.acceptance === 'declined' && <p className="text-[12px] text-escalated">Reason: {task.decline_reason || 'none given'}</p>}
    </li>
  )
}

function PersonCard({ member, managerName }: { member: TeamWorkMember; managerName?: string }) {
  const about = [ROLE_LABEL[member.role], member.job_title, member.department, managerName ? `Team of ${managerName}` : ''].filter(Boolean).join(' · ')
  return (
    <article aria-label={member.name} className="bento p-6">
      <div className="flex items-center gap-3">
        <Avatar name={member.name} size={44} />
        <div className="min-w-0">
          <h2 className="text-headline-sm text-ink capitalize">{member.name}</h2>
          <p className="text-body-sm text-ink-2">{about}</p>
        </div>
      </div>
      {member.tasks.length === 0 ? <p className="text-body-sm text-ink-3 mt-4">No tasks yet.</p> : (
        <div className="mt-4 flex flex-col gap-4">
          {GROUPS.map(g => {
            const tasks = member.tasks.filter(t => groupOf(t) === g.value)
            if (!tasks.length) return null
            return (
              <section key={g.value} aria-label={g.label}>
                <Chip tone={g.tone}>{g.label} · {tasks.length}</Chip>
                <ul className="mt-2 flex flex-col gap-2">{tasks.map(t => <TaskRow key={t.id} task={t} />)}</ul>
              </section>
            )
          })}
        </div>
      )}
    </article>
  )
}

export default function TeamWorkPage() {
  const [members, setMembers] = useState<TeamWorkMember[] | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [search, setSearch] = useState('')

  const fetchWork = useCallback(async () => {
    try {
      const res = await getTeamWork()
      setMembers(res.data.members)
      setError('')
    } catch (err) {
      setError(detailMessage(err, 'Could not load your team’s work.'))
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => { void fetchWork() }, [fetchWork])
  const retry = () => { setBusy(true); void fetchWork() }

  const q = search.trim().toLowerCase()
  const shown = (members || []).filter(m => !q || [m.name, m.job_title, m.department].some(v => (v || '').toLowerCase().includes(q)))

  return (
    <div>
      <SectionHeader
        eyebrow={<><Icon name="group" size={15} />Who is doing what</>}
        title="Team"
        subtitle="Each person’s tasks: waiting to accept, accepted, declined, done and overdue."
        actions={<button type="button" onClick={retry} disabled={busy} className="btn btn-secondary"><Icon name="refresh" size={18} />Refresh</button>}
      />
      {error && <ErrorBanner message={error} onRetry={retry} busy={busy} />}
      {members === null ? (error ? null : <Loading label="Loading your team…" />) : members.length === 0 ? (
        <EmptyState icon="group" title="No one on your team yet" text="Invite people and their tasks will show up here."
                    action={<Link to="/manager?tab=members" className="btn btn-primary">Invite people</Link>} />
      ) : (
        <>
          <input className="field mb-5 md:max-w-80" aria-label="Search people" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search by name, job or department…" />
          {shown.length === 0 ? <EmptyState icon="search_off" title="Nobody matches your search" /> : (
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-5 items-start">
              {shown.map(m => <PersonCard key={m.uid} member={m} managerName={members.find(x => x.uid === m.manager_id)?.name} />)}
            </div>
          )}
        </>
      )}
    </div>
  )
}
