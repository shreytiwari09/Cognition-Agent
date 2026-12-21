# Cognition MeetingOS: reference for designing a new frontend

Purpose of this file: give another AI (or a designer) everything needed to propose a **new frontend** for this project without reading the code. It describes what the product does, who uses it, every screen that exists today, the exact data the backend gives, what a new frontend must keep, and what is free to change.

The backend is finished and **must not change**. Anything a new design needs has to come from the endpoints listed here.

---

## 1. The product in one paragraph

MeetingOS turns meetings into accountable work. A manager gives it a meeting transcript (pasted, or captured from Google Meet by a Chrome extension). An AI agent reads the transcript, checks what the company already knows (company information, past decisions) and what the team is already doing (open tasks), and proposes a plan: for each thing said in the meeting, **create** a task, **update** an existing task, **skip** a duplicate, or **clarify** (ask a human). **Nothing is saved until a manager approves the plan.** After approval, tasks are assigned to people, who accept or decline them, report progress and finish them. A second AI agent finds overdue tasks and drafts reminder messages, which a manager approves before they are posted to team chat.

**Tone of the product:** a focused, trustworthy work tool (closer to Linear or Notion than to a consumer app). The AI must feel **transparent and controllable**: every claim shows the exact words it came from, the steps the agent took are visible, and a human approves before anything changes.

## 2. Users and roles

| Role in the UI | Stored as | Who | What they do |
|---|---|---|---|
| **Owner** | `pm` | Registered the company | Sees everything in the company. Approves plans. Manages managers, invites, company information |
| **Manager** | `manager` | Leads a team | Same as the owner, but only for their own team's meetings, tasks and people |
| **Employee** | `employee` | Member of a manager's team | Sees only their own tasks and meetings they were part of. Accepts or declines tasks, reports progress |

Hierarchy: **Company → Managers → their team members.** People join only with an **invite code**; the code decides their role and team. A removed person cannot rejoin with an older code.

Demo visitors: a "Try the demo" button signs a visitor in anonymously and creates a private sample company (they are its Owner). The UI shows a "Demo workspace" banner. Demo users have a smaller daily run limit.

## 3. The main journey (what a new design must make easy)

```
Manager uploads a transcript (or the extension sends it)
        ▼
Agent runs: ~1 minute. Steps and tool lookups stream live.   [Stop button]
        ▼
Agent proposes a plan → status "Waiting for your approval"
        ▼
Manager reviews each proposed action (quote, owner, deadline, confidence, why),
edits some, approves or rejects, submits
        ▼
Tasks are created or updated, minutes of meeting are written (streamed)
        ▼
Employees accept or decline, update progress, mark done
        ▼
Daily: follow-up agent drafts reminders for late tasks → manager approves → posted to team chat
```

Meeting status values (drive badges and what actions are shown):
`processing` (agent working) · `awaiting_approval` (needs the manager) · `executing` (saving approved actions) · `completed` · `failed` (can Retry) · `cancelled` (can Retry).

Task values: `status`: pending / in_progress / done / overdue / escalated. `validated`: pending / approved / rejected. `acceptance`: pending / accepted / declined (with `declineReason`).

## 4. What the agent does (so the UI can show it)

Steps of one run, in order (the labels the UI uses today are in quotes):

1. **guard** ("Safety check"): trims text, scans for prompt-injection phrases (a warning, not a block), loads relevant company information.
2. **extract** ("Extract"): lists tasks, decisions and risks, each with the exact quote it came from.
3. **planner** ("Planner"): the agent proper. It decides which lookups to make, reads results, and proposes the plan. It can call 7 read-only tools (company knowledge, past decisions, open tasks, team roster, a person's workload, deadline resolution, quote check). Each call and its result is streamed to the UI.
4. **score** ("Score"): plain code re-checks every owner, date, quote and task reference and gives each task a confidence score out of 100.
5. **approval** ("Your approval"): the run pauses. This is where the manager decides.
6. **execute** ("Apply actions"): writes only what was approved.
7. **learn** ("Learn"): turns the manager's corrections into lessons for next time.
8. **summarize** ("Write minutes"): writes the minutes of meeting; text streams in word by word.

**Confidence** is four parts of 25 points each: clarity, owner, deadline, evidence (`confidence_breakdown`). Low confidence or a missing owner sets `needs_review` with a `review_reason`.

## 5. Screens that exist today

Routes (react-router). Sign-in required except `/` and `/login`.

| Route | Who | Purpose | Main content |
|---|---|---|---|
| `/` | public | Landing | What the product does, "Try the demo", sign-in, how to install the Chrome extension |
| `/login` | public | Sign in / Sign up | Email + password, Google, **Forgot password**, email verification notice, "Try the demo". After first sign-in: **onboarding wizard**: create a company (name, industry, size, country, website, your name, job title, phone) or join with an invite code (code preview shows company, role, team) |
| `/pm` | Owner, Manager | **Dashboard** | Overview: counts (meetings, processing, completed, tasks extracted), what needs approval, recent meetings, follow-ups inbox, onboarding checklist, **Upload transcript** form (title, department, participants, transcript, meeting date, team for owners, sample-transcript picker in demo, run quota line) |
| `/meetings` | Owner, Manager | **Meetings** | Table of every meeting: ID, title, date, short summary, status, tasks with assignees, a Transcript button that opens it in place. Search and filters (status, date, person) |
| `/calendar` | Owner, Manager | **Calendar** | Month grid: meetings on the day held, task deadlines in another colour; click opens the meeting |
| `/team` | Owner, Manager | **Team** | Each person with their tasks grouped: waiting to accept, accepted, declined (with reason), done, overdue |
| `/knowledge` | all (write: Owner, Manager) | **Company info** | Tabs: **Documents** (upload PDF/Word/text/Markdown or paste text; list with status; open, edit, delete), **Glossary** (term, kind, aliases, meaning; add, bulk paste, edit, delete), **Learned lessons** (list, delete) |
| `/manager` | Owner, Manager | **Team Performance** | Tabs: *Performance* (completion rate, on-time rate, overdue impact, people at risk, awaiting sign-off, weekly velocity chart, delivered per meeting, due in 7 days, risks raised, per-person cards with alerts and task squares) and *Members & invites* (invite codes, change role, assign manager, remove, CSV export) |
| `/employee` | all | **My Work** | Tabs: all commitments, to accept, pending, overdue, completed. Accept or decline a task (decline needs a reason), update progress with a note, mark done |
| `/meeting/:id` | members of the meeting | **Meeting detail** | See below |
| `/connect-extension` | Owner, Manager | Extension | Connect or disconnect the Chrome extension; shows status |

**Meeting detail** (`/meeting/:id`), the most important screen:
- Header: title, department, date, status, participants, duration.
- **Agent run section** (full view only): the 8 steps with live status, summaries and timings; the tool calls and their results under the Planner step; Stop while running; Retry when failed or cancelled; warnings (prompt-injection, "Transcript too long"); token and call usage; a **Trace** view (every step, model call and tool call with time and tokens).
- **Approval cards** when `awaiting_approval`: one card per proposed action showing kind (create/update/skip/clarify), title, owner (with suggested people when the owner is unclear), deadline, confidence breakdown, the reason, the exact evidence quote and speaker, company terms used; per card: approve / reject / edit (title, description, owner, deadline) with a reason; approve-all; submit.
- Tabs: **Tasks** (filters: all, to review, open, done; each task card: owner, deadline, progress, evidence quote, confidence, approve/reject for reviewers, reassign, updates history; "Add task" for tasks the AI missed), **Summary** (minutes of meeting in five sections, decisions, risks with severity and mitigation, audit findings, copy and regenerate), **Transcript** (speaker-labelled lines), **Agent logs** (audit trail).
- A **chat** about the meeting ("Ask me anything about this meeting"), answered only from the transcript.
- Employees (members) get a limited view: minutes and their own tasks, no transcript, no logs.

**Global elements** (every signed-in page): top bar with logo, navigation (Dashboard, Meetings, Calendar, Team, Company info, Team Performance, My Work, Extension for staff; My Work and Knowledge for employees), notifications bell (items needing attention, each with a link), role badge, avatar and name, sign out; floating **team chat** (company-wide, live); toasts for actions; demo banner when in a demo workspace.

## 6. Backend API (all JSON unless noted)

Base URL from `VITE_API_URL` (local: `http://localhost:8010`). Every request carries `Authorization: Bearer <Firebase ID token>`. The company and role always come from the token, never from the request.

Common status codes: `401` not signed in · `403` not allowed · `404` not found · `409` conflict (for example an action not valid in the current state) · `422` invalid input · `429` daily limit or too many requests · `503` agent service starting.

### Meetings
| Call | Purpose |
|---|---|
| `GET /meetings/` | List the caller's visible meetings (see shape below) |
| `GET /meetings/{id}` | Meeting detail |
| `POST /meetings/upload-transcript` | Body `{title, department, transcript, participants:[{name}], team_manager_id, duration_minutes, meeting_date "YYYY-MM-DD"}`. Starts a run. `429` at the daily cap |
| `POST /meetings/{id}/tasks` | Add a task the AI missed |
| `GET /meetings/{id}/logs` | Audit trail |
| `POST /meetings/{id}/regenerate-summary` | Rewrite minutes |
| `POST /meetings/{id}/chat` | `{message, history:[{role:"user"\|"ai", content}]}` → `{response}` |

### Agent runs
| Call | Purpose |
|---|---|
| `GET /runs/{id}` | `{status, run, plan}` |
| `GET /runs/{id}/stream?after=<seq>` | **Server-sent events** (see below) |
| `POST /runs/{id}/cancel` | Stop the run. `409` if nothing to stop or still stopping |
| `POST /runs/{id}/approve` | Body `{decisions:[{action_id, decision:"approve"\|"reject"\|"edit", edits?:{title,description,owner_uid,deadline}, reason?}]}`. Actions left out count as rejected |
| `POST /runs/{id}/retry` | Continue after a failure or stop |
| `GET /runs/{id}/trace` | `{spans:[TraceSpan]}` |
| `GET /runs/quota` | `{runs_today, limit}` |

### Tasks
`GET /tasks/` · `GET /tasks/mine` · `POST /tasks/{id}/validate` (approve or reject, with optional edits) · `PATCH /tasks/{id}/status` · `PATCH /tasks/{id}/progress` (`{progress, note}`) · `PATCH /tasks/{id}/assign` · `PATCH /tasks/{id}/acceptance` (`{accept, reason}`) · `POST /tasks/check-overdue`

### Company and people
`POST /companies` (create) · `POST /companies/join` · `GET /companies/invite-preview?code=` · `GET /companies/team` · `GET /companies/info` · `POST /companies/invites` · `GET /companies/invites` · `DELETE /companies/invites/{code}` · `PATCH /companies/team/{uid}/role` · `PATCH /companies/team/{uid}/manager` · `DELETE /companies/team/{uid}`

### Company information (Owner and Manager write; members can read the glossary)
- Glossary: `GET /knowledge` · `POST /knowledge` · `PUT /knowledge/{key}` · `DELETE /knowledge/{key}` · `POST /knowledge/bulk {text}` · `GET /knowledge/lessons` · `DELETE /knowledge/lessons/{key}`
- Documents (Owner and Manager only): `GET /knowledge/documents` · `GET /knowledge/documents/{id}` (adds `text`) · `POST /knowledge/documents` (multipart: `file` of .pdf .docx .txt .md up to 5 MB, **or** form fields `name` and `text`) · `PUT /knowledge/documents/{id} {name, text}` · `DELETE /knowledge/documents/{id}`. Limits: 200,000 characters, 30 documents per company, 10 adds or edits per hour.

### Analytics and notifications
`GET /analytics/team?window=10` (performance) · `GET /analytics/team-work` (each member's tasks with acceptance) · `GET /analytics/export` (CSV) · `GET /notifications`

### Follow-ups
`POST /followups/run` · `GET /followups` → `{runs, other_open_runs}` · `POST /followups/{run_id}/approve {decisions:[{draft_id, decision, message?}]}`

### Demo and extension
`POST /demo/session` · `GET /demo/samples` · `POST /extension/token` · `GET /extension/status` · `DELETE /extension/token`

### Live events (`GET /runs/{id}/stream`)
Browsers' `EventSource` cannot send an `Authorization` header, so the app uses `@microsoft/fetch-event-source`. Each event: `event: <type>`, `data: <json>`, every payload has `{seq, type, ts}`.

| type | extra fields |
|---|---|
| `node` | `node`, `status: "started"\|"finished"`, `summary?` |
| `tool_call` | `call_id`, `tool`, `args` |
| `tool_result` | `call_id`, `tool`, `ok`, `summary` (up to 300 characters) |
| `token` | `node: "summarize"`, `text` (minutes streaming; live only, not replayed) |
| `warning` | `message` (a message starting "Transcript too long:" is a length warning, any other during the safety check is a prompt-injection warning) |
| `usage` | `usage` |
| `awaiting_approval` | `plan` |
| `done` | `status` |
| `error` | `message`, `code: "quota"\|"llm"\|"tool"\|"internal"\|"cancelled"`, `retryable` |

Reconnect with `?after=<last seq>` to replay missed events. The stream ends after `done`, `error` or `awaiting_approval`. **Stop** = `POST /runs/{id}/cancel` plus aborting the fetch.

## 7. Key data shapes

```ts
// GET /meetings/ row
Meeting { id, title, department?, date, status, task_count, decision_count, risk_count, flagged_count,
          duration_minutes, source: "upload"|"extension", participant_names[], highlight?{quote,speaker},
          summary: string,                      // plain text, up to 300 chars
          tasks: [{ id, title, owner_name, status, acceptance, deadline }] }

// GET /meetings/{id}
MeetingDetail = Meeting + { view: "full"|"member", participants[{name}], tasks: Task[], decisions[], risks[],
                            mom (markdown, five "## " sections), transcript|null, audit, logs[], run, plan }

Task { id, meeting_id, title, description, assigned_to, owner_uid, deadline, status, validated, acceptance,
       declineReason?, confidence, confidence_breakdown{clarity,owner,deadline,evidence}, needs_review,
       review_reason, evidence_quote, speaker, progress, updates[], source: "ai"|"manual" }

// Plan proposed by the agent (shown for approval)
ScoredAction { id:"a0", kind:"create"|"update"|"skip"|"clarify", item_type:"task"|"decision"|"risk",
               title, description, owner_uid|null, owner_name|null, owner_candidates[{uid,name,job_title}],
               deadline "YYYY-MM-DD"|null, deadline_text, task_id|null, existing_task_title|null,
               reason, evidence_quote, speaker, knowledge_used[{term,meaning}],
               confidence, confidence_breakdown, needs_review, review_reason, grounded, decision }

RunInfo { thread_id, run_number, status, started_at, finished_at, error{message,code,retryable}|null,
          usage{llm_calls,input_tokens,output_tokens,tool_calls,latency_ms_by_node},
          injection_warnings[], unknown_terms[] }

TraceSpan { name, kind:"run"|"node"|"llm"|"tool", start, start_ns, duration_ms, status:"ok"|"error",
            attributes{ "gen_ai.request.model", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
                        "cognition.key_index", "gen_ai.tool.name", "error.type" }, span_id, parent_id }

CompanyDocument { id, name, source:"file"|"text", chars, chunks, status:"ready"|"failed", error|null,
                  created_at, updated_at, created_by }

TeamWorkMember { uid, name, role, job_title, department, manager_id,
                 tasks:[{ id, title, meeting_id, meeting_title, deadline, status, progress,
                          acceptance:"pending"|"accepted"|"declined"|null, decline_reason, overdue }] }

FollowupRun { run_id, status:"running"|"awaiting_approval"|"completed"|"failed", created_at,
              drafts:[{ id, task_id, task_title, assignee_name, action:"nudge"|"escalate"|"wait",
                        message, reason, days_overdue }], posted, error, warnings[], send_failed }
```

The complete, exact contract is in `docs/API_CONTRACT.md`. The TypeScript types are in `frontend/src/types.ts` and the API client in `frontend/src/api.ts`.

Firebase is used **directly from the browser** for three things only: sign-in (email, Google, anonymous), reading the signed-in user's own profile document (`users/{uid}`), and the live team chat (`companies/{companyId}/messages`). Everything else goes through the backend.

## 8. What a new frontend must keep

These come from the assignment this project is built for and from how the backend works:

1. **React with TypeScript.** (Currently React 19, Vite 8, Tailwind CSS 4, react-router 7, axios, Firebase 12. Another UI library is fine if it does not add the need for a new backend.)
2. **Streaming with a Stop control** while the agent runs, and reconnect without losing events.
3. **Agent transparency:** show the steps, the tool calls and their results, the exact evidence quote for every claim, why the agent chose each action, and the confidence breakdown.
4. **Human approval before anything changes:** per-action approve, reject and edit; nothing is saved until submit.
5. **Good loading, empty, error and retry states** on every screen. Quota and "model overloaded" errors have clear messages and a Retry.
6. **Role-based views:** owners and managers see management screens, employees only their own work; an employee's meeting view has no transcript or logs.
7. **Warnings are shown clearly:** prompt-injection warnings, "Transcript too long" and unknown company terms the agent could not resolve.
8. **Works signed out as a demo:** the "Try the demo" flow (anonymous sign-in, then `POST /demo/session`) and the demo banner.
9. **A mock mode** for working without the backend: `localStorage.setItem('meetingos_mock', 'pm')` in dev (other values: `'manager'`, `'employee'`, `'demo'`, `'onboarding'`). New screens should be viewable this way.
10. **Deployable as a static site** (Vercel). Environment variables: `VITE_API_URL` and six `VITE_FIREBASE_*` values.

Free to change: layout, navigation, visual design, component structure, copy, which screens exist and how they are grouped, and how information is prioritised. Not free to change: the endpoints and shapes above.

## 9. Current visual design ("Warm Bento")

Light theme. Soft bento-style cards on a warm off-white canvas, one strong accent colour.

- **Colours:** canvas `#f4f3ee`, surface `#faf9f4`, card white, ink `#18181b` (secondary `#52525b`, muted `#a1a1aa`), **accent coral `#ff5722`** (hover `#f4511e`, deep `#b02f00`, soft `#ffdbd1`, wash `#fff1ec`), dark panel `#18181b` for hero cards.
- **Status colours (keep consistent everywhere):** done/on track green `#15803d` on `#dcfce7`; pending/processing amber `#b45309` on `#fef3c7`; overdue/failed/at risk red `#dc2626` on `#fee2e2`; escalated orange `#c2410c` on `#ffedd5`; info/neutral grey `#52525b` on `#f4f4f5`.
- **Role colours:** Owner coral-deep on `#ffdbd1`; Manager green on `#dcfce7`; Employee blue `#1d4ed8` on `#dbeafe`.
- **Type:** Plus Jakarta Sans for text, JetBrains Mono for code and IDs.
- **Shape:** large radii (bento 28px, card 20px, tile 14px), soft shadows, subtle fade-up on cards, a pulsing dot for "working", spinners for loading.
- **Icons:** Material Symbols names (for example `forum`, `calendar_month`, `group`, `menu_book`, `task_alt`, `extension`).
- **Layout:** desktop-first today. A responsive and mobile-friendly design is welcome; it has not been tested on phones.

## 10. Honest problems with the current UI (what a new design should improve)

1. **The manager has no single obvious home.** The Dashboard, Meetings, Team and Team Performance pages overlap. A manager should land on one place that answers "what needs me now, and what happened in my meetings".
2. **Too many navigation items** for staff (eight), with similar names (Team vs Team Performance, Dashboard vs Meetings, My Work for managers).
3. **The approval step is the heart of the product** but sits inside the long meeting page. It should be unmissable, fast to work through (keyboard, bulk actions) and clear about risk (low confidence, unknown owner, deadline before the meeting).
4. **Agent steps are text-heavy.** A clearer visual of the pipeline, with the tool calls as a readable activity feed, would sell the "real agent" idea in a demo.
5. **Company information** (documents, glossary, lessons) deserves a clearer explanation of what it does: "the agent reads this before every meeting".
6. **Not verified on real devices:** the mobile and tablet layouts, and Safari behaviour of sign-in, have not been checked.
7. The Calendar is basic (month view only).

## 11. Demo data for designing against

`GET /demo/samples` returns three sample meetings. The demo company is "Northwind Robotics (demo)": Rahul Verma (Engineering Manager), Priya Nair (Design Lead), Arjun Mehta, Sara Khan, Leo Fernandes (engineers), Meera Iyer, Dev Patel (design). Example sentence from a meeting: "I can get the BMS webhook retry fix done before the Q3 review." The agent looks up "BMS" and "Q3 review" in company information, finds the open task "Fix BMS webhook retries", and proposes an **update** with the real date instead of creating a duplicate. Mock data for every screen is in `frontend/src/dev/mock.ts`.

## 12. A prompt to give the other AI

> You are designing a new frontend for an existing product described in the attached file `FRONTEND_REFERENCE.md`. The backend cannot change; use only the endpoints and data shapes in it. Keep everything in section 8. Propose: (1) the navigation and information architecture for each of the three roles, with a clear single home screen for managers; (2) the layout of each screen in section 5, with the manager's meeting list, the approval step and the live agent run as the three most carefully designed screens; (3) a visual design system (colours, type, spacing, components, states) that you may base on or replace section 9; (4) mobile behaviour; (5) the loading, empty, error and retry state for every screen. Give wireframes as text or simple diagrams, then a prioritised build order that I can finish in one day.
