# API contract: agent endpoints

This file describes what the code in `backend/routes/` does today. If a route changes, change this file in the same commit.

Base: FastAPI backend. Auth: Firebase ID token as `Authorization: Bearer <token>`, same as existing routes.
"Full view" means the caller has full view of the meeting (`_get_meeting(..., need_full=True)` in `routes/meetings.py`: owner / team manager / uploader).
One active agent run per meeting; runs are addressed by `meeting_id`.

## Meeting doc: new and changed fields

- `status`: `processing` (agent running) | `awaiting_approval` | `executing` | `completed` | `failed` | `cancelled`
- `run`:
  ```
  { thread_id, run_number, status, started_at, finished_at, error: {message, code, retryable} | null,
    usage: { llm_calls, input_tokens, output_tokens, tool_calls, latency_ms_by_node: {node: ms} },
    injection_warnings: [str], unknown_terms: [str] }
  ```
- `plan`: `{ actions: [ScoredAction] }`, written when the run reaches approval.
- Existing fields keep being written so the current UI works: `mom`, `decisions`, `risks`, `audit`, `validation_summary`, `flagged_count`, and `logs` (each node also writes a log line).

### ScoredAction
```
{ id: "a0", kind: "create"|"update"|"skip"|"clarify", item_index: int, item_type: "task"|"decision"|"risk",
  title, description, owner_uid: str|null, owner_name: str|null, deadline: "YYYY-MM-DD"|null, deadline_text,
  owner_candidates: [{uid, name, job_title}],
  task_id: str|null, existing_task_title: str|null, reason, evidence_quote, speaker,
  knowledge_used: [{term, meaning}], confidence: number|null,
  confidence_breakdown: {clarity, owner, deadline, evidence}|null,
  needs_review: bool, review_reason: str, grounded: bool,
  decision: null | "approved" | "rejected" | "edited" }
```
- `kind` applies to tasks.
- An owner is set only when certain: an exact full name, or a first name on its own that one member has. When the name said in the meeting could mean someone else, `owner_uid` is null, `owner_name` is the name as said, `owner_candidates` lists the likely people for the reviewer to pick from, and the action is flagged. `owner_candidates` is `[]` otherwise (and missing on plans saved before it existed).
- Decisions and risks appear as actions with `item_type` decision/risk and `kind` `create`. Approving them saves them to the meeting and to long-term memory.

## Runs (`routes/runs.py`)

| Method & path | Who | Response |
|---|---|---|
| `GET /runs/{meeting_id}` | full view | `{status, run, plan}` |
| `GET /runs/{meeting_id}/stream?after=<seq>` | full view | SSE. Replays persisted events with `seq > after`, then sends live events until `done` / `error` / `awaiting_approval`. |
| `POST /runs/{meeting_id}/cancel` | full view | `{status: "cancelled"}` once the run has stopped |
| `POST /runs/{meeting_id}/approve` | full view | body `ApproveRequest`; resumes the graph; `{status}` |
| `POST /runs/{meeting_id}/retry` | full view | resumes from the last checkpoint (new run only if there is none); `{status}` is the status the meeting now has: `executing` when it resumes after the approval gate, otherwise `processing` |
| `GET /runs/{meeting_id}/trace` | full view | `{spans: [TraceSpan]}`, oldest first, at most 2000 (see below) |
| `GET /runs/quota` | any member | `{runs_today, limit}`. `limit` is the demo limit for visitors in a demo workspace. |

Error cases:
- `409`: `cancel` when the run is not `processing`, `executing` or `awaiting_approval` ("Nothing to stop"), or it ended while stopping, or it was asked to stop but is still winding down after 20 s (`detail`: "The run is still stopping. Check its status in a moment.": the client re-reads the status and listens again if the run is still active); `approve` when the run is not `awaiting_approval`; `retry` when the run is not `failed` or `cancelled`; any of them when a run is already live for the meeting.
- `429`: `retry` in a demo workspace at the daily cap (a retry calls the model again and costs one run unit, refunded if it does not start).
- `503`: the run service is not ready (the app is starting or stopping).
- `403` / `404`: no full view of the meeting / no such meeting.

### TraceSpan
```
{ name, kind: "run"|"node"|"llm"|"tool"|"http", start: ISO string, start_ns: int, duration_ms, status: "ok"|"error",
  attributes: {...}, span_id: str, parent_id: str|null }
```
- `start_ns` is the span's start in nanoseconds since the epoch. The list is ordered by `start`, then `start_ns`, so a parent and child that start in the same microsecond keep their order. Spans saved before `start_ns` existed have none.
- Span names: `agent.run` (kind `run`), `agent.node.<node>`, `gen_ai.chat <model>` (kind `llm`), `agent.tool.<tool>`; anything else is `http`.
- `attributes` keeps only keys starting with `cognition.` or `gen_ai.`, plus `error.type`. The ones the UI reads: `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `cognition.key_index` (which key served the call, by index), `gen_ai.tool.name`, and `error.type` on failed spans (`"quota"`, `"cancelled"`, or the exception class name).
- Spans are saved to `meetings/{id}/spans/{span_id}` by a background writer; a span can be dropped if the queue is full.

`ApproveRequest`:
```
{ decisions: [{ action_id: "a0", decision: "approve"|"reject"|"edit",
                edits?: {title?, description?, owner_uid?, deadline?}, reason?: str }] }
```
Actions missing from `decisions` are rejected.

### SSE events
`event: <type>`, `data: <json>`. Every payload has `{seq: int, type, ts: ISO}` plus:

| type | extra fields |
|---|---|
| `node` | `node`, `status: "started"\|"finished"`, `summary?` |
| `tool_call` | `call_id`, `tool`, `args` |
| `tool_result` | `call_id`, `tool`, `ok: bool`, `summary` (≤300 chars) |
| `token` | `node: "summarize"`, `text` |
| `warning` | `message` |
| `usage` | `usage` (same shape as `run.usage`) |
| `awaiting_approval` | `plan` |
| `done` | `status` |
| `error` | `message`, `code: "quota"\|"llm"\|"tool"\|"internal"\|"cancelled"`, `retryable: bool` |

Events are also saved to `meetings/{id}/events/{seq}`, without `token` events (those are only live).

A transcript over 400,000 characters is cut at that length, and `guard` sends a `warning` whose `message` starts with `Transcript too long:` and says how much was not read. It is not one of `run.injection_warnings`.

## Company knowledge (`routes/knowledge.py`)

Members of a company can read; owners and managers can write.
- `GET /knowledge` → `{items: [KnowledgeItem], truncated?: true}`. `truncated` is present (and `true`) only when the list was cut short: more than 500 entries, or the store had more than 5000 raw records (aliases count). Old clients can ignore it.
- A failed write of the change log (`knowledgeLog`) after the store write went through is logged on the server and does not fail the request.
- `POST /knowledge` with `{kind, term, aliases: [], meaning}` → `KnowledgeItem`
- `PUT /knowledge/{key}` → `KnowledgeItem`
- `DELETE /knowledge/{key}` → `{ok: true}`
- `POST /knowledge/bulk` with `{text}`: one entry per line, `TERM: meaning` or `TERM - meaning` → `{created: n, skipped: [line]}`
- `GET /knowledge/lessons` → `{items: [Lesson]}`
- `DELETE /knowledge/lessons/{key}` → `{ok: true}`

KnowledgeItem: `{key, kind: "acronym"|"project"|"client"|"person_area"|"other", term, aliases, meaning, source: "manual"|"learned", created_at}`
Lesson: `{key, text, kind: "ownership"|"deadline"|"scope"|"other", keywords, source_meeting_id, created_by, created_at}`

## Company documents (`routes/knowledge.py`)

Owners and managers only (`403` for employees). The company always comes from the token.
- `GET /knowledge/documents` → `{items: [Doc]}`, last changed first
- `GET /knowledge/documents/{id}` → `Doc` plus `{text}`
- `POST /knowledge/documents` multipart: a `file` (`.pdf .docx .txt .md`, at most 5 MB), or the form fields `name` and `text` → `Doc`
- `PUT /knowledge/documents/{id}` `{name, text}` → `Doc` (only this document is embedded again)
- `DELETE /knowledge/documents/{id}` → `{ok: true}`

Doc: `{id, name, source: "file"|"text", chars, chunks, status: "ready"|"failed", error: str|null, created_at, updated_at, created_by}`
- Line endings are turned into `\n` before the limit of 200,000 characters is applied.
- `400`: wrong type, too large, too long, no readable text (scanned or password-protected PDFs), a PDF over 300 pages, a Word file that unpacks to more than 8 MB per part or 16 MB in all (or has over 200 parts), a name that is empty or over 200 characters, or the company already keeps its maximum number of documents (`DOCUMENTS_PER_COMPANY`, default 30; `DEMO_DOCUMENTS_PER_COMPANY`, default 5, for a demo workspace). `404`: unknown id.
- `POST` and `PUT` on these paths answer `413` when `Content-Length` is over 6 MB and `411` when it is missing, before the body is read. Adding and editing are limited to 10 per hour per person together (`429`).
- `status: "failed"` with an `error`: the text is saved but not fully searchable. Saving it again (`PUT`) retries. When the embedding quota is used up, its exact words are still found.

The full text is in Firestore `companies/{cid}/documents/{id}`; chunks of about 1,000 characters, overlapping, are in the Store namespace `(company_id, "documents")`. The `guard` step adds the (up to) 4 chunks closest in meaning to the planner's prompt, only those scoring at least 0.6. `lookup_company_knowledge` also returns up to 3 passages per term, matched by exact words and by meaning, as `documents: [{file, text}]` (the key is left out when there are none; `match` is `"document"` when only passages were found). Over MCP, employees get no passages.

## Meetings list and upload (`routes/meetings.py`)

- `POST /meetings/upload-transcript` and the extension upload take an optional `meeting_date` `"YYYY-MM-DD"` (default: now). It becomes the meeting's `date` (midnight UTC), which spoken deadlines are resolved from. `400` when malformed, before the year 2000, or more than 1 day after today (UTC). The meeting also gets `createdAt`, the upload time.
- `GET /meetings/` rows also have `summary` (plain text from the minutes' Executive Summary, at most 300 characters, `""` if none) and `tasks: [{id, title, owner_name: str|null, status, acceptance: str|null, deadline: "YYYY-MM-DD"|null}]`: only tasks the caller may see, without rejected ones. Rows are ordered by meeting day, then upload time.

## Team work (`GET /analytics/team-work`)

Owners get every member of the company, managers their own team (`managerId` is them). → `{members: [{uid, name, role, job_title, department, manager_id, tasks: [{id, title, meeting_id, meeting_title: str|null, deadline: "YYYY-MM-DD"|null, status, progress, acceptance: "pending"|"accepted"|"declined"|null, decline_reason: str|null, overdue: bool}]}]}`. Rejected tasks are left out; `meeting_title` is null when the caller may not see that meeting.

## Finding existing tasks

`search_open_tasks` (the agent and MCP) matches by wording and by meaning. Each open task's embedding is cached in the Store namespace `(company_id, "task_vectors")` and made again only when its title or description changes. When embeddings fail, only the wording match is used. Team, company and role limits apply to both.

## Follow-ups (`routes/followups.py`)

- `POST /followups/run` (owner/manager) → `{run_id, status}`. Starts the follow-up agent for the caller's company.
- `POST /followups/cron` with header `X-Cron-Secret` → runs every company and cleans up old demo sandboxes.
- `GET /followups` → `{runs: [FollowupRun], other_open_runs: [{run_id, status, created_at, started_by}]}`. An owner sees every run of the company; a manager sees only the runs they started. `other_open_runs` lists the open runs (`running` or `awaiting_approval`, not expired) that belong to other people: no drafts, not approvable, shown so a manager knows why a new check is refused.
- `POST /followups/{run_id}/approve` with `{decisions: [{draft_id, decision: "approve"|"reject"|"edit", message?}]}` → `{posted: n}`. Drafts without a decision are rejected.

FollowupRun: `{run_id, status: "running"|"awaiting_approval"|"completed"|"failed", created_at, drafts: [FollowupDraft], posted: int|null, error: str|null, warnings: [str], send_failed: bool}`. A run with `status: "failed"` and `send_failed: true` failed while posting: what was posted stays posted, and approving its drafts again sends the rest.

Error cases:
- `POST /followups/run`: `409` when a check is already open for the company (the message says who started it); `429` for a demo visitor at the daily cap (a check calls the model, so it costs one run unit, refunded if it does not start); `503` when the agent service is not ready.
- `POST /followups/{run_id}/approve`: `409` also when the run is older than 3 days (a `failed` run with `send_failed` expires like an `awaiting_approval` one, and then reports `send_failed: false`) or was saved without its task details ("too old to resend"); `404` unknown run; `403` a manager approving another manager's run; `409` the run is not awaiting approval (or is being approved right now); `400` unknown draft id; `503` posting took too long, check again later; `500` posting failed.
- `POST /followups/cron`: `503` when `FOLLOWUP_CRON_SECRET` is not set, `401` for a wrong secret.

FollowupDraft: `{id, task_id, task_title, assignee_uid, assignee_name, action: "nudge"|"escalate"|"wait", message, reason, days_overdue}`

## Notifications and team analytics (small changes)

- `GET /notifications` items have a `kind`; a meeting that has a plan waiting for approval produces `{kind: "approval", id: "approval:<meeting_id>", severity: "warning", link: "/meeting/<id>"}` for the person who uploaded it and for its team manager if that is a different person (not for every owner), however old the meeting is.
- `GET /analytics/team` → `summary.processing` counts meetings that are `processing`, `executing` or `awaiting_approval`.

## Demo (`routes/demo.py`)

- `POST /demo/session`: any signed-in user with no company (meant for Firebase anonymous users). Creates a sandbox company (`isDemo: true`) with the caller as owner (`role: "pm"`) and seeds it. → `{company_id}`
- `GET /demo/samples` (any member) → `{samples: [{id, title, description, participants: [{name, role}], transcript}]}`

Errors of `POST /demo/session`: `401` the token is not valid, `403` the token is not anonymous, `409` a workspace is already being created for this visitor / the caller already belongs to a company, `429` the daily limit of demo workspaces (`DEMO_SESSIONS_PER_DAY`, default 100) or the per-IP rate limit is reached, `500` the workspace could not be built (nothing is left behind).

### Daily run quota

Every agent run a member starts counts one unit (`runQuota` on the user profile, UTC day). `POST /meetings/upload-transcript` and the extension upload return `429 "Daily agent run limit reached (N/day)."` at the limit (`RUNS_PER_USER_PER_DAY`, default 10; `DEMO_RUNS_PER_DAY`, default 5, for demo visitors). The unit is refunded when the run could not start (`503`). For demo visitors the same cap also covers every other model call: a retry, `POST /meetings/{id}/chat`, `POST /meetings/{id}/regenerate-summary` and `POST /followups/run`. Real users are charged a run unit for uploads only. Meeting chat and regenerate-summary have their own daily cap for real users (`CHAT_PER_USER_PER_DAY`, default 50, `chatQuota` on the user profile), refunded when the model call fails.

## Meeting routes that call the model

- `POST /meetings/upload-transcript` and the extension upload start a run: `429` at the daily cap, `503` when the run service cannot take it (the quota is refunded and the meeting is saved as `failed`, retryable).
- `POST /meetings/{id}/chat` `{message, history?: [{role: "user"|"ai", content}]}` → `{response}`; the model sees the last 6 history turns (each cut to 2000 characters), and nothing is stored. `502` when the model fails. `POST /meetings/{id}/regenerate-summary` → `{status: "regenerating"}`. Both are full-view only and cost a demo visitor one run unit, a real user one unit of the daily chat cap (`429` at either cap).

## Company membership, tasks and export (`routes/companies.py`, `routes/tasks.py`, `routes/analytics.py`)

- Removing a manager also deletes the invites they created.
- Meeting participants typed as a first name plus the initial of the surname ("Priya S.") get access to the meeting when exactly one member fits; task owners are still matched strictly.
- `GET /companies/invite-preview` and `POST /companies/join` answer `400` ("You were removed from this company...") when the caller was removed from that company and the invite is older than the removal. An invite created afterwards works.
- A task without `owner_uid` (made before it existed) counts as someone's only when their name matches and no other company member has that name.
- `PATCH /tasks/{id}/status` with `done` sets `progress` to 100; moving a done task to another status sets a 100 back to 0. `PATCH /tasks/{id}/progress` below 100 on a done task reopens it (`in_progress`, or `pending` at 0).
- `GET /analytics/export`: a text cell starting with `=`, `+`, `-`, `@`, tab or carriage return gets a leading `'`.
- Rate limits are counted per visitor address (the last `X-Forwarded-For` entry); the invite and join limits per signed-in user.

## Team scope of the agent

A meeting that belongs to a manager's team (`teamManagerId`) can only find and update that team's open tasks, plus legacy tasks that have no `teamManagerId`. An owner's meeting covers the whole company. An `update` or `skip` that points outside the scope becomes a `create` with the reason "Referenced task not found" when the plan is scored.
