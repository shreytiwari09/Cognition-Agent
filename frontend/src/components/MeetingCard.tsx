import { AvatarStack, Chip, Icon } from './ui'
import { MEETING_STATUS, duration, meetingWhen } from '../lib/format'
import type { Meeting } from '../types'

const STATUS_ICON: Record<Meeting['status'], string> = { processing: 'sync', awaiting_approval: 'how_to_reg', executing: 'sync', completed: 'task_alt', failed: 'error', cancelled: 'block' }

export default function MeetingCard({ meeting, onOpen }: { meeting: Meeting; onOpen: () => void }) {
  const st = MEETING_STATUS[meeting.status] || { label: meeting.status, tone: 'info' }
  const processing = meeting.status === 'processing' || meeting.status === 'executing'
  const awaiting = meeting.status === 'awaiting_approval'
  return (
    <button onClick={onOpen} className="bento w-full text-left p-6 hover:shadow-float hover:-translate-y-0.5 transition-all anim-fade-up group">
      <div className="flex items-start gap-4">
        <div className={`w-12 h-12 rounded-2xl flex items-center justify-center shrink-0 ${
          processing ? 'bg-coral-wash text-coral' : awaiting ? 'bg-pending-bg text-pending' : meeting.status === 'failed' ? 'bg-overdue-bg text-overdue'
            : meeting.status === 'cancelled' ? 'bg-surface-container text-ink-2' : 'bg-forest-soft text-forest'}`}>
          <Icon name={STATUS_ICON[meeting.status] || 'description'} className={processing ? 'anim-spin' : ''} />
        </div>
        <div className="flex-1 min-w-0">
          <div className="flex flex-wrap items-center gap-2 mb-1.5">
            {meeting.department && <Chip tone="outline">{meeting.department}</Chip>}
            <Chip tone={st.tone} dot pulse={st.pulse}>{meeting.status === 'processing' ? 'Processing pipeline' : st.label}</Chip>
            {meeting.source === 'extension' && <Chip tone="info"><Icon name="extension" size={12} />Captured live</Chip>}
            <span className="text-body-sm text-ink-2">{meetingWhen(meeting.date)}{meeting.duration_minutes ? ` · ${duration(meeting.duration_minutes, meeting.duration_estimated)}` : ''}</span>
          </div>
          <p className="text-headline-sm text-ink group-hover:text-coral-deep transition-colors">{meeting.title}</p>
        </div>
        {meeting.participant_names && meeting.participant_names.length > 0 && (
          <div className="hidden md:flex items-center gap-2 shrink-0" title={meeting.participant_names.join(', ')}>
            <AvatarStack names={meeting.participant_names} max={4} size={30} />
            <span className="text-[12px] text-ink-2">{meeting.participant_names.length} people</span>
          </div>
        )}
        <div className="hidden sm:flex flex-col items-end gap-1 shrink-0 text-right">
          <p className="text-label-lg text-ink">{meeting.task_count} task{meeting.task_count === 1 ? '' : 's'}</p>
          <p className="text-body-sm text-ink-2">
            {meeting.decision_count ? `${meeting.decision_count} decision${meeting.decision_count === 1 ? '' : 's'}` : ''}
            {meeting.decision_count && meeting.risk_count ? ' · ' : ''}
            {meeting.risk_count ? `${meeting.risk_count} risk${meeting.risk_count === 1 ? '' : 's'}` : ''}
          </p>
        </div>
        <Icon name="chevron_right" className="text-ink-3 self-center hidden sm:block" />
      </div>

      {awaiting && (
        <div className="mt-5 pt-4 border-t border-surface-container flex items-center justify-between gap-4">
          <span className="text-label-md text-ink flex items-center gap-1.5"><Icon name="how_to_reg" size={16} className="text-pending" />The agent has a plan. Review and approve it to create the tasks.</span>
          <span className="text-label-md text-coral shrink-0">Review plan</span>
        </div>
      )}
      {meeting.status === 'cancelled' && (
        <div className="mt-5 pt-4 border-t border-surface-container text-label-md text-ink-2 flex items-center gap-1.5">
          <Icon name="block" size={16} />This run was stopped. Open the meeting to retry it.
        </div>
      )}
      {processing && (
        <div className="mt-5 pt-4 border-t border-surface-container">
          <div className="flex items-center justify-between mb-2">
            <span className="text-label-md text-ink flex items-center gap-1.5"><Icon name="smart_toy" size={16} className="text-coral" />
              {meeting.status === 'executing' ? 'Applying your approved actions' : 'The AI agent is reading the transcript'}</span>
            <span className="text-label-md text-coral">{meeting.status === 'executing' ? 'almost done' : 'usually 2–3 min'}</span>
          </div>
          <div className="h-1.5 rounded-full bg-subtle overflow-hidden"><div className="h-full w-2/5 rounded-full bg-coral anim-indeterminate" /></div>
        </div>
      )}
      {!processing && !awaiting && (meeting.highlight || (meeting.flagged_count ?? 0) > 0) && (
        <div className="mt-5 pt-4 border-t border-surface-container flex items-center justify-between gap-4">
          {meeting.highlight
            ? <p className="text-body-sm italic text-ink-2 truncate"><span className="text-coral font-bold not-italic mr-1.5">“</span>{meeting.highlight.quote}{meeting.highlight.speaker && <span className="not-italic"> — {meeting.highlight.speaker}</span>}</p>
            : <span />}
          {(meeting.flagged_count ?? 0) > 0
            ? <Chip tone="pending" className="shrink-0"><Icon name="flag" size={12} />{meeting.flagged_count} to review</Chip>
            : meeting.status === 'completed' && <Chip tone="done" className="shrink-0"><Icon name="verified" size={12} />Reviewed</Chip>}
        </div>
      )}
    </button>
  )
}
