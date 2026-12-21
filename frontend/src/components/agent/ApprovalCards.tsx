import { useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { createKnowledge } from '../../api'
import { useToast } from '../../contexts/ToastContext'
import { detailMessage } from '../../lib/errors'
import { confidenceMeta, shortDate } from '../../lib/format'
import { Chip, EvidenceQuote, Icon, ProgressBar } from '../ui'
import type { ActionEdits, ApprovalDecision, KnowledgeKind, ScoredAction, TeamMember, Tone } from '../../types'

interface Choice {
  decision: ApprovalDecision['decision']
  edits?: ActionEdits
  reason?: string
}

const KIND_BADGE = (a: ScoredAction): { label: string; tone: Tone; icon: string } => {
  if (a.item_type === 'decision') return { label: 'Save decision', tone: 'done', icon: 'gavel' }
  if (a.item_type === 'risk') return { label: 'Save risk', tone: 'overdue', icon: 'report' }
  switch (a.kind) {
    case 'update': return { label: 'Update existing task', tone: 'pending', icon: 'edit_note' }
    case 'skip': return { label: 'Skip — duplicate', tone: 'outline', icon: 'content_copy' }
    case 'clarify': return { label: 'Needs clarification', tone: 'escalated', icon: 'help' }
    default: return { label: 'Create task', tone: 'coral', icon: 'add_task' }
  }
}

const DECISION_CHIP: Record<ApprovalDecision['decision'], { label: string; tone: Tone; icon: string }> = {
  approve: { label: 'Approved', tone: 'done', icon: 'check' },
  edit: { label: 'Edited', tone: 'coral', icon: 'edit' },
  reject: { label: 'Rejected', tone: 'overdue', icon: 'block' },
}

// Confidence arrives on the same 0-100 scale as task confidence; tolerate a 0-1 fraction
const percent = (c: number) => Math.round(c <= 1 ? c * 100 : c)

const BREAKDOWN_LABELS: [keyof NonNullable<ScoredAction['confidence_breakdown']>, string][] = [
  ['clarity', 'Clarity'], ['owner', 'Owner'], ['deadline', 'Deadline'], ['evidence', 'Evidence'],
]

function Confidence({ action }: { action: ScoredAction }) {
  if (action.confidence === null || action.confidence === undefined) return null
  const conf = percent(action.confidence)
  const cm = confidenceMeta(conf)
  const text = cm.tone === 'done' ? 'text-done' : cm.tone === 'pending' ? 'text-pending' : 'text-overdue'
  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between mb-1.5">
        <span className="eyebrow text-ink-3">AI confidence</span>
        <span className={`text-label-md ${text}`}>{conf}% · {cm.label}</span>
      </div>
      <ProgressBar value={conf / 100} tone={cm.tone} height={5} />
      {action.confidence_breakdown && (
        <dl className="grid grid-cols-4 gap-2 mt-2">
          {BREAKDOWN_LABELS.map(([key, label]) => (
            <div key={key}>
              <dt className="text-[11px] text-ink-3">{label}</dt>
              <dd className="text-label-md text-ink">{action.confidence_breakdown?.[key]}<span className="text-ink-3">/25</span></dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  )
}

const nameOf = (uid: string, action: ScoredAction, teamMembers: TeamMember[]) =>
  teamMembers.find(m => m.uid === uid)?.name ?? action.owner_candidates?.find(c => c.uid === uid)?.name

// One plain sentence per card: what pressing Approve (and then Submit) actually does, so a risk or a duplicate does not look like a task with missing fields
function outcomeOf(action: ScoredAction, owner: string, deadline: string, choice: Choice | undefined): { text: string; icon: string; tone: 'info' | 'done' | 'overdue' } {
  if (choice?.decision === 'reject') return { text: 'Rejected. Nothing will be saved for this item.', icon: 'block', tone: 'overdue' }
  const who = owner ? `for ${owner}` : 'with no owner yet'
  const when = deadline ? `, due ${deadline}` : ', with no deadline'
  const asTask = choice?.edits?.as_task === true
  let what: string
  if (asTask) what = `creates a task ${who}${when}`
  else if (action.item_type === 'decision') what = 'saves this to the meeting’s decisions (a record, not a task, so it has no owner or deadline)'
  else if (action.item_type === 'risk') what = 'saves this to the meeting’s risks (a record, not a task, so it has no owner or deadline)'
  else if (action.kind === 'skip') what = 'keeps the existing task as it is; nothing new is created'
  else if (action.kind === 'update') what = 'adds this meeting’s note to the existing task; no new task is created'
  else if (action.kind === 'clarify') what = `creates the task anyway ${who}${when} (the agent was unsure, so use Edit to fix it first)`
  else what = `creates a task ${who}${when}`
  const chosen = choice?.decision === 'approve' || choice?.decision === 'edit'
  return chosen
    ? { text: `On submit this ${what}.`, icon: 'check_circle', tone: 'done' }
    : { text: `Approving ${what}.`, icon: 'info', tone: 'info' }
}

function EditForm({ action, edits: saved, teamMembers, onSave, onCancel }: {
  action: ScoredAction
  // What was already changed on this card, so reopening the form does not lose it
  edits: ActionEdits | undefined
  teamMembers: TeamMember[]
  onSave: (choice: Choice) => void
  onCancel: () => void
}) {
  const isTask = action.item_type === 'task' || saved?.as_task === true
  const [title, setTitle] = useState(saved?.title ?? action.title)
  const [description, setDescription] = useState(saved?.description ?? action.description)
  const [owner, setOwner] = useState(saved?.owner_uid ?? action.owner_uid ?? '')
  const [deadline, setDeadline] = useState(saved?.deadline ?? action.deadline ?? '')
  const extraOwners = (action.owner_candidates ?? []).filter(c => c.uid !== action.owner_uid && !teamMembers.some(m => m.uid === c.uid))
  const id = `edit-${action.id}`

  function save() {
    const edits: ActionEdits = {}
    if (title.trim() && title.trim() !== action.title) edits.title = title.trim()
    if (description !== action.description) edits.description = description
    if (isTask && owner && owner !== (action.owner_uid ?? '')) edits.owner_uid = owner
    if (isTask && deadline && deadline !== (action.deadline ?? '')) edits.deadline = deadline
    if (saved?.as_task) edits.as_task = true
    // Nothing changed: it is a plain approval
    onSave(Object.keys(edits).length ? { decision: 'edit', edits } : { decision: 'approve' })
  }

  return (
    <div className="mt-4 rounded-tile bg-surface-container-low p-4 flex flex-col gap-3">
      <p className="eyebrow text-coral-deep">Edit before approving</p>
      <label className="flex flex-col gap-1" htmlFor={`${id}-title`}>
        <span className="eyebrow text-ink-2">Title</span>
        <input id={`${id}-title`} className="field" value={title} onChange={e => setTitle(e.target.value)} />
      </label>
      <label className="flex flex-col gap-1" htmlFor={`${id}-desc`}>
        <span className="eyebrow text-ink-2">Description</span>
        <textarea id={`${id}-desc`} className="field min-h-[72px]" value={description} onChange={e => setDescription(e.target.value)} />
      </label>
      {isTask && (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label className="flex flex-col gap-1" htmlFor={`${id}-owner`}>
            <span className="eyebrow text-ink-2">Owner</span>
            <select id={`${id}-owner`} className="field" value={owner} onChange={e => setOwner(e.target.value)}>
              <option value="">{action.owner_uid ? 'Keep the suggested owner' : 'Choose a person…'}</option>
              {action.owner_uid && !teamMembers.some(m => m.uid === action.owner_uid) && <option value={action.owner_uid}>{action.owner_name || action.owner_uid}</option>}
              {extraOwners.map(c => <option key={c.uid} value={c.uid}>{c.name}{c.job_title ? ` · ${c.job_title}` : ''}</option>)}
              {teamMembers.map(m => <option key={m.uid} value={m.uid}>{m.name}{m.jobTitle ? ` · ${m.jobTitle}` : ''}</option>)}
            </select>
          </label>
          <label className="flex flex-col gap-1" htmlFor={`${id}-deadline`}>
            <span className="eyebrow text-ink-2">Deadline</span>
            <input id={`${id}-deadline`} className="field" type="date" value={deadline} onChange={e => setDeadline(e.target.value)} />
          </label>
        </div>
      )}
      <div className="flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="btn btn-secondary btn-sm">Cancel</button>
        <button type="button" onClick={save} className="btn btn-primary btn-sm"><Icon name="check" size={16} />Save edit</button>
      </div>
    </div>
  )
}

function RejectForm({ action, onConfirm, onCancel }: { action: ScoredAction; onConfirm: (reason: string) => void; onCancel: () => void }) {
  const [reason, setReason] = useState('')
  const id = `reject-${action.id}`
  return (
    <div className="mt-4 rounded-tile bg-surface-container-low p-4 flex flex-col gap-2.5">
      <label className="flex flex-col gap-1" htmlFor={id}>
        <span className="eyebrow text-ink-2">Reason <span className="normal-case tracking-normal font-medium text-ink-3">· optional</span></span>
        <input id={id} autoFocus className="field" value={reason} onChange={e => setReason(e.target.value)} placeholder="e.g. Anika owns this, not Rahul" />
      </label>
      <p className="text-body-sm text-ink-2 flex items-center gap-1.5"><Icon name="school" size={16} className="text-coral" />A reason teaches the agent, so it makes fewer of these mistakes next time.</p>
      <div className="flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="btn btn-secondary btn-sm">Cancel</button>
        <button type="button" onClick={() => onConfirm(reason.trim())} className="btn btn-danger btn-sm"><Icon name="block" size={16} />Reject</button>
      </div>
    </div>
  )
}

function ActionCard({ action, index, choice, teamMembers, onChoose }: {
  action: ScoredAction
  index: number
  choice: Choice | undefined
  teamMembers: TeamMember[]
  onChoose: (choice: Choice | null) => void
}) {
  const [mode, setMode] = useState<'view' | 'edit' | 'reject'>('view')
  const badge = choice?.edits?.as_task ? { label: 'Becomes a task', tone: 'coral' as Tone, icon: 'add_task' } : KIND_BADGE(action)
  const asTask = choice?.edits?.as_task === true
  const isTask = action.item_type === 'task' || asTask
  const decided = choice ? DECISION_CHIP[choice.decision] : null
  const pickedOwner = choice?.edits?.owner_uid
  const owner = (pickedOwner ? nameOf(pickedOwner, action, teamMembers) : '')
    || action.owner_name || (action.owner_uid ? nameOf(action.owner_uid, action, teamMembers) : '') || ''
  const candidates = isTask ? action.owner_candidates ?? [] : []
  const pickedDeadline = choice?.edits?.deadline
  const deadline = pickedDeadline ? shortDate(pickedDeadline) : action.deadline ? shortDate(action.deadline) : action.deadline_text && action.deadline_text !== 'not specified' ? `“${action.deadline_text}”` : ''
  const rejected = choice?.decision === 'reject'
  const headingId = `action-${action.id}-title`
  // Store the card's edits; with nothing left to edit it is a plain approval
  const setEdits = (next: ActionEdits) => {
    const clean = Object.fromEntries(Object.entries(next).filter(([, v]) => v !== undefined && v !== '')) as ActionEdits
    onChoose(Object.keys(clean).length ? { decision: 'edit', edits: clean } : { decision: 'approve' })
  }

  // The card wears its state: a thin ring in the decision's colour, and a one-off ring pulse each time the choice changes
  const stateRing = choice?.decision === 'approve' ? 'ring-1 ring-done/45' : choice?.decision === 'edit' ? 'ring-1 ring-coral/45' : rejected ? 'ring-1 ring-overdue/35' : ''
  const pulseClass = choice?.decision === 'approve' ? 'confirm-done' : choice?.decision === 'edit' ? 'confirm-edit' : 'confirm-reject'
  const pulseKey = choice ? `${choice.decision}:${JSON.stringify(choice.edits ?? {})}` : ''
  return (
    <article aria-labelledby={headingId} className={`bento relative p-6 anim-fade-up transition-[opacity,box-shadow] duration-200 ${rejected ? 'opacity-60' : ''} ${stateRing || (action.needs_review ? 'ring-1 ring-coral/25' : '')}`}>
      {choice && <span key={pulseKey} aria-hidden="true" className={`pointer-events-none absolute inset-0 rounded-[inherit] anim-confirm ${pulseClass}`} />}
      <div className="flex flex-wrap items-center gap-2 mb-1.5">
        <span key={badge.label} className="anim-pop"><Chip tone={badge.tone}><Icon name={badge.icon} size={12} />{badge.label}</Chip></span>
        {decided && <span key={decided.label} className="anim-pop"><Chip tone={decided.tone}><Icon name={decided.icon} size={12} />{decided.label}</Chip></span>}
        {action.needs_review && <Chip tone="coral"><Icon name="flag" size={12} />Needs review</Chip>}
        {!action.grounded && <Chip tone="overdue"><Icon name="format_quote" size={12} />Quote not found in transcript</Chip>}
      </div>
      <h3 id={headingId} className={`text-headline-sm text-ink ${rejected ? 'line-through decoration-ink-3' : ''}`}><span className="text-ink-3 mr-1.5">{index + 1}.</span>{action.title}</h3>
      {action.description && <p className="text-body-md text-ink-2 mt-2">{action.description}</p>}
      {(() => {
        const o = outcomeOf(action, owner, deadline, choice)
        return (
          <p className={`mt-3 text-body-sm flex items-start gap-2 rounded-xl px-3 py-2 ${o.tone === 'done' ? 'bg-done-bg text-done' : o.tone === 'overdue' ? 'bg-overdue-bg text-overdue' : 'bg-surface-container-low text-ink-2'}`}>
            <Icon name={o.icon} size={16} className="shrink-0 mt-px" /><span>{o.text}</span>
          </p>
        )
      })()}

      {(action.kind === 'update' || action.kind === 'skip') && action.existing_task_title && (
        <p className="mt-3 text-body-sm text-ink flex items-start gap-1.5 bg-surface-container-low rounded-xl px-3 py-2">
          <Icon name="link" size={16} className="text-ink-3 shrink-0 mt-px" />
          <span><b className="font-semibold">{action.kind === 'update' ? 'Existing task:' : 'Already tracked as:'}</b> {action.existing_task_title}</span>
        </p>
      )}

      {isTask && (
        <div className="mt-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-[1fr_1fr_1.4fr] gap-4 lg:gap-6 items-start">
          <div className="min-w-0">
            <p className="eyebrow text-ink-3">Owner</p>
            <p key={pickedOwner ?? 'suggested'} className={`text-label-lg truncate ${owner ? 'text-ink' : 'text-ink-3'} ${pickedOwner ? 'anim-flash confirm-edit' : ''}`}>{owner || 'No owner found'}</p>
          </div>
          <div className="min-w-0">
            <p className="eyebrow text-ink-3">Deadline</p>
            <p key={pickedDeadline ?? 'suggested'} className={`text-label-lg truncate ${deadline ? 'text-ink' : 'text-ink-3'} ${pickedDeadline ? 'anim-flash confirm-edit' : ''}`}>{deadline || 'No deadline set'}</p>
          </div>
          <div className="sm:col-span-2 lg:col-span-1"><Confidence action={action} /></div>
        </div>
      )}

      {isTask && action.kind !== 'skip' && action.kind !== 'update' && (!owner || asTask) && (
        <div className={`mt-4 flex flex-wrap items-end gap-3 ${asTask ? 'anim-fade-up' : ''}`}>
          <label className="flex flex-col gap-1 min-w-[12rem]">
            <span className="text-label-md text-ink-2">{owner ? 'Assigned to' : 'Assign to'}</span>
            <select className="field" aria-label={`Assign ${action.title}`} value={pickedOwner ?? ''}
                    onChange={e => setEdits({ ...choice?.edits, owner_uid: e.target.value || undefined })}>
              <option value="">{owner ? 'Keep the suggested owner' : 'Choose a person…'}</option>
              {teamMembers.map(m => <option key={m.uid} value={m.uid}>{m.name}{m.jobTitle ? ` · ${m.jobTitle}` : ''}</option>)}
            </select>
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-label-md text-ink-2">Due date</span>
            <input className="field" type="date" aria-label={`Due date for ${action.title}`} value={pickedDeadline ?? action.deadline ?? ''}
                   onChange={e => setEdits({ ...choice?.edits, deadline: e.target.value || undefined })} />
          </label>
          {(pickedOwner || pickedDeadline) && (
            <p key={`${pickedOwner}:${pickedDeadline}`} className="anim-pop text-label-md text-done flex items-center gap-1.5 pb-2.5" role="status">
              <Icon name="check_circle" size={16} fill />
              {[pickedOwner ? `Assigned to ${owner || 'your pick'}` : '', pickedDeadline ? `due ${shortDate(pickedDeadline)}` : ''].filter(Boolean).join(', ')}
            </p>
          )}
        </div>
      )}

      {candidates.length > 0 && (
        <div role="group" aria-label="Likely owners" className="mt-4 flex flex-wrap items-center gap-2">
          <span className="eyebrow text-ink-3">Who is it?</span>
          {candidates.map(c => (
            <button key={c.uid} type="button" aria-pressed={pickedOwner === c.uid}
                    onClick={() => onChoose({ decision: 'edit', edits: { ...choice?.edits, owner_uid: c.uid } })}
                    className={`btn btn-sm ${pickedOwner === c.uid ? 'btn-dark' : 'btn-outline'}`}>
              {c.name}{c.job_title ? ` · ${c.job_title}` : ''}
            </button>
          ))}
        </div>
      )}

      {action.evidence_quote && (
        <div className="mt-4">
          <EvidenceQuote quote={action.evidence_quote} speaker={action.speaker} tone={action.grounded ? 'coral' : 'overdue'} label={action.grounded ? 'Verbatim evidence' : 'Quote not verified'} />
        </div>
      )}

      {action.reason && (
        <p className="mt-3 text-body-sm text-ink flex gap-2"><Icon name="psychology" size={18} className="text-coral shrink-0 mt-px" /><span><b className="font-semibold">Why:</b> {action.reason}</span></p>
      )}

      {action.knowledge_used.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          <span className="eyebrow text-ink-3 mr-1">Company knowledge used</span>
          {action.knowledge_used.map(k => (
            <span key={k.term} title={`${k.term} → ${k.meaning}`}><Chip tone="info"><Icon name="menu_book" size={12} />{k.term}</Chip></span>
          ))}
        </div>
      )}

      {action.needs_review && action.review_reason && (
        <div className="mt-3 rounded-tile bg-coral-wash px-4 py-3 flex gap-2.5">
          <Icon name="warning" size={18} className="text-coral shrink-0 mt-px" />
          <div>
            <p className="eyebrow text-coral-deep mb-0.5">Flagged by the agent</p>
            <p className="text-body-sm text-ink">{action.review_reason}</p>
          </div>
        </div>
      )}

      {choice?.decision === 'edit' && choice.edits && (
        <p className="mt-3 text-body-sm text-ink-2">Your edits: {Object.entries(choice.edits).map(([k, v]) => `${k.replace('_uid', '').replace('_', ' ')} → ${k === 'owner_uid' ? nameOf(String(v), action, teamMembers) ?? v : v}`).join(' · ')}</p>
      )}
      {choice?.decision === 'reject' && choice.reason && <p className="mt-3 text-body-sm text-ink-2">Reason: {choice.reason}</p>}

      {mode === 'edit' && (
        <EditForm action={action} edits={choice?.edits} teamMembers={teamMembers} onCancel={() => setMode('view')}
                  onSave={c => { onChoose(c); setMode('view') }} />
      )}
      {mode === 'reject' && (
        <RejectForm action={action} onCancel={() => setMode('view')}
                    onConfirm={reason => { onChoose({ decision: 'reject', ...(reason ? { reason } : {}) }); setMode('view') }} />
      )}

      {mode === 'view' && (
        <div className="mt-5 pt-4 border-t border-surface-container flex flex-wrap justify-end gap-2">
          {choice && <button type="button" onClick={() => onChoose(null)} className="btn btn-ghost btn-sm"><Icon name="undo" size={16} />Undo</button>}
          {(action.item_type === 'risk' || action.item_type === 'decision') && (
            <button type="button" aria-pressed={asTask} className="btn btn-outline btn-sm"
                    onClick={() => {
                      setEdits({ ...choice?.edits, as_task: asTask ? undefined : true })
                    }}>
              <Icon name={asTask ? 'undo' : 'add_task'} size={16} />{asTask ? `Keep as ${action.item_type}` : 'Make it a task'}
            </button>
          )}
          <button type="button" aria-pressed={choice?.decision === 'reject'} onClick={() => setMode('reject')} className="btn btn-danger btn-sm">Reject</button>
          <button type="button" aria-pressed={choice?.decision === 'edit'} onClick={() => setMode('edit')} className="btn btn-secondary btn-sm"><Icon name="edit" size={16} />Edit</button>
          <button type="button" aria-pressed={choice?.decision === 'approve'} onClick={() => onChoose(choice?.decision === 'edit' ? choice : { decision: 'approve' })} className="btn btn-primary btn-sm"><Icon name="check" size={16} fill={choice?.decision === 'approve'} />Approve</button>
        </div>
      )}
    </article>
  )
}

// Terms the agent could not find in the company knowledge: add them so the next run understands them
function UnknownTermsBox({ terms }: { terms: string[] }) {
  const { toast } = useToast()
  const [added, setAdded] = useState<string[]>([])
  const remaining = terms.filter(t => !added.includes(t))
  const [open, setOpen] = useState(false)
  const [term, setTerm] = useState(remaining[0] ?? '')
  const [meaning, setMeaning] = useState('')
  const [busy, setBusy] = useState(false)
  if (remaining.length === 0) return null

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!term.trim() || !meaning.trim()) return toast('Add the term and what it means.', 'warning')
    setBusy(true)
    try {
      const clean = term.trim()
      const kind: KnowledgeKind = /^[A-Z0-9]{2,6}$/.test(clean) ? 'acronym' : 'other'
      await createKnowledge({ kind, term: clean, aliases: [], meaning: meaning.trim() })
      toast(`Added “${clean}” to company knowledge.`, 'success')
      const left = remaining.filter(t => t.toLowerCase() !== clean.toLowerCase())
      setAdded(a => [...a, ...remaining.filter(t => t.toLowerCase() === clean.toLowerCase())])
      setMeaning('')
      setTerm(left[0] ?? '')
      if (left.length === 0) setOpen(false)
    } catch (err) {
      toast(detailMessage(err, 'Could not save to company knowledge'), 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="rounded-bento bg-pending-bg/60 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-body-md text-ink flex items-center gap-2"><Icon name="help" className="text-pending" size={20} />
          <span>The agent didn&apos;t recognise: <b className="font-semibold">{remaining.join(', ')}</b></span></p>
        {!open && <button type="button" className="btn btn-secondary btn-sm" onClick={() => { setTerm(remaining[0]); setOpen(true) }}><Icon name="add" size={16} />Add to company knowledge</button>}
      </div>
      {open && (
        <form onSubmit={submit} className="mt-4 grid grid-cols-1 md:grid-cols-[1fr_2fr_auto] gap-3 items-end">
          <label className="flex flex-col gap-1">
            <span className="eyebrow text-ink-2">Term</span>
            <input className="field" value={term} onChange={e => setTerm(e.target.value)} list="unknown-terms" />
            <datalist id="unknown-terms">{remaining.map(t => <option key={t} value={t} />)}</datalist>
          </label>
          <label className="flex flex-col gap-1">
            <span className="eyebrow text-ink-2">Meaning</span>
            <input className="field" value={meaning} onChange={e => setMeaning(e.target.value)} placeholder="e.g. Pricing & Subscriptions Review" />
          </label>
          <div className="flex gap-2">
            <button type="button" className="btn btn-secondary" onClick={() => setOpen(false)}>Cancel</button>
            <button disabled={busy} className="btn btn-primary"><Icon name="save" size={18} />{busy ? 'Saving…' : 'Save'}</button>
          </div>
        </form>
      )}
    </div>
  )
}

export default function ApprovalCards({ actions, teamMembers, unknownTerms = [], onSubmit }: {
  actions: ScoredAction[]
  teamMembers: TeamMember[]
  unknownTerms?: string[]
  // Rejects when the server refuses; the cards stay editable so nothing is lost
  onSubmit: (decisions: ApprovalDecision[]) => Promise<void>
}) {
  const { toast } = useToast()
  const [choices, setChoices] = useState<Record<string, Choice>>({})
  const [confirming, setConfirming] = useState(false)
  const [submitting, setSubmitting] = useState(false)

  const counts = useMemo(() => {
    const c = { approve: 0, edit: 0, reject: 0, undecided: 0 }
    for (const a of actions) { const ch = choices[a.id]; if (ch) c[ch.decision] += 1; else c.undecided += 1 }
    return c
  }, [actions, choices])
  const undecided = actions.filter(a => !choices[a.id])

  useEffect(() => {
    if (!confirming) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setConfirming(false) }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [confirming])

  const choose = (id: string, choice: Choice | null) => setChoices(prev => {
    const next = { ...prev }
    if (choice) next[id] = choice; else delete next[id]
    return next
  })

  function approveRemaining() {
    setChoices(prev => ({ ...Object.fromEntries(actions.map(a => [a.id, { decision: 'approve' as const }])), ...prev }))
  }

  async function send() {
    // Actions without a decision are rejected, spelled out so the payload is explicit
    const decisions: ApprovalDecision[] = actions.map(a => {
      const c = choices[a.id] ?? { decision: 'reject' as const }
      return {
        action_id: a.id, decision: c.decision,
        ...(c.edits ? { edits: c.edits } : {}),
        ...(c.reason ? { reason: c.reason } : {}),
      }
    })
    setSubmitting(true)
    setConfirming(false)
    try {
      await onSubmit(decisions)
    } catch (err) {
      toast(detailMessage(err, 'Could not submit your decisions. Try again.'), 'error')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section aria-label="Actions waiting for your approval" className="flex flex-col gap-4">
      <div>
        <p className="text-headline-sm text-ink">Review the agent&apos;s plan</p>
        <p className="text-body-sm text-ink-2">Nothing is saved until you submit. Approve, edit or reject each action.</p>
      </div>

      <UnknownTermsBox terms={unknownTerms} />

      {actions.length === 0 ? (
        <p className="bento p-6 text-body-md text-ink-2">The agent found nothing to act on. Submit to finish the run.</p>
      ) : (
        actions.map((a, i) => <ActionCard key={a.id} action={a} index={i} choice={choices[a.id]} teamMembers={teamMembers} onChoose={c => choose(a.id, c)} />)
      )}

      <div className="sticky bottom-4 z-30 bento px-5 py-4 flex flex-wrap items-center justify-between gap-3 shadow-float">
        <div>
          <p className="text-label-md text-ink-2" aria-live="polite">
            <b key={`a${counts.approve}`} className="text-done anim-tick">{counts.approve} approve</b> · <b key={`e${counts.edit}`} className="text-ink anim-tick">{counts.edit} edit</b> · <b key={`r${counts.reject}`} className="text-overdue anim-tick">{counts.reject} reject</b> · <b key={`u${counts.undecided}`} className="text-ink-2 anim-tick">{counts.undecided} undecided</b>
          </p>
          <p className="text-[12px] text-ink-3 mt-0.5">Nothing is saved until you press Submit decisions.</p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" className="btn btn-secondary btn-sm" disabled={submitting || counts.undecided === 0} onClick={approveRemaining}>Approve all remaining</button>
          <button type="button" className="btn btn-primary" disabled={submitting} onClick={() => (undecided.length ? setConfirming(true) : void send())}>
            <Icon name={submitting ? 'progress_activity' : 'send'} size={18} className={submitting ? 'anim-spin' : ''} />{submitting ? 'Submitting…' : 'Submit decisions'}
          </button>
        </div>
      </div>

      {confirming && (
        <div className="fixed inset-0 z-60 bg-black/30 flex items-center justify-center p-4" onClick={() => setConfirming(false)}>
          <div role="dialog" aria-modal="true" aria-labelledby="undecided-title" className="bento p-6 w-full max-w-md" onClick={e => e.stopPropagation()}>
            <p id="undecided-title" className="text-headline-sm text-ink">Reject {undecided.length} undecided action{undecided.length === 1 ? '' : 's'}?</p>
            <p className="text-body-sm text-ink-2 mt-1">These have no decision, so they will be rejected:</p>
            <ul className="mt-3 flex flex-col gap-1.5 max-h-60 overflow-y-auto">
              {undecided.map(a => <li key={a.id} className="text-body-sm text-ink flex gap-2"><Icon name="block" size={16} className="text-overdue shrink-0 mt-px" />{a.title}</li>)}
            </ul>
            <div className="flex justify-end gap-2 mt-5">
              <button type="button" autoFocus className="btn btn-secondary" onClick={() => setConfirming(false)}>Go back</button>
              <button type="button" className="btn btn-danger" onClick={() => void send()}>Reject them and submit</button>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}
