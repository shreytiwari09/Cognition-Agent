import type { RunEvent, RunInfo, ScoredAction } from '../types'

let n = 0
const at = (s: number) => new Date(Date.UTC(2026, 0, 5, 9, 0, s)).toISOString()

// A short run: guard, extract and a Planner with two tool calls (one failed), then the approval gate
export const CANNED_EVENTS: RunEvent[] = [
  { seq: 1, ts: at(0), type: 'node', node: 'guard', status: 'started' },
  { seq: 2, ts: at(2), type: 'warning', message: 'Line 14 tells the assistant to ignore its instructions.' },
  { seq: 3, ts: at(3), type: 'node', node: 'guard', status: 'finished', summary: 'Transcript is usable.' },
  { seq: 4, ts: at(3), type: 'node', node: 'extract', status: 'started' },
  { seq: 5, ts: at(9), type: 'node', node: 'extract', status: 'finished', summary: 'Found 4 task candidates.' },
  { seq: 6, ts: at(9), type: 'node', node: 'planner', status: 'started' },
  { seq: 7, ts: at(10), type: 'node', node: 'tools', status: 'started' },
  { seq: 8, ts: at(10), type: 'tool_call', call_id: 'c1', tool: 'lookup_company_knowledge', args: { terms: ['BMS', 'PSR'] } },
  { seq: 9, ts: at(11), type: 'tool_result', call_id: 'c1', tool: 'lookup_company_knowledge', ok: true, summary: 'BMS = Billing Management System.' },
  { seq: 10, ts: at(11), type: 'tool_call', call_id: 'c2', tool: 'resolve_deadline', args: { texts: ['by Friday'] } },
  { seq: 11, ts: at(12), type: 'tool_result', call_id: 'c2', tool: 'resolve_deadline', ok: false, summary: 'Timezone missing.' },
  { seq: 12, ts: at(12), type: 'node', node: 'tools', status: 'finished' },
  { seq: 13, ts: at(13), type: 'node', node: 'planner', status: 'finished', summary: 'Matched 3 people.' },
  { seq: 14, ts: at(14), type: 'node', node: 'score', status: 'started' },
]

export const makeAction = (over: Partial<ScoredAction> = {}): ScoredAction => ({
  id: `a${n++}`, kind: 'create', item_index: 0, item_type: 'task', title: 'Ship the pricing page', description: 'Publish it.',
  owner_uid: 'u-anika', owner_name: 'Anika Rao', deadline: '2026-01-09', deadline_text: 'by Friday', task_id: null, existing_task_title: null,
  reason: 'Anika volunteered.', evidence_quote: "I'll have it live by Friday.", speaker: 'Anika Rao', knowledge_used: [],
  confidence: 90, confidence_breakdown: { clarity: 25, owner: 25, deadline: 25, evidence: 15 }, needs_review: false, review_reason: '', grounded: true, decision: null,
  ...over,
})

export const RUN: RunInfo = {
  thread_id: 't1', run_number: 1, status: 'processing', started_at: at(0), finished_at: null,
  error: null, injection_warnings: [], unknown_terms: [],
}
