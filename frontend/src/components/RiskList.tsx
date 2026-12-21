import { useState } from 'react'
import { addMeetingTask, updateRisk } from '../api'
import { useToast } from '../contexts/ToastContext'
import { detailMessage } from '../lib/errors'
import { Chip, EvidenceQuote, Icon, Segmented } from './ui'
import type { Risk, RiskStatus, RiskUpdate, TeamMember, Tone } from '../types'

const SEVERITY: Record<string, { label: string; tone: Tone }> = { high: { label: 'High', tone: 'overdue' }, medium: { label: 'Medium', tone: 'pending' }, low: { label: 'Low', tone: 'info' } }
const STATUS: Record<RiskStatus, { label: string; tone: Tone; icon: string }> = {
  open: { label: 'Open', tone: 'overdue', icon: 'priority_high' },
  mitigating: { label: 'Being handled', tone: 'pending', icon: 'build' },
  resolved: { label: 'Resolved', tone: 'done', icon: 'check_circle' },
}

const STATUS_TOAST: Record<RiskStatus, string> = { open: 'Risk reopened.', mitigating: 'Marked as being handled.', resolved: 'Risk resolved.' }

// A risk is an alert: red until somebody takes it on, amber while it is being handled, quiet once resolved
function RiskCard({ risk, index, meetingId, teamMembers, canAct, onChanged }: {
  risk: Risk; index: number; meetingId: string; teamMembers: TeamMember[]; canAct: boolean; onChanged: () => void
}) {
  const { toast } = useToast()
  const status: RiskStatus = risk.status ?? 'open'
  const st = STATUS[status]
  const sev = risk.severity ? SEVERITY[risk.severity] : null
  const [busy, setBusy] = useState(false)
  const [making, setMaking] = useState(false)
  const [owner, setOwner] = useState(risk.owner_uid ?? '')
  const [due, setDue] = useState('')

  async function change(update: RiskUpdate, done: string) {
    setBusy(true)
    try {
      await updateRisk(meetingId, index, update)
      toast(done, 'success')
      onChanged()
    } catch (err) {
      toast(detailMessage(err, 'Could not update the risk. Try again.'), 'error')
    } finally {
      setBusy(false)
    }
  }

  async function makeTask() {
    if (!owner) return
    setBusy(true)
    try {
      await addMeetingTask(meetingId, {
        title: `Mitigate: ${risk.title}`.slice(0, 160),
        description: [risk.description, risk.mitigation ? `Suggested mitigation: ${risk.mitigation}` : ''].filter(Boolean).join('\n\n'),
        assignee: owner, deadline: due, evidence_quote: risk.evidence_quote ?? '', risk_index: index,
      })
      await updateRisk(meetingId, index, { owner_uid: owner, status: 'mitigating' })
      toast('Task created and the risk is marked as being handled.', 'success')
      setMaking(false)
      onChanged()
    } catch (err) {
      toast(detailMessage(err, 'Could not create the task. Try again.'), 'error')
    } finally {
      setBusy(false)
    }
  }

  // Colour only where something is unresolved: red while open, amber while being handled, quiet once resolved
  const frame = status === 'open' ? 'border-overdue/40 bg-overdue-bg/30' : status === 'mitigating' ? 'border-pending/40 bg-pending-bg/25' : 'border-black/10 opacity-75'
  const needsOwner = status === 'open' && !risk.owner_uid
  return (
    <article aria-label={`Risk: ${risk.title}`} className={`rounded-xl border p-5 transition-colors ${frame}`}>
      <div className="flex flex-wrap items-center gap-2 mb-2">
        <span key={status} className="anim-pop"><Chip tone={st.tone} dot={status !== 'resolved'} pulse={status === 'open'}>{st.label}</Chip></span>
        {sev && <Chip tone={sev.tone}>{sev.label} severity</Chip>}
      </div>
      <h3 className={`text-label-lg text-ink ${status === 'resolved' ? 'line-through decoration-ink-3' : ''}`}>{risk.title}</h3>
      {risk.description && <p className="text-body-sm text-ink-2 mt-1">{risk.description}</p>}
      {risk.mitigation && (
        <p className="text-body-sm text-ink-2 mt-3 flex gap-2"><Icon name="shield" size={16} className="shrink-0 mt-px" /><span><span className="text-ink font-semibold">Suggested mitigation:</span> {risk.mitigation}</span></p>
      )}
      {risk.evidence_quote && <div className="mt-3"><EvidenceQuote compact quote={risk.evidence_quote} speaker={risk.speaker} tone="overdue" /></div>}

      {!canAct && (
        <p className={`text-body-sm mt-3 flex items-center gap-1.5 ${needsOwner ? 'text-overdue font-semibold' : 'text-ink-2'}`}>
          <Icon name={needsOwner ? 'person_alert' : 'person'} size={16} />
          {risk.owner_name ? `Owner: ${risk.owner_name}` : 'No owner yet'}
          {status === 'resolved' && risk.resolved_by ? `, resolved by ${risk.resolved_by}` : ''}
        </p>
      )}

      {canAct && (
        <div className="mt-4 pt-4 border-t border-black/8 flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
            <label className="flex items-center gap-2 text-label-md text-ink-2">
              <span className={needsOwner ? 'text-overdue font-semibold' : ''}>Owner</span>
              <select className="field !min-h-9 !py-1.5 min-w-40" aria-label={`Owner of ${risk.title}`} value={risk.owner_uid ?? ''} disabled={busy}
                      onChange={e => void change({ owner_uid: e.target.value }, e.target.value ? 'Owner assigned.' : 'Owner removed.')}>
                <option value="">Nobody yet</option>
                {teamMembers.map(m => <option key={m.uid} value={m.uid}>{m.name}</option>)}
              </select>
            </label>
            <Segmented<RiskStatus> value={status} onChange={v => { if (v !== status && !busy) void change({ status: v }, STATUS_TOAST[v]) }}
                                   options={[{ value: 'open', label: 'Open' }, { value: 'mitigating', label: 'Handling' }, { value: 'resolved', label: 'Resolved' }]} />
            {status !== 'resolved' && (
              <button type="button" disabled={busy} className="btn btn-secondary btn-sm sm:ml-auto" onClick={() => setMaking(v => !v)} aria-expanded={making}>
                <Icon name="add_task" size={16} />Create task
              </button>
            )}
          </div>
          {making && (
            <div className="flex flex-wrap items-end gap-3 rounded-lg bg-surface-container-low p-3 anim-fade-up">
              <label className="flex flex-col gap-1 min-w-48 flex-1"><span className="text-label-md text-ink-2">Give the task to</span>
                <select className="field" aria-label="Give the task to" value={owner} onChange={e => setOwner(e.target.value)}>
                  <option value="">Choose a person…</option>
                  {teamMembers.map(m => <option key={m.uid} value={m.uid}>{m.name}</option>)}
                </select>
              </label>
              <label className="flex flex-col gap-1"><span className="text-label-md text-ink-2">Due date</span>
                <input className="field" type="date" aria-label="Task due date" value={due} onChange={e => setDue(e.target.value)} />
              </label>
              <button type="button" disabled={!owner || busy} className="btn btn-primary btn-sm mb-1" onClick={() => void makeTask()}><Icon name="add_task" size={16} />Create task</button>
            </div>
          )}
        </div>
      )}
    </article>
  )
}

export default function RiskList({ risks, meetingId, teamMembers, canAct, onChanged }: {
  risks: Risk[]; meetingId: string; teamMembers: TeamMember[]; canAct: boolean; onChanged: () => void
}) {
  const open = risks.filter(r => (r.status ?? 'open') !== 'resolved').length
  return (
    <div className="bento p-6">
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2.5">
          <div className="w-9 h-9 rounded-full flex items-center justify-center bg-overdue-bg text-overdue"><Icon name="report" size={18} /></div>
          <p className="text-headline-sm text-ink">Risks raised</p>
        </div>
        <Chip tone={open ? 'overdue' : 'done'}>{open ? `${open} open` : risks.length ? 'All handled' : '0'}</Chip>
      </div>
      {risks.length === 0 ? <p className="text-body-md text-ink-3">No risks were raised.</p> : (
        <div className="flex flex-col gap-3">
          {risks.map((r, i) => <RiskCard key={i} risk={r} index={i} meetingId={meetingId} teamMembers={teamMembers} canAct={canAct} onChanged={onChanged} />)}
        </div>
      )}
    </div>
  )
}
