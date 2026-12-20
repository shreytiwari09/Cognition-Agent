// Pure state for an agent run: folds the SSE event stream into what the timeline shows.
// Kept free of React so it can be unit-tested with a canned event list.
import type { RunError, RunEvent, RunInfo, RunStatus, RunUsage, ScoredAction, Tone } from '../types'

// The graph's nodes in pipeline order. `tools` is not a row of its own: its tool calls are listed under Planner.
export const NODE_ORDER = ['guard', 'extract', 'planner', 'score', 'approval', 'execute', 'learn', 'summarize'] as const
export type NodeKey = (typeof NODE_ORDER)[number]

export const NODE_META: Record<NodeKey, { label: string; icon: string; hint: string }> = {
  guard:     { label: 'Safety check',   icon: 'shield',          hint: 'Checking the transcript for tampering' },
  extract:   { label: 'Extract',        icon: 'content_cut',     hint: 'Finding commitments, decisions and risks' },
  planner: { label: 'Planner',      icon: 'merge',           hint: 'Matching people, terms and existing tasks' },
  score:     { label: 'Score',          icon: 'speed',           hint: 'Rating confidence for every action' },
  approval:  { label: 'Your approval',  icon: 'how_to_reg',      hint: 'Waiting for a person to review the plan' },
  execute:   { label: 'Apply actions',  icon: 'task_alt',        hint: 'Saving what you approved' },
  learn:     { label: 'Learn',          icon: 'school',          hint: 'Remembering your corrections' },
  summarize: { label: 'Write minutes',  icon: 'description',     hint: 'Writing the Minutes of Meeting' },
}

export type NodeStatus = 'pending' | 'running' | 'done' | 'error'

export interface NodeState {
  status: NodeStatus
  summary?: string
  startedAt?: number
  durationMs?: number
}

export interface ToolCallView {
  callId: string
  tool: string
  args: Record<string, unknown>
  // running until its result arrives
  status: 'running' | 'ok' | 'error'
  summary?: string
}

export interface RunView {
  // Persisted events in arrival order, deduplicated by seq. Token events are not kept (see `minutes`).
  events: RunEvent[]
  // Highest seq of a non-token event: where a reconnect resumes
  lastSeq: number
  nodes: Record<NodeKey, NodeState>
  tools: ToolCallView[]
  minutes: string
  // Warnings that arrived while the guard node was running: the prompt-injection checks
  injectionWarnings: string[]
  // Every other warning (ungrounded quotes, partial plans, ignored edits, learn/summarize failures ...)
  warnings: string[]
  // The `tools` node is running (its start/finish events bracket each round of tool calls)
  toolsRunning: boolean
  usage: RunUsage | null
  plan: ScoredAction[] | null
  error: RunError | null
  // Timestamp of the first event, used when the run record has no started_at
  firstTs?: string
}

const pendingNodes = (): Record<NodeKey, NodeState> =>
  Object.fromEntries(NODE_ORDER.map(k => [k, { status: 'pending' as const }])) as Record<NodeKey, NodeState>

export const initialRunView = (): RunView => ({
  events: [], lastSeq: 0, nodes: pendingNodes(), tools: [], minutes: '', injectionWarnings: [], warnings: [], toolsRunning: false, usage: null, plan: null, error: null,
})

// `tools` events belong to the Planner row
function nodeKey(node: string): NodeKey | null {
  if (node === 'tools') return 'planner'
  return (NODE_ORDER as readonly string[]).includes(node) ? (node as NodeKey) : null
}

const time = (ts: string) => {
  const t = Date.parse(ts)
  return Number.isNaN(t) ? undefined : t
}

export type RunViewAction =
  | { type: 'event'; event: RunEvent }
  | { type: 'reset' }
  // The user stopped the run: nothing is running any more, even before the stream's own error event arrives
  | { type: 'cancelled' }

// Whatever was running is where the run stopped or failed
function settleRunning(state: RunView): Pick<RunView, 'nodes' | 'toolsRunning'> {
  const nodes = { ...state.nodes }
  for (const k of NODE_ORDER) if (nodes[k].status === 'running') nodes[k] = { ...nodes[k], status: 'error' }
  // Planner reports finished before its tools run, so a failure during tools belongs to it
  if (state.toolsRunning && nodes.planner.status === 'done') nodes.planner = { ...nodes.planner, status: 'error' }
  return { nodes, toolsRunning: false }
}

export function runViewReducer(state: RunView, action: RunViewAction): RunView {
  if (action.type === 'reset') return initialRunView()
  if (action.type === 'cancelled') return { ...state, ...settleRunning(state) }
  const event = action.event

  // Tokens only extend the streamed minutes: they are live-only and carry no resume point
  if (event.type === 'token') return { ...state, minutes: state.minutes + event.text }

  // Duplicate delivery (reconnects replay from `after`)
  if (state.events.some(e => e.seq === event.seq)) return state

  const next: RunView = {
    ...state,
    events: [...state.events, event],
    lastSeq: Math.max(state.lastSeq, event.seq),
    firstTs: state.firstTs ?? event.ts,
  }

  switch (event.type) {
    case 'node': {
      const key = nodeKey(event.node)
      if (!key) return next
      const prev = state.nodes[key]
      const ts = time(event.ts)
      if (event.status === 'started') {
        // A new node starting means the run is moving again, so an earlier error no longer applies
        next.error = null
        // `tools` only marks Planner as started if it was not already; it never restarts a finished Planner
        if (event.node === 'tools') {
          next.toolsRunning = true
          if (prev.status !== 'pending') return next
        }
        // The summarize node restarts its text, e.g. after a retry
        if (key === 'summarize' && prev.status !== 'running') next.minutes = ''
        next.nodes = { ...state.nodes, [key]: { ...prev, status: 'running', startedAt: prev.startedAt ?? ts } }
      } else {
        // `tools` finishing does not finish Planner: Planner's own finish event does
        if (event.node === 'tools') { next.toolsRunning = false; return next }
        const startedAt = prev.startedAt
        const durationMs = startedAt !== undefined && ts !== undefined ? Math.max(0, ts - startedAt) : prev.durationMs
        next.nodes = { ...state.nodes, [key]: { status: 'done', summary: event.summary ?? prev.summary, startedAt, durationMs } }
      }
      return next
    }
    case 'tool_call': {
      next.tools = [...state.tools.filter(t => t.callId !== event.call_id), { callId: event.call_id, tool: event.tool, args: event.args ?? {}, status: 'running' }]
      // A tool call implies Planner is in progress even if the first node event was missed
      if (state.nodes.planner.status === 'pending') next.nodes = { ...state.nodes, planner: { status: 'running', startedAt: time(event.ts) } }
      return next
    }
    case 'tool_result': {
      const existing = state.tools.find(t => t.callId === event.call_id)
      const result = { status: event.ok ? 'ok' as const : 'error' as const, summary: event.summary }
      next.tools = existing
        ? state.tools.map(t => (t.callId === event.call_id ? { ...t, ...result } : t))
        : [...state.tools, { callId: event.call_id, tool: event.tool, args: {}, ...result }]
      return next
    }
    case 'warning': {
      // Only the guard node raises injection warnings; anything later is a plain note from the agent
      const key = state.nodes.guard.status === 'running' ? 'injectionWarnings' : 'warnings'
      if (!state[key].includes(event.message)) next[key] = [...state[key], event.message]
      return next
    }
    case 'usage':
      next.usage = event.usage
      return next
    case 'awaiting_approval':
      next.plan = Array.isArray(event.plan) ? event.plan : event.plan?.actions ?? null
      return next
    case 'error': {
      next.error = { message: event.message, code: event.code, retryable: event.retryable }
      Object.assign(next, settleRunning(state))
      return next
    }
    default:
      return next
  }
}

// Replays a list of events (used by tests and the replay of finished runs)
export function foldEvents(events: RunEvent[]): RunView {
  return events.reduce<RunView>((view, event) => runViewReducer(view, { type: 'event', event }), initialRunView())
}

// What the row of a node shows given the run's overall status: an unfinished approval row is "waiting" for the reviewer
export type DisplayStatus = NodeStatus | 'waiting'
export function displayStatus(key: NodeKey, node: NodeState, runStatus: RunStatus, view?: RunView): DisplayStatus {
  // The backend reports Planner finished before each round of tools: keep it running while a tool is still working
  if (key === 'planner' && node.status === 'done' && isActive(runStatus) && view
      && (view.toolsRunning || view.tools.some(t => t.status === 'running'))) return 'running'
  if (key === 'approval' && runStatus === 'awaiting_approval' && node.status !== 'done') return 'waiting'
  // A stopped run has no node still "running"
  if ((runStatus === 'cancelled' || runStatus === 'failed') && node.status === 'running') return 'error'
  return node.status
}

export const isActive = (status: RunStatus | null | undefined) => status === 'processing' || status === 'executing'

// Header chip of the run panel
export const RUN_STATUS_META: Record<RunStatus, { label: string; tone: Tone; pulse?: boolean }> = {
  processing:        { label: 'Running…',                 tone: 'coral', pulse: true },
  awaiting_approval: { label: 'Waiting for your approval', tone: 'pending' },
  executing:         { label: 'Applying approved actions', tone: 'coral', pulse: true },
  completed:         { label: 'Completed',                tone: 'done' },
  failed:            { label: 'Failed',                   tone: 'overdue' },
  cancelled:         { label: 'Cancelled',                tone: 'outline' },
}

// Plain-words names for the agent's tools (backend/agent/tools.py)
const TOOL_LABELS: Record<string, string> = {
  lookup_company_knowledge: 'Looked up company terms',
  search_past_decisions: 'Searched earlier decisions',
  search_open_tasks: 'Checked open tasks for duplicates',
  search_roster: 'Matched names to the team',
  get_member_workload: 'Checked team workload',
  resolve_deadline: 'Worked out deadlines',
  verify_quote: 'Verified quotes against the transcript',
}

export function toolLabel(tool: string): string {
  if (TOOL_LABELS[tool]) return TOOL_LABELS[tool]
  const words = tool.replace(/[_-]+/g, ' ').trim()
  return words ? `Ran ${words}` : 'Ran a tool'
}

// A short readable form of one tool argument, or null for values that are not worth a chip
export function argChips(args: Record<string, unknown>, max = 4): string[] {
  const chips: string[] = []
  for (const [key, value] of Object.entries(args)) {
    if (value === null || value === undefined || value === '') continue
    const text = Array.isArray(value) ? value.map(String).join(', ') : typeof value === 'object' ? JSON.stringify(value) : String(value)
    const clipped = text.length > 28 ? `${text.slice(0, 27)}…` : text
    chips.push(`${key.replace(/_/g, ' ')}: ${clipped}`)
    if (chips.length >= max) break
  }
  return chips
}

export function formatMs(ms?: number | null): string {
  if (ms === undefined || ms === null || Number.isNaN(ms)) return ''
  if (ms < 1000) return `${Math.round(ms)} ms`
  const s = ms / 1000
  if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)} s`
  return `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`
}

export function runStartedAt(run: RunInfo | null, view: RunView): number | undefined {
  return time(run?.started_at ?? '') ?? time(view.firstTs ?? '')
}
