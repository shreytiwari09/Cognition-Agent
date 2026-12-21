import { useEffect, useState } from 'react'
import { getCompanyDirectory } from '../api'
import ErrorBanner from '../components/ErrorBanner'
import { Avatar, EmptyState, Loading, SectionHeader, Segmented } from '../components/ui'
import { useAuth } from '../contexts/AuthContext'
import { detailMessage } from '../lib/errors'
import { ROLE_LABEL } from '../lib/format'
import { OrgChart } from './TeamWorkPage'
import type { TeamMember, TeamWorkMember } from '../types'

// What an employee sees on the Team tab: who is on the team and who reports to whom. No one's tasks, no emails.
export default function TeamDirectory() {
  const { userProfile } = useAuth()
  const [people, setPeople] = useState<TeamMember[] | null>(null)
  const [error, setError] = useState('')
  const [view, setViewState] = useState<'list' | 'hierarchy'>(() => (localStorage.getItem('meetingos_team_view') === 'hierarchy' ? 'hierarchy' : 'list'))
  const setView = (v: 'list' | 'hierarchy') => { setViewState(v); localStorage.setItem('meetingos_team_view', v) }

  useEffect(() => {
    getCompanyDirectory().then(res => setPeople(res.data)).catch(err => setError(detailMessage(err, 'Could not load your team.')))
  }, [])

  const nameOf = (uid?: string | null) => people?.find(p => p.uid === uid)?.name
  const asWork: TeamWorkMember[] = (people ?? []).map(p => ({ uid: p.uid, name: p.name, role: p.role, job_title: p.jobTitle, department: p.department, manager_id: p.managerId, tasks: [] }))

  return (
    <div>
      <SectionHeader title="Team" subtitle="Who is on your team, what they do and who they report to." />
      {error && <ErrorBanner message={error} onRetry={() => { setError(''); setPeople(null); getCompanyDirectory().then(r => setPeople(r.data)).catch(e => setError(detailMessage(e, 'Could not load your team.'))) }} />}
      {people === null ? (error ? null : <Loading label="Loading your team…" />) : people.length === 0 ? (
        <EmptyState icon="group" title="No one on the team yet" />
      ) : (
        <>
          <div className="flex justify-end mb-4">
            <Segmented value={view} onChange={setView} options={[{ value: 'list', label: 'List' }, { value: 'hierarchy', label: 'Hierarchy' }]} />
          </div>
          {view === 'hierarchy' ? <OrgChart members={asWork} showTasks={false} /> : (
            <ul className="bento overflow-hidden">
              {people.map(p => {
                const about = [ROLE_LABEL[p.role], p.jobTitle, p.department, nameOf(p.managerId) ? `Team of ${nameOf(p.managerId)}` : ''].filter(Boolean).join(', ')
                return (
                  <li key={p.uid} className="flex items-center gap-3 px-4 py-3 border-t border-black/8 first:border-t-0">
                    <Avatar name={p.name} size={36} />
                    <div className="min-w-0">
                      <p className="text-label-lg text-ink capitalize">{p.name}{p.uid === userProfile?.uid && <span className="text-ink-3 font-normal normal-case"> (you)</span>}</p>
                      <p className="text-body-sm text-ink-2 truncate">{about}</p>
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </>
      )}
    </div>
  )
}
