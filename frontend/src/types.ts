// Domain types shared by the API layer, contexts, components and pages.
// Shapes follow the Firestore data model (PROJECT_CONTEXT.md section 5) and the FastAPI responses.
// Fields the backend may omit (older documents, redacted views) are optional.

export type Role = 'pm' | 'manager' | 'employee'
// Roles an invite code or a role change can grant (the owner role comes from registering a company)
export type InviteRole = Exclude<Role, 'pm'>

// Visual tone of a Chip / status badge (see components/ui.tsx)
export type Tone = 'done' | 'pending' | 'overdue' | 'escalated' | 'info' | 'coral' | 'dark' | 'outline'

export interface UserProfile {
  uid: string
  name: string
  email: string
  role?: Role
  companyId?: string
  managerId?: string | null
  jobTitle?: string
  department?: string
  phone?: string
  createdAt?: string
  // True for the sandbox workspace that "Explore the live demo" creates (written by POST /demo/session)
  isDemo?: boolean
}

// The bare profile of someone who signed up but has not created or joined a company yet
export type PendingProfile = Partial<UserProfile>

// ─── Tasks ───────────────────────────────────────────────────────────────────

export type TaskStatus = 'pending' | 'in_progress' | 'done' | 'overdue' | 'escalated'
export type TaskValidation = 'pending' | 'approved' | 'rejected'
export type TaskAcceptance = 'pending' | 'accepted' | 'declined'

export interface TaskUpdate {
  progress?: number
  note?: string
  by: string
  at?: string
}

export interface ConfidenceBreakdown {
  clarity: number
  owner: number
  deadline: number
  evidence: number
}

export interface Task {
  id: string
  meeting_id: string
  title: string
  description?: string
  assigned_to?: string
  owner_uid?: string
  deadline?: string | null
  deadline_text?: string
  deadline_date?: string | null
  status: TaskStatus
  confidence?: number | null
  validated?: TaskValidation
  needs_review?: boolean
  review_reason?: string
  evidence_quote?: string
  speaker?: string
  confidence_breakdown?: ConfidenceBreakdown
  confidence_note?: string
  confidence_next_step?: string
  source?: 'ai' | 'manual'
  createdBy?: string
  createdAt?: string
  acceptance?: TaskAcceptance
  declineReason?: string
  assignee_title?: string
  progress?: number
  progressNote?: string
  updates?: TaskUpdate[]
  validatedBy?: string
  completedAt?: string
}

// Fields a reviewer can change while approving a task
export interface TaskEdits {
  edited_title?: string
  edited_assigned_to?: string
  edited_deadline?: string
}

// ─── Meetings ────────────────────────────────────────────────────────────────

export type MeetingStatus = 'processing' | 'awaiting_approval' | 'executing' | 'completed' | 'failed' | 'cancelled'

// A row of GET /meetings/
export interface Meeting {
  id: string
  title: string
  department?: string
  date: string
  status: MeetingStatus
  task_count?: number
  decision_count?: number
  risk_count?: number
  open_risk_count?: number   // risks nobody has resolved yet
  flagged_count?: number
  duration_minutes?: number
  duration_estimated?: boolean
  source?: string
  participant_names?: string[]
  highlight?: { quote: string; speaker?: string }
  // Agent run state (see "Agent runs" below). Absent on meetings processed before the agent existed.
  run?: RunInfo
  plan?: { actions: ScoredAction[] }
  // List rows only: a short plain-text summary of the minutes ("" if none) and the tasks the caller may see
  summary?: string
  tasks?: MeetingTaskRef[]
}

export interface MeetingTaskRef {
  id: string
  title: string
  owner_name?: string | null
  status: TaskStatus
  acceptance?: TaskAcceptance | null
  deadline?: string | null
}

export interface Decision {
  title: string
  description?: string
  evidence_quote?: string
  speaker?: string
}

export type RiskSeverity = 'high' | 'medium' | 'low'

export type RiskStatus = 'open' | 'mitigating' | 'resolved'

export interface Risk extends Decision {
  severity?: RiskSeverity
  mitigation?: string
  // What the manager has done about it (absent means open, with no owner)
  status?: RiskStatus
  owner_uid?: string
  owner_name?: string
  resolved_by?: string
}

export interface RiskUpdate { status?: RiskStatus; owner_uid?: string; note?: string }

export type Severity = 'critical' | 'warning' | 'info'

export interface AuditFinding {
  severity: Severity
  category?: string
  task_title?: string
  message: string
  source?: 'agent' | 'automated'
}

export interface Audit {
  passed: boolean
  completed?: boolean
  summary?: string
  findings?: AuditFinding[]
}

export interface AgentLog {
  agent: string
  action: string
  timestamp: string
}

// GET /meetings/{id}. Employees get a redacted copy: no transcript, audit or logs.
export interface MeetingDetailData extends Omit<Meeting, 'tasks'> {
  view?: 'full' | 'member'
  redacted?: boolean
  participants: { name: string }[]
  tasks: Task[]
  decisions: Decision[]
  risks: Risk[]
  mom?: string
  transcript?: string | null
  validation_summary?: string
  audit?: Audit | null
  logs: AgentLog[]
}

export interface NewTaskInput {
  title: string
  description: string
  assignee: string
  deadline: string
  evidence_quote: string
  risk_index?: number   // the risk this task is for: finishing the task resolves it
}

export interface TranscriptUpload {
  title: string
  department: string
  transcript: string
  participants: { name: string }[]
  team_manager_id: string | null
  duration_minutes: number | null
  // YYYY-MM-DD, the day the meeting was held; spoken deadlines are worked out from it
  meeting_date?: string
}

export interface ChatAnswer {
  response: string
}

export interface ChatTurn {
  role: 'user' | 'ai'
  content: string
}

// ─── Organisation ────────────────────────────────────────────────────────────

export interface TeamMember {
  uid: string
  name: string
  email?: string
  role: Role
  jobTitle?: string
  department?: string
  managerId?: string | null
  managerName?: string
  createdAt?: string
}

export interface CompanyInfo {
  companyId?: string
  name: string
  memberCount?: number
}

export interface Invite {
  code: string
  role: InviteRole
  managerId?: string | null
  expiresAt?: string
  uses: number
}

export interface InvitePreview {
  companyName: string
  role: InviteRole
  managerName?: string | null
}

export interface CreateCompanyInput {
  full_name: string
  job_title: string
  phone: string
  name: string
  industry: string
  size: string
  country: string
  website: string
}

export interface JoinCompanyInput {
  full_name: string
  job_title: string
  phone: string
  department: string
  invite_code: string
}

export interface CompanyJoinResult {
  companyId?: string
  companyName: string
  role: Role
}

export interface TeamChatMessage {
  id: string
  text: string
  senderId: string
  senderName: string
  senderRole: Role
  // Firestore Timestamp while synced, absent while the server timestamp is pending
  createdAt?: { toDate?: () => Date } | null
}

// ─── Notifications and extension ─────────────────────────────────────────────

export type NotificationKind = 'accept' | 'overdue' | 'due' | 'declined' | 'review' | 'meeting' | 'failed' | 'approval' | 'escalated' | 'done' | 'risk'

export interface Notification {
  id: string
  kind: NotificationKind
  severity: Severity
  at?: string
  link: string
  title: string
  body: string
}

export interface NotificationsResponse {
  items: Notification[]
  total: number
}

export interface ExtensionStatus {
  connected: boolean
  connectedAt?: string
  lastUsedAt?: string | null
}

export interface ExtensionToken {
  token: string
  name: string
  role: Role
  companyName: string
}

// ─── Team analytics (GET /analytics/team) ────────────────────────────────────

export type PersonStatus = 'at_risk' | 'attention' | 'on_track' | 'no_tasks'
export type AlertKind = 'behind' | 'overdue' | 'declining' | 'stale' | 'overloaded' | 'escalated'
export type TaskDot = 'done' | 'open' | 'overdue'

export interface PerformanceWindow {
  assigned: number
  done: number
  open: number
  overdue: number
  escalated: number
  stale: number
  rate: number | null
  onTimeRate: number | null
}

export interface MemberAlert {
  severity: Severity
  kind: AlertKind
  message: string
}

export interface MemberOpenTask {
  id: string
  title: string
  meetingId: string
  deadline?: string | null
  overdue: boolean
}

export interface MemberPerformance {
  uid: string
  name: string
  role: Role
  managerName?: string
  jobTitle?: string
  status: PersonStatus
  dots: TaskDot[]
  alerts: MemberAlert[]
  trend: number | null
  oldestOverdue: { title: string; daysLate: number; meetingId: string } | null
  window: PerformanceWindow
  allTime: PerformanceWindow
  openTasks: MemberOpenTask[]
}

export interface TeamAlert extends MemberAlert {
  uid: string
  name: string
}

export interface TeamSummary {
  assigned: number
  done: number
  open: number
  overdue: number
  escalated: number
  completionRate: number | null
  onTimeRate: number | null
  members: number
  atRisk: number
  needAttention: number
  pendingApproval: number
  processing: number
  failed: number
}

export interface MeetingDelivery {
  id: string
  title: string
  date: string
  tasks: number
  done: number
  flagged: number
  auditFindings: number
}

export interface WeeklyVelocity {
  week: string
  created: number
  completed: number
}

export interface UpcomingTask {
  id: string
  title: string
  owner: string
  deadline: string
  meetingId: string
}

export interface RaisedRisk {
  meetingId: string
  meetingTitle: string
  title: string
  description?: string
}

export interface PendingApproval {
  id: string
  title: string
  owner: string
  reason?: string
  meetingId: string
  confidence?: number | null
  quote?: string
  deadline?: string | null
}

export interface TeamAnalytics {
  window: number
  meetingsInWindow: number
  summary: TeamSummary
  alerts: TeamAlert[]
  members: MemberPerformance[]
  meetings: MeetingDelivery[]
  weekly: WeeklyVelocity[]
  upcoming: UpcomingTask[]
  risks: RaisedRisk[]
  pendingApproval: PendingApproval[]
}

// ─── Agent runs (API_CONTRACT.md: routes/runs.py) ────────────────────────────

export type RunStatus = 'processing' | 'awaiting_approval' | 'executing' | 'completed' | 'failed' | 'cancelled'

export type RunErrorCode = 'quota' | 'llm' | 'tool' | 'internal' | 'cancelled'

export interface RunError {
  message: string
  code: RunErrorCode
  retryable: boolean
}

export interface RunUsage {
  llm_calls: number
  input_tokens: number
  output_tokens: number
  tool_calls: number
  latency_ms_by_node: Record<string, number>
}

export interface RunInfo {
  thread_id: string
  run_number: number
  status: RunStatus
  started_at?: string
  finished_at?: string | null
  error: RunError | null
  usage?: RunUsage
  injection_warnings: string[]
  unknown_terms: string[]
}

export type ActionKind = 'create' | 'update' | 'skip' | 'clarify'
export type ActionItemType = 'task' | 'decision' | 'risk'

export interface KnowledgeUsed {
  term: string
  meaning: string
}

export interface ScoredAction {
  id: string
  kind: ActionKind
  item_index: number
  item_type: ActionItemType
  title: string
  description: string
  owner_uid: string | null
  owner_name: string | null
  deadline: string | null
  deadline_text: string
  task_id: string | null
  existing_task_title: string | null
  reason: string
  evidence_quote: string
  speaker: string
  knowledge_used: KnowledgeUsed[]
  confidence: number | null
  confidence_breakdown: ConfidenceBreakdown | null
  needs_review: boolean
  review_reason: string
  grounded: boolean
  decision: 'approved' | 'rejected' | 'edited' | null
  // Likely people when the agent was not certain who owns it; empty or absent otherwise
  owner_candidates?: OwnerCandidate[]
}

export interface OwnerCandidate {
  uid: string
  name: string
  job_title?: string | null
}

export interface ActionEdits {
  title?: string
  description?: string
  owner_uid?: string
  deadline?: string
  // Turn a risk or a decision into a task, so it can be given an owner and a deadline
  as_task?: boolean
}

export interface ApprovalDecision {
  action_id: string
  decision: 'approve' | 'reject' | 'edit'
  edits?: ActionEdits
  reason?: string
}

// Response of GET /runs/{meeting_id}
export interface RunResponse {
  status: RunStatus
  run: RunInfo | null
  plan: { actions: ScoredAction[] } | null
}

export interface Quota {
  runs_today: number
  limit: number
}

export interface TraceSpan {
  name: string
  kind: 'run' | 'node' | 'llm' | 'tool' | 'http'
  // An ISO string (the backend's `summarize_span`); epoch seconds / milliseconds are tolerated
  start: string | number
  // Monotonic start in nanoseconds, when the backend sends it
  start_ns?: number
  duration_ms: number
  status: 'ok' | 'error'
  // Real keys: gen_ai.request.model, gen_ai.usage.input_tokens / output_tokens, cognition.key_index,
  // gen_ai.tool.name, cognition.tool.args, error.type ('quota', 'cancelled', or an exception class name)
  attributes: Record<string, unknown>
  span_id?: string
  parent_id?: string | null
}

// Server-sent events of GET /runs/{meeting_id}/stream. Every event carries `seq` and an ISO `ts`.
interface RunEventBase {
  seq: number
  ts: string
}
export interface NodeEvent extends RunEventBase { type: 'node'; node: string; status: 'started' | 'finished'; summary?: string }
export interface ToolCallEvent extends RunEventBase { type: 'tool_call'; call_id: string; tool: string; args: Record<string, unknown> }
export interface ToolResultEvent extends RunEventBase { type: 'tool_result'; call_id: string; tool: string; ok: boolean; summary: string }
export interface TokenEvent extends RunEventBase { type: 'token'; node: string; text: string }
export interface WarningEvent extends RunEventBase { type: 'warning'; message: string }
export interface UsageEvent extends RunEventBase { type: 'usage'; usage: RunUsage }
export interface AwaitingApprovalEvent extends RunEventBase { type: 'awaiting_approval'; plan: { actions: ScoredAction[] } | ScoredAction[] }
export interface DoneEvent extends RunEventBase { type: 'done'; status: RunStatus }
export interface ErrorEvent extends RunEventBase { type: 'error'; message: string; code: RunErrorCode; retryable: boolean }

export type RunEvent =
  | NodeEvent | ToolCallEvent | ToolResultEvent | TokenEvent | WarningEvent
  | UsageEvent | AwaitingApprovalEvent | DoneEvent | ErrorEvent

// ─── Company knowledge (routes/knowledge.py) ─────────────────────────────────

export type KnowledgeKind = 'acronym' | 'project' | 'client' | 'person_area' | 'other'

export interface KnowledgeInput {
  kind: KnowledgeKind
  term: string
  aliases: string[]
  meaning: string
}

export interface KnowledgeItem extends KnowledgeInput {
  key: string
  source: 'manual' | 'learned'
  created_at?: string
}

export interface KnowledgeBulkResult {
  created: number
  skipped: string[]
}

export type LessonKind = 'ownership' | 'deadline' | 'scope' | 'other'

export interface Lesson {
  key: string
  text: string
  kind: LessonKind
  keywords: string[]
  source_meeting_id: string | null
  created_by?: string
  created_at?: string
}

// ─── Company documents (routes/knowledge.py, owners and managers only) ───────

export interface CompanyDocument {
  id: string
  name: string
  source: 'file' | 'text'
  chars: number
  chunks: number
  status: 'ready' | 'failed'
  error: string | null
  created_at?: string
  updated_at?: string
  created_by?: string
}

export interface CompanyDocumentDetail extends CompanyDocument {
  text: string
}

// ─── Team work (GET /analytics/team-work) ────────────────────────────────────

export interface TeamWorkTask {
  id: string
  title: string
  meeting_id?: string | null
  meeting_title?: string | null
  deadline?: string | null
  status: TaskStatus
  progress?: number | null
  acceptance: TaskAcceptance | null
  decline_reason?: string | null
  overdue: boolean
}

export interface TeamWorkMember {
  uid: string
  name: string
  role: Role
  job_title?: string | null
  department?: string | null
  manager_id?: string | null
  tasks: TeamWorkTask[]
}

// ─── Follow-ups (routes/followups.py) ────────────────────────────────────────

export type FollowupAction = 'nudge' | 'escalate' | 'wait'
export type FollowupRunStatus = 'running' | 'awaiting_approval' | 'completed' | 'failed'

export interface FollowupDraft {
  id: string
  task_id: string
  task_title: string
  assignee_uid: string | null
  assignee_name: string | null
  action: FollowupAction
  message: string
  reason: string
  days_overdue: number
}

export interface FollowupRun {
  run_id: string
  status: FollowupRunStatus
  created_at: string
  drafts: FollowupDraft[]
  // Not in the contract; shown when present (e.g. how many follow-ups were posted)
  posted?: number
  error?: string
  // Notes the agent or the sender left (for example a draft that could not be posted)
  warnings?: string[]
  // Failed while posting: what was posted stays posted, and approving the drafts again sends the rest
  send_failed?: boolean
}

// Another person's open check, as a read-only stub (a manager sees these, never their drafts)
export interface FollowupOtherRun {
  run_id: string
  status: FollowupRunStatus
  created_at: string
  started_by: string | null
}

export interface FollowupDecision {
  draft_id: string
  decision: 'approve' | 'reject' | 'edit'
  message?: string
}

// ─── Demo (routes/demo.py) ───────────────────────────────────────────────────

export interface DemoSample {
  id: string
  title: string
  description: string
  participants: { name: string; role?: string }[]
  transcript: string
}
