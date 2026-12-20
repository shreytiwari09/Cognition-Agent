import { useEffect, useRef, useState } from 'react'
import { useAgentRun } from '../../hooks/useAgentRun'
import { useToast } from '../../contexts/ToastContext'
import { detailMessage } from '../../lib/errors'
import { Chip, Icon, Spinner } from '../ui'
import AgentRunPanel from './AgentRunPanel'
import ApprovalCards from './ApprovalCards'
import { RUN_STATUS_META } from '../../lib/agentRun'
import type { MeetingStatus, TeamMember } from '../../types'

// The agent-run part of the Meeting detail page (full-view users only).
// Active runs show the live panel (and the approval cards); a completed run is a collapsed section for later inspection.
export default function AgentRunSection({ meetingId, meetingStatus, teamMembers, onReload }: {
  meetingId: string
  meetingStatus: MeetingStatus
  teamMembers: TeamMember[]
  // Reloads the meeting so tasks, decisions and minutes appear
  onReload: () => void
}) {
  const { toast } = useToast()
  const completed = meetingStatus === 'completed'
  const [open, setOpen] = useState(!completed)
  const agent = useAgentRun(meetingId, { enabled: open, onChange: onReload })

  // The page reloaded the meeting and its status moved on (e.g. after approval): fetch the run again
  const refresh = agent.refresh
  const lastStatus = useRef(meetingStatus)
  useEffect(() => {
    if (lastStatus.current === meetingStatus) return
    lastStatus.current = meetingStatus
    if (open) void refresh()
  }, [meetingStatus, open, refresh])

  const [reloading, setReloading] = useState(false)
  const reload = async () => {
    setReloading(true)
    try { await refresh() } finally { setReloading(false) }
  }

  const guard = (action: () => Promise<void>, fallback: string) => async () => {
    try { await action() } catch (err) { toast(detailMessage(err, fallback), 'error') }
  }

  // A meeting from before the agent has no run record: fall back to the plain status banners
  if (agent.notFound) {
    if (meetingStatus === 'processing') {
      return (
        <div className="rounded-bento bg-coral-wash p-5 flex items-center gap-4">
          <Icon name="progress_activity" className="text-coral anim-spin" size={26} />
          <div>
            <p className="text-label-lg text-ink">The agent is working on this meeting</p>
            <p className="text-body-sm text-ink-2">Tasks, decisions and minutes appear here automatically in a couple of minutes.</p>
          </div>
        </div>
      )
    }
    if (meetingStatus === 'failed') {
      return (
        <div className="rounded-bento bg-overdue-bg p-5 flex items-center gap-4">
          <Icon name="error" className="text-overdue" size={26} />
          <div>
            <p className="text-label-lg text-ink">Processing failed</p>
            <p className="text-body-sm text-ink-2">The Agent logs tab has the reason. Upload the transcript again to retry.</p>
          </div>
        </div>
      )
    }
    return null
  }

  if (completed && !open) {
    return (
      <div className="bento px-5 py-4">
        <button type="button" onClick={() => setOpen(true)} aria-expanded={false} className="w-full flex items-center justify-between gap-3 text-left">
          <span className="flex items-center gap-3">
            <span className="w-9 h-9 rounded-full bg-coral-wash text-coral flex items-center justify-center"><Icon name="smart_toy" size={20} /></span>
            <span>
              <span className="block text-label-lg text-ink">Agent run</span>
              <span className="block text-body-sm text-ink-2">See the steps the agent took, the tools it called and the trace.</span>
            </span>
          </span>
          <span className="flex items-center gap-2"><Chip tone="done" dot>{RUN_STATUS_META.completed.label}</Chip><Icon name="expand_more" size={20} className="text-ink-2" /></span>
        </button>
      </div>
    )
  }

  if (!agent.status && agent.loadError) {
    return (
      <div role="alert" className="rounded-bento bg-overdue-bg p-5 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-4">
          <Icon name="error" className="text-overdue" size={26} />
          <div>
            <p className="text-label-lg text-ink">Could not load the agent run</p>
            <p className="text-body-sm text-ink-2">{agent.loadError}</p>
          </div>
        </div>
        <button type="button" className="btn btn-secondary btn-sm" disabled={reloading} aria-busy={reloading} onClick={() => void reload()}>
          {reloading ? <Spinner size={16} /> : <Icon name="refresh" size={16} />}{reloading ? 'Trying again…' : 'Try again'}
        </button>
      </div>
    )
  }

  if (agent.loading || !agent.status) {
    return <div className="bento p-6 flex items-center gap-3 text-body-md text-ink-2"><Spinner size={20} />Loading the agent run…</div>
  }

  const showApproval = agent.status === 'awaiting_approval' && agent.plan !== null

  return (
    <div className="flex flex-col gap-6">
      {completed && (
        <div className="flex justify-end -mb-3">
          <button type="button" onClick={() => setOpen(false)} aria-expanded className="btn btn-ghost btn-sm"><Icon name="expand_less" size={16} />Hide agent run</button>
        </div>
      )}
      <AgentRunPanel
        meetingId={meetingId} status={agent.status} run={agent.run} view={agent.view} busy={agent.busy} streamError={agent.streamError}
        onStop={guard(agent.stop, 'Could not stop the run')}
        onRetry={guard(agent.retry, 'Could not retry the run')}
        onReconnect={agent.reconnect}
      />
      {showApproval && agent.plan && (
        <ApprovalCards actions={agent.plan} teamMembers={teamMembers} unknownTerms={agent.run?.unknown_terms ?? []} onSubmit={agent.approve} />
      )}
    </div>
  )
}
