# Cognition MeetingOS: Project Context

Current-state notes for future developers and agents. For the pitch, run instructions and the AI-usage story, see `README.md`.
Test counts when last updated: backend 523, frontend 113, extension 25.
Written after the CrewAI-to-LangGraph rebuild (nothing from this rebuild is committed yet; see `docs/MORNING_HANDOFF.md`).

## 1. What this is

An agent that helps managers turn meetings into accountable work. A LangGraph agent reads a transcript, checks company knowledge and open work with read tools, and proposes `create` / `update` / `skip` / `clarify` actions. A person approves them; only then are tasks written. A second agent drafts follow-ups for overdue work, again behind approval. The app (React + TypeScript on FastAPI + Firestore) wraps this with roles, teams, a task workflow, dashboards and a Chrome extension for capture.

The earlier CrewAI pipeline (`backend/crew/`, 7 agents in two crews) was deleted. Its deterministic logic (grounding, deadlines, owner matching, confidence) lives on in `backend/agent/deterministic.py`.

## 2. Architecture

```
Chrome extension / paste / demo sample
        -> FastAPI (Firebase ID token, roles, slowapi)
        -> run service (agent/runner.py): one asyncio task per meeting run, events saved to Firestore, streamed over SSE
        -> LangGraph meeting graph: guard -> extract -> planner <-> tools -> (plan_ready | finalize) -> score
                                    -> approval (interrupt) -> execute -> learn -> summarize
        -> Gemini (key pool, tiers main/cheap), LangGraph checkpointer + Store (in-memory, or Postgres via DATABASE_URL)
        -> Firestore (meetings, tasks, events, spans, users, companies)
React frontend: REST + SSE, Firebase Auth. MCP server at /mcp. OpenTelemetry -> Firestore spans (+ optional OTLP).
```

| Layer | Tech |
|---|---|
| Frontend | React 19, TypeScript (strict), Vite 8, Tailwind 4, react-router 7, axios, `@microsoft/fetch-event-source`, Vitest |
| Backend | Python 3.12, FastAPI, firebase-admin, slowapi, sse-starlette |
| Agent | LangGraph 1.3, langchain-core, langchain-google-genai (Gemini), `mcp` 2.3, OpenTelemetry |
| Data | Firestore (app data), LangGraph Store + checkpointer (agent memory) |
| Auth | Firebase Auth: email, Google, anonymous (demo only) |
| Capture | Chrome extension (Manifest V3), optional Whisper on Groq |

Local ports: backend 8010, frontend 5174. Models default to `gemini-3.6-flash` (main) and `gemini-3.1-flash-lite` (cheap); override with `LLM_MODEL` and `LLM_MODEL_CHEAP`.

## 3. Where things live

```
backend/
  main.py             app, CORS, lifespan (init_memory, runner, sweep stale runs, MCP gateway), routers, telemetry setup
  agent/
    graph.py          meeting graph (all nodes, routing, MAX_ROUNDS 6 / MAX_TOOL_CALLS 15 / RECURSION_LIMIT 40)
    followup_graph.py follow-up graph: gather -> decide <-> tools -> approval -> send (3 rounds / 6 tool calls)
    followup_runner.py follow-up runs stored in companies/{id}/followupRuns, expiry, cron entry
    runner.py         run service: start/resume/retry/cancel, SSE replay, quota, stale-run sweep
    tools.py          the 7 read tools (READ_TOOLS); search_open_tasks matches by wording and meaning
    documents.py      company documents: read PDF/DOCX/TXT/MD with size caps, chunk, embed, exact-word and meaning search, guard preload
    actions.py        write actions: create_task, update_task, knowledge and lesson saves (never LLM-callable)
    deterministic.py  pure rules: quote grounding, deadlines, owner match, confidence rubric, audit checks
    guardrails.py     truncation, injection scan, wrap_untrusted, DATA_RULE
    schemas.py        Pydantic models (ExtractionResult, ActionPlan, Lesson, FollowupPlan, ...)
    prompts.py        all prompt builders
    llm.py            Gemini key pool, cooldowns, scrub_secrets, model tiers
    memory.py         checkpointer + Store selection, namespaces, hashing embedder
    state.py          MeetingState, usage reducer
  routes/             runs, meetings, tasks, companies, knowledge, followups, demo, extension, notifications, analytics
  mcp_server.py       MCP gateway (bearer auth, 6 tools); docs/MCP.md
  telemetry.py        spans, Firestore span writer, OTLP/console export
  demo_data.py        sandbox company, sample transcripts
  access.py           visibility and management rules (pure functions); assignee_matcher matches name-only tasks only when the name is unique
  rate_limit.py       slowapi keys: client_ip (last X-Forwarded-For entry) and user_or_ip
  body_limit.py       refuses oversized POST/PUT on /knowledge/documents before the body is read (411/413)
  evals/              live-model quality harness (never run by pytest); cases/*.json, dry_run.py, scoring.py
  tests/              pytest; shared fixtures (helpers.py), fake Firestore (fake_firestore.py, re-exported from evals/_fake_firestore.py) and scripted model (fakes.py)
frontend/src/
  pages/              LandingPage, Login, PMDashboard (overview), MeetingsPage, CalendarPage, TeamWorkPage, ManagerDashboard (team performance), EmployeeDashboard, MeetingDetail, KnowledgePage (Company info: documents, glossary, lessons), ConnectExtension
  components/agent/   AgentRunPanel, ApprovalCards (owner quick picks), AgentRunSection, FollowupsInbox
  components/         AppShell, DemoButton, DocumentsPanel, MeetingCard, TaskCard, Minutes, ui primitives
  hooks/useAgentRun   run state, SSE, stop/retry/approve; lib/agentRun.ts is the pure reducer
  api.ts, types.ts    API client (incl. streamRun) and shared types
  dev/mock.ts         dev-only preview mode (localStorage meetingos_mock = pm | manager | employee | demo)
extension/            captions.js (pure, node --test), content.js, background.js, bridge.js, popup, offscreen
.github/workflows/followups.yml   daily POST /followups/cron
docker-compose.observability.yml  local Jaeger
```

## 4. How a run works

1. `POST /meetings/upload-transcript` checks the daily run quota, writes the meeting (`status: processing`, `run: {...}`) and calls `runner.start_run`. Meeting statuses: `processing`, `awaiting_approval`, `executing`, `completed`, `failed`, `cancelled`.
2. The graph streams custom events (`node`, `tool_call`, `tool_result`, `token`, `warning`, `usage`, `awaiting_approval`, `done`, `error`). Each gets a `seq`; all but `token` are saved to `meetings/{id}/events/{seq}`. `GET /runs/{id}/stream?after=<seq>` replays then follows live.
3. The `approval` node calls `interrupt({"type": "approval", "plan": ...})`. `POST /runs/{id}/approve` resumes with `Command(resume=decisions, update={approver_uid, approver_name})`. Actions missing from the decisions are rejected.
4. `execute` writes tasks and decisions; `learn` saves lessons; `summarize` streams the minutes.
5. Failures keep the checkpoint. `POST /runs/{id}/retry` continues from it (new run only if there is none). `POST /runs/{id}/cancel` stops the task. A restart marks in-flight runs failed and retryable (`sweep_stale_runs`).
6. The API contract between backend and frontend is in `docs/API_CONTRACT.md`.

## 5. Data model (Firestore)

```
users/{uid}          name, email, role (pm|manager|employee), companyId, managerId, jobTitle, isDemo?, runQuota, chatQuota (chat and regenerate-summary cap)... (role/companyId/managerId written ONLY by the backend)
companies/{id}       name, createdBy, isDemo?, createdAt
  messages/{id}      team chat (client reads/writes), also follow-ups posted by "Cognition Agent"
  documents/{id}     company information: name, source (file|text), full text, chars, chunks, status (ready|failed), error, created_by
  removedMembers/{uid}  when a person was removed; invites created before it are refused
  knowledgeLog/{id}  who changed the knowledge base
  followupRuns/{id}  status, drafts, candidates, posted, error, thread_id
invites/{code}       backend-only
meetings/{id}        title, date (the meeting date, midnight UTC; spoken deadlines resolve from it), createdAt (upload time), transcript, mom, status, run{thread_id, run_number, status, error, usage, ...}, plan{actions},
                     decisions[], risks[], audit, validation_summary, flagged_count, teamManagerId, memberUids[], uploadedBy
  participants/, logs/, events/{seq}, spans/{span_id}
tasks/{id}           title, owner_uid, assigned_to, deadline_date, status, progress, validated (pending|approved|rejected), validatedBy (approver's name),
                     confidence + breakdown, evidence_quote, source (ai|manual|mcp), acceptance, teamManagerId, updates[]
extensionTokens/     hashed per-user token (shared by the extension and MCP)
system/demoDaily_YYYYMMDD   demo sandbox counter
```

Task ids are `sha1(meeting_id:title)[:12]`, so re-running a meeting overwrites instead of duplicating; `execute` renames a second task with the same title (`Title (2)`).

Agent memory (LangGraph Store, per company): `(company_id, "knowledge")`, `(company_id, "lessons")`, `(company_id, "decisions")`, `(company_id, "documents")` (chunks of about 1,000 characters, 150 overlap, each tagged with its file) and `(company_id, "task_vectors")` (cached embeddings of open tasks). Alias records are `{alias_of: key}` in the knowledge namespace; list endpoints must filter them.

## 6. Roles and access

Hierarchy: Owner (`pm`) -> Managers -> their team (employees with `managerId`). Roles come only from invite codes and are written only by the backend; `firestore.rules` blocks clients from writing `role`, `companyId` or `managerId`. `access.py` holds the rules: owners see everything, a manager sees their own team's meetings and tasks, an employee sees their own tasks and the meetings they attended (minutes, decisions, risks; never the transcript, audit or run). Run routes need "full view" of the meeting.

Knowledge routes: any member reads the glossary and lessons; owners and managers write. Company documents (`/knowledge/documents`) are owners and managers only; employees get no document passages from the agent tools or MCP. Limits: 5 MB a file, 200,000 characters, 30 documents a company (5 in a demo workspace), 10 adds or edits an hour per person. Follow-up runs: owners and managers; a manager sees and approves only runs they started; cron runs are company-wide and owner-approved.

## 7. Key invariants

- **Tenant scope comes from auth only.** The company id is never a request or model argument: routes read it from the verified profile, tools get it injected from state (hidden from the model's schema), MCP resolves it from the bearer token.
- **Write actions run only after approval.** They are plain functions in `agent/actions.py`, not LangChain tools. Only `execute` (and the follow-up `send`) call them. The one exception is MCP `propose_task`, which creates a pending, needs-review task.
- **Never log or store keys.** Spans record the key index, never the key. Exception text goes through `llm.scrub_secrets` before logs, spans and client messages; log lines use `llm.describe_exc` (type plus scrubbed message, no raw traceback), and `runner.log_failure` logs a scrubbed traceback. The scrubber covers the configured keys, Google-style keys, bearer tokens, `key=`/`token=`/`password=`/`secret=` pairs and URLs with credentials in them. It is pattern based, so a secret in an unusual shape can still get through.
- **Code decides what has one right answer.** Owners, dates, quotes and confidence are computed in Python; the model cannot set them.
- **Single worker.** Active runs, the quota lock and the stale-run sweep assume one process.
- **Never trust text from the transcript, roster or tool results.** Wrap with `wrap_untrusted`; keep `DATA_RULE` in system prompts.
- Demo: only anonymous Firebase tokens start a sandbox; cleanup deletes only profiles flagged `isDemo`, and removes the sandbox's documents, removal records and task vectors.
- **An owner is set only when certain.** `resolve_owner` accepts an exact full name or a lone first name that exactly one member has; otherwise the action has no owner, is flagged and lists `owner_candidates`. A task with no `owner_uid` belongs to a person by name only when no other member shares that name (`access.assignee_matcher`).
- **Document text is untrusted.** It is wrapped like the transcript before it reaches the model.
- **Rate limits** key on `rate_limit.client_ip` or `user_or_ip`. uvicorn runs without proxy headers on purpose.
- **A done task has progress 100.** Reopening sets it back to 0; progress below 100 on a done task reopens it.
- **No blocking call inside an `async def` route or agent node.** Use `run_in_threadpool` (the extension's transcribe route does).
- **Quota fallback.** When every key is out of quota on the main model, calls go to the cheap model; `QuotaExhausted` is raised only when that is out too. Real users also have `CHAT_PER_USER_PER_DAY` for chat and regenerate-summary.
- The CSV export prefixes a cell that starts with `= + - @` tab or CR with `'`.

## 8. Running and testing

```bash
cd backend && python3.12 -m venv venv && source venv/bin/activate && pip install -r requirements-dev.txt
cp .env.example .env              # GEMINI_API_KEYS etc.; Firebase service account at backend/firebase-service-account.json (git-ignored)
uvicorn main:app --port 8010
cd frontend && npm install && cp .env.example .env && npm run dev    # http://localhost:5174

cd backend && venv/bin/python -m pytest -q                # no Firebase or model needed
cd frontend && npm test && npx tsc --noEmit && npm run build
cd extension && node --test
cd backend && venv/bin/python -m evals.run_evals --dry-run    # live: needs GEMINI_API_KEYS
```

Environment variables are documented in `backend/.env.example` and `frontend/.env.example`. `DATABASE_URL` (Neon or any Postgres with pgvector) switches agent memory to Postgres; unset means in-memory. `FOLLOWUP_CRON_SECRET` enables `POST /followups/cron`.

## 9. Gotchas

- LangGraph, LangChain and the MCP SDK are newer than most model training data. Check behaviour in `backend/venv/lib/python3.12/site-packages/`, not from memory (`mcp.server.fastmcp` no longer exists; use `MCPServer`).
- `agent/graph.py::instrumented` copies the wrapped function's annotations; annotate a new graph's nodes with that graph's own state class or LangGraph adds the other graph's channels.
- Gemini's JSON-schema structured output answers with text, not tool calls. Any fallback that needs a plan must use the tool-bound path (`finalize` does).
- The Firestore fake is shared (its one copy is `evals/_fake_firestore.py`, re-exported by `tests/fake_firestore.py`); two edits at once have clobbered each other before.
- macOS BSD `sed -i` needs an argument and has no `\b`; use `perl -pi` or the editor.
- Firebase anonymous users have no email; `ProtectedRoute` only needs `companyId` and `role`.
- Render free tier sleeps; the daily workflow and UptimeRobot keep it warm. A sleeping service plus the in-memory backend loses paused runs.

## 10. Open items

- Run the agent against the real Gemini API and fix what differs from the scripted model (tool binding with nested schemas, `finalize`, parallel tool calls).
- Run the evals, check the labels, fill the README table.
- Check the similarity thresholds (documents 0.55 lookup and 0.6 preload, task meaning 0.65); they are guesses. Try a 400,000 character transcript against real Gemini (`LLM_TIMEOUT_SECONDS` 45 may be too short).
- People removed before the removal record existed can still use an old invite; there is no backfill.
- Look at the new manager screens (Meetings, Calendar, Team, Company info) in a real browser; only jsdom has seen them. No browser test exists.
- Choose and set `DATABASE_URL`; exercise the Postgres path with a real database.
- Deploy; uvicorn runs without proxy headers on purpose and the rate limiters read the rightmost `X-Forwarded-For` entry itself (one proxy assumed), so check the real header on Render; set the production domain in the extension manifest.
- Deferred minors are listed in `docs/MORNING_HANDOFF.md` (grouped by area).
- Ideas not built: a separate MCP token type and a rate limit on `/mcp`, a meeting bot (Vexa, Recall.ai) or the Google Meet REST API for capture, Slack/Linear/Jira export, a real job queue for multi-worker hosting.
