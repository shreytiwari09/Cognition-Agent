import { AvatarStack, Chip, Icon } from './ui'
import { MEETING_STATUS, duration, meetingWhen } from '../lib/format'
import type { Meeting } from '../types'

const STATUS_ICON: Record<Meeting['status'], string> = { processing: 'sync', awaiting_approval: 'how_to_reg', executing: 'sync', completed: 'task_alt', failed: 'error', cancelled: 'block' }

// One meeting as a row. The parent supplies the bordered list around it.
export default function MeetingCard({ meeting, onOpen }: { meeting: Meeting; onOpen: () => void }) {
  const st = MEETING_STATUS[meeting.status] || { label: meeting.status, tone: 'info' }
  const processing = meeting.status === 'processing' || meeting.status === 'executing'
  const awaiting = meeting.status === 'awaiting_approval'
  const counts = [
    meeting.decision_count ? `${meeting.decision_count} decision${meeting.decision_count === 1 ? '' : 's'}` : '',
    meeting.risk_count ? `${meeting.risk_count} risk${meeting.risk_count === 1 ? '' : 's'}` : '',
  ].filter(Boolean).join(', ')
  const when = [meetingWhen(meeting.date), meeting.duration_minutes ? duration(meeting.duration_minutes, meeting.duration_estimated) : '', meeting.department].filter(Boolean).join(', ')
  return (
    <button onClick={onOpen} className="w-full text-left px-4 py-3 hover:bg-surface-container-low transition-colors group block">
      <div className="grid grid-cols-[2rem_minmax(0,1fr)_auto] md:grid-cols-[2rem_minmax(0,1fr)_7rem_auto] items-center gap-x-4">
        <div className={`w-8 h-8 rounded-lg flex items-center justify-center shrink-0 ${
          processing ? 'bg-coral-wash text-coral' : awaiting ? 'bg-pending-bg text-pending' : meeting.status === 'failed' ? 'bg-overdue-bg text-overdue'
            : meeting.status === 'cancelled' ? 'bg-surface-container text-ink-2' : 'bg-forest-soft text-forest'}`}>
          <Icon name={STATUS_ICON[meeting.status] || 'description'} size={18} className={processing ? 'anim-spin' : ''} />
        </div>
        <div className="min-w-0">
          <p className="text-label-lg text-ink truncate group-hover:text-coral-deep transition-colors">{meeting.title}</p>
          <p className="text-body-sm text-ink-2 truncate">
            {when}{meeting.source === 'extension' ? (when ? ', captured live' : 'Captured live') : ''}
          </p>
        </div>
        <div className="hidden md:block text-right" title={meeting.participant_names?.join(', ')}>
          <p className="text-label-md text-ink">{meeting.task_count} task{meeting.task_count === 1 ? '' : 's'}</p>
          {counts && <p className="text-[12px] text-ink-2 truncate">{counts}</p>}
        </div>
        <div className="flex items-center gap-2 justify-end">
          {meeting.participant_names && meeting.participant_names.length > 0 && (
            <span className="hidden lg:flex"><AvatarStack names={meeting.participant_names} max={3} size={24} /></span>
          )}
          <Chip tone={st.tone} dot pulse={st.pulse}>{meeting.status === 'processing' ? 'Processing pipeline' : st.label}</Chip>
          {(meeting.open_risk_count ?? 0) > 0 && <Chip tone="overdue"><Icon name="report" size={12} />{meeting.open_risk_count} open risk{meeting.open_risk_count === 1 ? '' : 's'}</Chip>}
          <Icon name="chevron_right" size={18} className="text-ink-3 hidden sm:block" />
        </div>
      </div>

      {awaiting && (
        <div className="mt-2 pl-12 flex items-center justify-between gap-4">
          <span className="text-body-sm text-ink-2">The agent has a plan. Review and approve it to create the tasks.</span>
          <span className="text-label-md text-action-ink shrink-0">Review plan</span>
        </div>
      )}
      {meeting.status === 'cancelled' && (
        <p className="mt-2 pl-12 text-body-sm text-ink-2">This run was stopped. Open the meeting to retry it.</p>
      )}
      {processing && (
        <div className="mt-2 pl-12">
          <div className="flex items-center justify-between mb-1.5">
            <span className="text-body-sm text-ink-2">{meeting.status === 'executing' ? 'Applying your approved actions' : 'The AI agent is reading the transcript'}</span>
            <span className="text-[12px] text-ink-2">{meeting.status === 'executing' ? 'almost done' : 'usually 2–3 min'}</span>
          </div>
          <div className="h-1 rounded-full bg-subtle overflow-hidden"><div className="h-full w-2/5 rounded-full bg-coral anim-indeterminate" /></div>
        </div>
      )}
      {!processing && !awaiting && (meeting.highlight || (meeting.flagged_count ?? 0) > 0) && (
        <div className="mt-2 pl-12 flex items-center justify-between gap-4">
          {meeting.highlight
            ? <p className="text-body-sm italic text-ink-2 truncate">“{meeting.highlight.quote}”{meeting.highlight.speaker && <span className="not-italic text-ink-3"> {meeting.highlight.speaker}</span>}</p>
            : <span />}
          {(meeting.flagged_count ?? 0) > 0
            ? <Chip tone="pending" className="shrink-0"><Icon name="flag" size={12} />{meeting.flagged_count} to review</Chip>
            : meeting.status === 'completed' && <Chip tone="done" className="shrink-0"><Icon name="verified" size={12} />Reviewed</Chip>}
        </div>
      )}
    </button>
  )
}
