import { Chip, Icon } from './ui'
import { NODE_META, NODE_ORDER } from '../lib/agentRun'
import type { NodeKey } from '../lib/agentRun'
import type { MeetingDetailData } from '../types'

// What the audit trail (meetings/{id}/logs) calls each agent step: `NODE_AGENT` in backend/agent/runner.py
const NODE_AUDIT_NAME: Record<NodeKey, string> = {
  guard: 'Input Guard', extract: 'Extraction Agent', planner: 'Planning Agent', score: 'Scoring & Audit',
  approval: 'Human Approval', execute: 'Task Writer', learn: 'Learning Agent', summarize: 'Meeting Summary Specialist',
}

export default function PipelineCard({ meeting }: { meeting: MeetingDetailData }) {
  // A step is lit once it has timing in the run's usage, or an entry in the audit trail
  const timed = meeting.run?.usage?.latency_ms_by_node ?? {}
  const logged = new Set(meeting.logs.map(l => l.agent))
  const isDone = (k: NodeKey) => k in timed || logged.has(NODE_AUDIT_NAME[k])
  const findings = (meeting.audit?.findings || []).filter(f => f.severity !== 'info').length
  const metrics = [
    { label: 'Tasks', value: meeting.tasks.length, sub: `${meeting.tasks.filter(t => t.validated === 'approved').length} approved` },
    { label: 'Decisions', value: meeting.decisions.length, sub: 'with quotes' },
    { label: 'Risks', value: meeting.risks.length, sub: 'raised' },
    { label: 'Audit', value: findings, sub: findings ? 'findings' : 'all clear', tone: findings ? 'text-coral-deep' : 'text-done' },
  ]
  return (
    <div className="bento p-6">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-full bg-coral-wash text-coral flex items-center justify-center"><Icon name="hub" /></div>
          <div>
            <p className="text-headline-sm text-ink">Agent pipeline</p>
            <p className="text-body-sm text-ink-2">A tool-using AI agent planned the actions, then waited for your approval.</p>
          </div>
        </div>
        {meeting.audit && (
          <Chip tone={meeting.audit.passed ? 'done' : 'pending'} dot>{meeting.audit.passed ? 'Audit passed' : 'Audit flagged items'}</Chip>
        )}
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-5">
        {metrics.map(m => (
          <div key={m.label} className="tile px-4 py-3">
            <p className="eyebrow text-ink-3">{m.label}</p>
            <p className={`text-headline-md mt-1 ${m.tone || 'text-ink'}`}>{m.value}</p>
            <p className="text-[12px] text-ink-2">{m.sub}</p>
          </div>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-1.5 mt-4">
        <span className="text-label-md text-ink-2 mr-1">Pipeline:</span>
        {NODE_ORDER.map((k, i) => {
          const done = isDone(k)
          const live = meeting.status === 'processing' || meeting.status === 'executing' || meeting.status === 'awaiting_approval'
          const running = !done && live && (i === 0 || isDone(NODE_ORDER[i - 1]))
          return (
            <span key={k} className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-semibold ${
              done ? 'bg-forest-soft text-forest' : running ? 'bg-coral-soft text-coral-deep' : 'bg-surface-container text-ink-3'}`}>
              {done ? <Icon name="check" size={12} /> : running ? <Icon name="progress_activity" size={12} className="anim-spin" /> : null}
              {i + 1}. {NODE_META[k].label}
            </span>
          )
        })}
      </div>
    </div>
  )
}
