import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getTeamWork } from '../api'
import ErrorBanner from '../components/ErrorBanner'
import { Avatar, Chip, EmptyState, Icon, Loading, SectionHeader, Segmented } from '../components/ui'
import { detailMessage } from '../lib/errors'
import { ROLE_LABEL, dayDate, dayKey, shortDate } from '../lib/format'
import type { TeamWorkMember, TeamWorkTask, Tone } from '../types'

type Group = 'escalated' | 'overdue' | 'waiting' | 'accepted' | 'declined' | 'done'
const GROUPS: { value: Group; label: string; tone: Tone }[] = [
  { value: 'escalated', label: 'Escalated to you', tone: 'escalated' },
  { value: 'overdue', label: 'Overdue', tone: 'overdue' },
  { value: 'waiting', label: 'Waiting to accept', tone: 'pending' },
  { value: 'accepted', label: 'Accepted', tone: 'info' },
  { value: 'declined', label: 'Declined', tone: 'escalated' },
  { value: 'done', label: 'Done', tone: 'done' },
]

// Each task sits in one group: finished first, then escalated (the assignee is blocked), then refused (it needs a new owner), then late
const groupOf = (t: TeamWorkTask): Group =>
  t.status === 'done' ? 'done' : t.status === 'escalated' ? 'escalated' : t.acceptance === 'declined' ? 'declined' : t.overdue ? 'overdue' : t.acceptance === 'accepted' ? 'accepted' : 'waiting'

function TaskRow({ task }: { task: TeamWorkTask }) {
  const day = dayKey(task.deadline)
  const meta = [
    task.meeting_title,
    day ? `Due ${shortDate(dayDate(day))}` : task.deadline,
    task.progress ? `${task.progress}%` : '',
    groupOf(task) === 'overdue' && task.acceptance !== 'accepted' ? 'Not accepted yet' : '',
  ].filter(Boolean).join(' · ')
  return (
    <li className="text-body-sm leading-snug">
      {task.meeting_id ? <Link to={`/meeting/${task.meeting_id}?task=${task.id}`} className="text-ink font-medium hover:text-coral-deep">{task.title}</Link> : <span className="text-ink font-medium">{task.title}</span>}
      {meta && <p className="text-[12px] text-ink-2">{meta}</p>}
      {task.acceptance === 'declined' && <p className="text-[12px] text-escalated">Reason: {task.decline_reason || 'none given'}</p>}
    </li>
  )
}

// One row per person: who they are on the left, their tasks grouped by state on the right
function PersonRow({ member, managerName }: { member: TeamWorkMember; managerName?: string }) {
  const about = [ROLE_LABEL[member.role], member.job_title, member.department, managerName ? `Team of ${managerName}` : ''].filter(Boolean).join(' · ')
  const groups = GROUPS.map(g => ({ ...g, tasks: member.tasks.filter(t => groupOf(t) === g.value) })).filter(g => g.tasks.length)
  return (
    <article aria-label={member.name} className="grid md:grid-cols-[17rem_minmax(0,1fr)] gap-x-6 gap-y-3 px-4 py-4 border-t border-black/8 first:border-t-0">
      <div className="flex items-start gap-3 min-w-0">
        <Avatar name={member.name} size={36} />
        <div className="min-w-0">
          <h2 className="text-label-lg text-ink capitalize">{member.name}</h2>
          <p className="text-body-sm text-ink-2">{about}</p>
          {groups.length > 0 && (
            <p className="text-[12px] text-ink-2 mt-1">{member.tasks.length} task{member.tasks.length === 1 ? '' : 's'}</p>
          )}
        </div>
      </div>
      {member.tasks.length === 0 ? <p className="text-body-sm text-ink-3">No tasks yet.</p> : (
        <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-x-6 gap-y-4 content-start">
          {groups.map(g => (
            <section key={g.value} aria-label={g.label} className="min-w-0">
              <Chip tone={g.tone}>{g.label} · {g.tasks.length}</Chip>
              <ul className="mt-2 flex flex-col gap-2">{g.tasks.map(t => <TaskRow key={t.id} task={t} />)}</ul>
            </section>
          ))}
        </div>
      )}
    </article>
  )
}

// ── Hierarchy view: owner at the top, managers below, each manager's employees under them ──
interface OrgNode { member?: TeamWorkMember; label?: string; kids: OrgNode[] }

function buildOrg(members: TeamWorkMember[]): OrgNode[] {
  const byId = new Map(members.map(m => [m.uid, m]))
  const owner = members.find(m => m.role === 'pm')
  const nodes = new Map<string, OrgNode>(members.map(m => [m.uid, { member: m, kids: [] }]))
  const roots: OrgNode[] = []
  const unassigned: OrgNode = { label: 'No team yet', kids: [] }   // employees whose manager is not in this company
  for (const m of members) {
    const node = nodes.get(m.uid)!
    const manager = m.manager_id && m.manager_id !== m.uid ? nodes.get(m.manager_id) : undefined
    if (manager && byId.get(m.manager_id!)?.role === 'manager') manager.kids.push(node)
    else if (m.role === 'employee') unassigned.kids.push(node)
    else if (m.role === 'manager' && owner) nodes.get(owner.uid)!.kids.push(node)
    else roots.push(node)
  }
  if (unassigned.kids.length) {
    const top = owner ? nodes.get(owner.uid)! : null
    if (top) top.kids.push(unassigned); else roots.push(unassigned)
  }
  return roots
}

export function OrgCard({ member, showTasks = true }: { member: TeamWorkMember; showTasks?: boolean }) {
  const open = member.tasks.filter(t => t.status !== 'done').length
  const late = member.tasks.filter(t => groupOf(t) === 'overdue').length
  const done = member.tasks.filter(t => t.status === 'done').length
  const sub = [member.job_title, member.department].filter(Boolean).join(' · ')
  return (
    <div className="bento w-52 p-3 text-left">
      <div className="flex items-center gap-2.5">
        <Avatar name={member.name} size={32} />
        <div className="min-w-0">
          <p className="text-label-lg text-ink capitalize truncate">{member.name}</p>
          <p className="text-[12px] text-ink-2 truncate">{ROLE_LABEL[member.role]}{sub ? ` · ${sub}` : ''}</p>
        </div>
      </div>
      {showTasks && (
        <div className="flex flex-wrap gap-1.5 mt-2.5">
          {member.tasks.length === 0 ? <span className="text-[12px] text-ink-3">No tasks yet</span> : (
            <>
              <Chip tone="info">{open} open</Chip>
              {late > 0 && <Chip tone="overdue">{late} overdue</Chip>}
              {done > 0 && <Chip tone="done">{done} done</Chip>}
            </>
          )}
        </div>
      )}
    </div>
  )
}

function OrgBranch({ node, showTasks }: { node: OrgNode; showTasks: boolean }) {
  return (
    <li>
      {node.member ? <OrgCard member={node.member} showTasks={showTasks} /> : (
        <div className="rounded-xl border border-dashed border-black/20 px-4 py-2.5 text-body-sm text-ink-2">
          {node.label} <span className="text-ink-3">· {node.kids.length}</span>
        </div>
      )}
      {node.kids.length > 0 && <ul>{node.kids.map(k => <OrgBranch key={k.member?.uid ?? k.label} node={k} showTasks={showTasks} />)}</ul>}
    </li>
  )
}

export function OrgChart({ members, showTasks = true }: { members: TeamWorkMember[]; showTasks?: boolean }) {
  const roots = buildOrg(members)
  return (
    <div className="bento p-6 overflow-x-auto">
      <div className="orgtree" aria-label="Team hierarchy">
        <ul>{roots.map(r => <OrgBranch key={r.member?.uid ?? r.label} node={r} showTasks={showTasks} />)}</ul>
      </div>
    </div>
  )
}

export default function TeamWorkPage() {
  const [members, setMembers] = useState<TeamWorkMember[] | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [search, setSearch] = useState('')
  const [view, setViewState] = useState<'list' | 'hierarchy'>(() => (localStorage.getItem('meetingos_team_view') === 'hierarchy' ? 'hierarchy' : 'list'))
  const setView = (v: 'list' | 'hierarchy') => { setViewState(v); localStorage.setItem('meetingos_team_view', v) }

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
        title="Team"
        subtitle="Each person’s tasks: waiting to accept, accepted, declined, done and overdue."
        actions={<div className="flex items-center gap-2">
          <Link to="/manager?tab=members" className="btn btn-primary"><Icon name="person_add" size={18} />Invite people</Link>
          <button type="button" onClick={retry} disabled={busy} className="btn btn-secondary"><Icon name="refresh" size={18} />Refresh</button>
        </div>}
      />
      {error && <ErrorBanner message={error} onRetry={retry} busy={busy} />}
      {members === null ? (error ? null : <Loading label="Loading your team…" />) : members.length === 0 ? (
        <EmptyState icon="group" title="No one on your team yet" text="Invite people and their tasks will show up here."
                    action={<Link to="/manager?tab=members" className="btn btn-primary">Invite people</Link>} />
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
            {view === 'list'
              ? <input className="field md:max-w-80" aria-label="Search people" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search by name, job or department…" />
              : <p className="text-body-sm text-ink-2">Who reports to whom, with each person’s task load.</p>}
            <Segmented value={view} onChange={setView} options={[{ value: 'list', label: 'List' }, { value: 'hierarchy', label: 'Hierarchy' }]} />
          </div>
          {view === 'hierarchy' ? <OrgChart members={members} /> : shown.length === 0 ? <EmptyState icon="search_off" title="Nobody matches your search" /> : (
            <div className="bento overflow-hidden">
              {shown.map(m => <PersonRow key={m.uid} member={m} managerName={members.find(x => x.uid === m.manager_id)?.name} />)}
            </div>
          )}
        </>
      )}
    </div>
  )
}
