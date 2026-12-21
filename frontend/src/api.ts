import axios from 'axios'
import { fetchEventSource } from '@microsoft/fetch-event-source'
import type { AxiosResponse } from 'axios'
import { auth } from './firebase'
import type {
  ChatAnswer, ChatTurn, CompanyInfo, CompanyJoinResult, CreateCompanyInput, ExtensionStatus, ExtensionToken, Invite,
  InvitePreview, JoinCompanyInput, Meeting, MeetingDetailData, NewTaskInput, NotificationsResponse, AgentLog,
  InviteRole, Task, TaskEdits, TaskStatus, TaskValidation, TeamAnalytics, TeamMember, TranscriptUpload,
  ApprovalDecision, RiskUpdate, CompanyDocument, CompanyDocumentDetail, DemoSample, TeamWorkMember, FollowupDecision, FollowupOtherRun, FollowupRun, KnowledgeBulkResult, KnowledgeInput, KnowledgeItem, Lesson, Quota, RunEvent, RunResponse, RunStatus, TraceSpan,
} from './types'

export const API_URL = (import.meta.env.VITE_API_URL || 'https://cognition-meetingos-backend-zha9.onrender.com').replace(/\/$/, '')
const api = axios.create({ baseURL: API_URL })

// Attach Firebase Auth Token to every request to secure endpoints
// Falls back to localStorage cache while Firebase SDK initializes
async function authToken(): Promise<string | null> {
  if (auth.currentUser) return auth.currentUser.getIdToken()
  // Firebase SDK not ready yet — use token cached by AuthContext
  return localStorage.getItem('cognition_ext_token')
}

api.interceptors.request.use(async config => {
  const token = await authToken()
  if (token) config.headers['Authorization'] = `Bearer ${token}`
  return config
})

export default api

type Res<T> = Promise<AxiosResponse<T>>

// Generic acknowledgement for endpoints whose body the UI never reads
type Ack = Record<string, unknown>

export const getMeetings        = (): Res<Meeting[]>            => api.get('/meetings/')
export const getMeeting         = (id: string): Res<MeetingDetailData> => api.get(`/meetings/${id}`)
export const getMeetingLogs     = (id: string): Res<AgentLog[]> => api.get(`/meetings/${id}/logs`)
export const uploadTranscript   = (data: TranscriptUpload): Res<Ack> => api.post('/meetings/upload-transcript', data)
export const getAllTasks         = (): Res<Task[]>               => api.get('/tasks/')
export const getMyTasks         = (): Res<Task[]>               => api.get('/tasks/mine')
export const validateTask       = (id: string, data: { validated: TaskValidation } & TaskEdits): Res<Ack> => api.post(`/tasks/${id}/validate`, data)
export const updateTaskStatus   = (id: string, data: { status: TaskStatus }): Res<Ack> => api.patch(`/tasks/${id}/status`, data)
export const updateTaskProgress = (id: string, data: { progress: number; note: string }): Res<Ack> => api.patch(`/tasks/${id}/progress`, data)
export const reassignTask       = (id: string, assignee: string): Res<Ack> => api.patch(`/tasks/${id}/assign`, { assignee })
export const decideTask         = (id: string, accept: boolean, reason = ''): Res<Ack> => api.patch(`/tasks/${id}/acceptance`, { accept, reason })
export const addMeetingTask     = (meetingId: string, data: NewTaskInput): Res<Ack> => api.post(`/meetings/${meetingId}/tasks`, data)
export const updateRisk         = (meetingId: string, index: number, data: RiskUpdate): Res<Ack> => api.patch(`/meetings/${meetingId}/risks/${index}`, data)
export const getNotifications   = (): Res<NotificationsResponse> => api.get('/notifications')
export const exportAuditLog     = (): Res<Blob>                 => api.get('/analytics/export', { responseType: 'blob' })
export const checkOverdueTasks  = (): Res<Ack>                  => api.post('/tasks/check-overdue')
export const regenerateSummary  = (id: string): Res<Ack>       => api.post(`/meetings/${id}/regenerate-summary`)
export const chatMeeting        = (id: string, data: { message: string; history: ChatTurn[] }): Res<ChatAnswer> => api.post(`/meetings/${id}/chat`, data)

// Organization management
export const getCompanyDirectory = (): Res<TeamMember[]>       => api.get('/companies/directory')
export const getCompanyTeam     = (): Res<TeamMember[]>         => api.get('/companies/team')
export const getCompanyInfo     = (): Res<CompanyInfo>          => api.get('/companies/info')
export const connectExtension   = (): Res<ExtensionToken>       => api.post('/extension/token')
export const getExtensionStatus = (): Res<ExtensionStatus>      => api.get('/extension/status')
export const disconnectExtension = (): Res<Ack>                 => api.delete('/extension/token')
export const getTeamPerformance = (window = 10): Res<TeamAnalytics> => api.get('/analytics/team', { params: { window } })
export const getInvites         = (): Res<Invite[]>             => api.get('/companies/invites')
export const createInvite       = (role: InviteRole, managerId: string | null): Res<Invite> => api.post('/companies/invites', { role, manager_id: managerId })
export const revokeInvite       = (code: string): Res<Ack>      => api.delete(`/companies/invites/${code}`)
export const assignManager      = (uid: string, managerId: string | null): Res<Ack> => api.patch(`/companies/team/${uid}/manager`, { manager_id: managerId })
export const removeTeamMember   = (uid: string): Res<Ack>       => api.delete(`/companies/team/${uid}`)
export const updateMemberRole   = (uid: string, role: InviteRole): Res<Ack> => api.patch(`/companies/team/${uid}/role`, { role })
export const createCompany      = (data: CreateCompanyInput): Res<CompanyJoinResult> => api.post('/companies', data)
export const joinCompany        = (data: JoinCompanyInput): Res<CompanyJoinResult> => api.post('/companies/join', data)
export const previewInvite      = (code: string): Res<InvitePreview> => api.get('/companies/invite-preview', { params: { code } })

// Agent runs (API_CONTRACT.md: routes/runs.py). Runs are addressed by meeting id.
export const getRun             = (meetingId: string): Res<RunResponse> => api.get(`/runs/${meetingId}`)
export const cancelRun          = (meetingId: string): Res<{ status: RunStatus }> => api.post(`/runs/${meetingId}/cancel`)
export const approveRun         = (meetingId: string, decisions: ApprovalDecision[]): Res<{ status: RunStatus }> => api.post(`/runs/${meetingId}/approve`, { decisions })
export const retryRun           = (meetingId: string): Res<{ status: RunStatus }> => api.post(`/runs/${meetingId}/retry`)
export const getRunTrace        = (meetingId: string): Res<{ spans: TraceSpan[] }> => api.get(`/runs/${meetingId}/trace`)
export const getRunQuota        = (): Res<Quota>                => api.get('/runs/quota')

// Company knowledge
export const listKnowledge      = (): Res<{ items: KnowledgeItem[]; truncated?: boolean }> => api.get('/knowledge')
export const createKnowledge    = (data: KnowledgeInput): Res<KnowledgeItem> => api.post('/knowledge', data)
export const updateKnowledge    = (key: string, data: KnowledgeInput): Res<KnowledgeItem> => api.put(`/knowledge/${encodeURIComponent(key)}`, data)
export const deleteKnowledge    = (key: string): Res<{ ok: boolean }> => api.delete(`/knowledge/${encodeURIComponent(key)}`)
export const bulkKnowledge      = (text: string): Res<KnowledgeBulkResult> => api.post('/knowledge/bulk', { text })
export const listLessons        = (): Res<{ items: Lesson[] }> => api.get('/knowledge/lessons')
export const deleteLesson       = (key: string): Res<{ ok: boolean }> => api.delete(`/knowledge/lessons/${encodeURIComponent(key)}`)

// Company documents (owners and managers). A new one is sent as multipart: a file, or a name plus pasted text
const documentForm = (fields: Record<string, string | Blob>) => {
  const form = new FormData()
  for (const [key, value] of Object.entries(fields)) form.append(key, value)
  return form
}
export const listDocuments      = (): Res<{ items: CompanyDocument[] }> => api.get('/knowledge/documents')
export const getDocument        = (id: string): Res<CompanyDocumentDetail> => api.get(`/knowledge/documents/${encodeURIComponent(id)}`)
export const uploadDocument     = (file: File): Res<CompanyDocument> => api.post('/knowledge/documents', documentForm({ file }))
export const createTextDocument = (name: string, text: string): Res<CompanyDocument> => api.post('/knowledge/documents', documentForm({ name, text }))
export const updateDocument     = (id: string, data: { name: string; text: string }): Res<CompanyDocument> => api.put(`/knowledge/documents/${encodeURIComponent(id)}`, data)
export const deleteDocument     = (id: string): Res<{ ok: boolean }> => api.delete(`/knowledge/documents/${encodeURIComponent(id)}`)

export const getTeamWork        = (): Res<{ members: TeamWorkMember[] }> => api.get('/analytics/team-work')

// Follow-ups
export const runFollowups       = (): Res<{ run_id: string; status: string }> => api.post('/followups/run')
export const listFollowups      = (): Res<{ runs: FollowupRun[]; other_open_runs?: FollowupOtherRun[] }> => api.get('/followups')
export const approveFollowups   = (runId: string, decisions: FollowupDecision[]): Res<{ posted: number }> => api.post(`/followups/${encodeURIComponent(runId)}/approve`, { decisions })

// Demo workspace
export const startDemoSession   = (): Res<{ company_id: string }> => api.post('/demo/session')
export const getDemoSamples     = (): Res<{ samples: DemoSample[] }> => api.get('/demo/samples')

export interface StreamRunOptions {
  // Replay events with seq greater than this
  after?: number
  signal?: AbortSignal
  onEvent: (event: RunEvent) => void
  // The connection kept failing: called once, after the retries are used up
  onError?: (error: Error) => void
  // The stream ended normally (a terminal event arrived, or the server closed it)
  onClose?: () => void
}

export type StreamRunFn = (meetingId: string, options: StreamRunOptions) => Promise<void>

// Dev-only: mock mode swaps in a canned stream (see dev/mock.ts)
let mockStream: StreamRunFn | null = null
export function setMockStream(fn: StreamRunFn | null) { mockStream = fn }

const MAX_STREAM_RETRIES = 5
const TERMINAL_EVENTS: ReadonlySet<string> = new Set(['done', 'error', 'awaiting_approval'])

class StreamHttpError extends Error {
  status: number
  constructor(status: number) { super(`Stream request failed (${status})`); this.status = status }
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise(resolve => {
    const t = setTimeout(resolve, ms)
    signal?.addEventListener('abort', () => { clearTimeout(t); resolve() }, { once: true })
  })
}

// Server-sent events with the Firebase token in the Authorization header (EventSource cannot set headers).
// A dropped connection is retried with backoff (1s, 2s, 4s ...) up to 5 times, resuming after the last seq seen;
// the budget refills whenever new events arrive. Afterwards onError is called and the stream stops.
export async function streamRun(meetingId: string, options: StreamRunOptions): Promise<void> {
  if (mockStream) return mockStream(meetingId, options)
  const { signal, onEvent, onError, onClose } = options
  let lastSeq = options.after ?? 0
  let failures = 0
  while (!signal?.aborted) {
    let finished = false
    try {
      const token = await authToken()
      await fetchEventSource(`${API_URL}/runs/${encodeURIComponent(meetingId)}/stream?after=${lastSeq}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        signal,
        // Keep the connection when the tab is hidden: reopening would replay the same events
        openWhenHidden: true,
        async onopen(res) {
          if (!res.ok) throw new StreamHttpError(res.status)
        },
        onmessage(msg) {
          if (!msg.data) return
          let event: RunEvent
          try {
            const data = JSON.parse(msg.data) as { type?: RunEvent['type'] }
            // The `event:` line names the type too; use it if the payload leaves it out
            event = { ...data, type: data.type ?? msg.event } as RunEvent
          } catch {
            return // a malformed frame is skipped, not fatal
          }
          // Tokens are live-only and never replayed, so they must not move the resume point
          if (event.type !== 'token' && typeof event.seq === 'number' && event.seq > lastSeq) { lastSeq = event.seq; failures = 0 }
          if (TERMINAL_EVENTS.has(event.type)) finished = true
          onEvent(event)
        },
        onerror(err) { throw err }, // stop the library's own retrying; the loop below decides
      })
      onClose?.()
      return
    } catch (err) {
      if (signal?.aborted) return
      // The server answered with an error that a retry will not fix
      if (err instanceof StreamHttpError && err.status >= 400 && err.status < 500 && err.status !== 408 && err.status !== 429) {
        onError?.(err)
        return
      }
      if (finished) { onClose?.(); return }
      failures += 1
      if (failures > MAX_STREAM_RETRIES) {
        onError?.(err instanceof Error ? err : new Error('The live connection was lost'))
        return
      }
      await sleep(Math.min(1000 * 2 ** (failures - 1), 15000), signal)
    }
  }
}
