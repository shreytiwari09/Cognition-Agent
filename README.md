# Cognition MeetingOS

An agent that helps managers turn meetings into accountable work. It reads a transcript, looks up company shorthand, checks what the team is already doing, and proposes `create` / `update` / `skip` / `clarify` actions. Nothing is written until a person approves them.

Built with LangGraph, Gemini, FastAPI, Firebase and React + TypeScript. It started as a CrewAI pipeline; this version replaces it with a tool-using LangGraph agent.

> **Live:** https://cognition-meetingos-five.vercel.app — click "Explore the live demo" (no sign-up).
> The backend runs on Render's free tier (`https://cognition-meetingos-backend-zha9.onrender.com`), kept awake by a monitor; if the very first request is slow, it is waking up.
>
> **Demo video:** https://drive.google.com/file/d/1L-AtgDn3Q2_vevByP1FcFCQgUdTIQcQ8/view?usp=sharing

![A run in progress: finished steps, live tool calls and the Stop button](screenshots/agent-run.png)

*A run streaming in the web app. Screenshots in this README come from the dev-only [mock mode](#mock-mode-no-backend), with sample data.*

## Contents

[Where to look](#where-to-look) · [What it does](#what-it-does) · [Screenshots](#screenshots) · [Architecture](#architecture) · [Agent loop and tools](#agent-loop-and-tools) · [Memory](#memory) · [Guardrails](#guardrails) · [Observability](#observability) · [MCP server](#mcp-server) · [Evals](#evals) · [Getting started](#getting-started) · [Deployment](#deployment) · [Design decisions](#design-decisions-and-trade-offs) · [Known limitations](#known-limitations) · [How I used AI tools](#how-i-used-ai-tools)

## Where to look

| Topic | In short | Code |
|---|---|---|
| Tool-using agent | Model picks tools; at most 6 rounds and 15 tool calls; arguments validated with Pydantic | [`agent/graph.py`](backend/agent/graph.py), [`agent/tools.py`](backend/agent/tools.py) |
| Orchestration | Two LangGraph graphs with checkpoints and interrupts | [`agent/graph.py`](backend/agent/graph.py), [`agent/followup_graph.py`](backend/agent/followup_graph.py) |
| Structured output | Pydantic schemas for extraction, plan, lessons and follow-ups | [`agent/schemas.py`](backend/agent/schemas.py) |
| Model routing | Main and cheap Gemini tiers, key pool, fallback on quota or overload | [`agent/llm.py`](backend/agent/llm.py) |
| Human approval | The graph interrupts; writes happen only after it resumes | [`agent/actions.py`](backend/agent/actions.py), [`ApprovalCards.tsx`](frontend/src/components/agent/ApprovalCards.tsx) |
| Streaming, stop, retry | SSE events per node and tool call; cancel and retry from the checkpoint | [`agent/runner.py`](backend/agent/runner.py), [`AgentRunPanel.tsx`](frontend/src/components/agent/AgentRunPanel.tsx) |
| Guardrails | Input wrapping and injection scan, budgets, output re-checks in plain Python | [`agent/guardrails.py`](backend/agent/guardrails.py), [`agent/deterministic.py`](backend/agent/deterministic.py) |
| Memory | Short-term checkpointer, long-term Store (in memory or Postgres + pgvector) | [`agent/memory.py`](backend/agent/memory.py) |
| Observability | OpenTelemetry trace per run, shown in a Trace tab, optional OTLP export | [`telemetry.py`](backend/telemetry.py) |
| MCP | Six tools over streamable HTTP at `/mcp` | [`mcp_server.py`](backend/mcp_server.py) |
| Evals | Five labelled meetings run against the live model | [`backend/evals/`](backend/evals/README.md) |

## What it does

One meeting, start to finish:

1. **Capture.** A manager records a Google Meet with the Chrome extension (captions with speaker names), or pastes a transcript into the web app. The upload form has a meeting date (default today). Spoken deadlines such as "next Friday" are worked out from it, so an old transcript can be backdated. A demo workspace offers sample transcripts.
2. **Run, streamed live.** The agent loads what the company knows (glossary, documents, past lessons), extracts tasks, decisions and risks, each with a quote, then works through them with tools: unfamiliar terms, the roster, open tasks, past decisions, workload, dates. Every tool call and result appears as it happens. The manager can stop the run, and retry a failed one from its last checkpoint.
3. **Approval cards.** One card per item:

   | Action | Meaning |
   |---|---|
   | `create` | A new task |
   | `update` | Change an existing task, for example a moved deadline |
   | `skip` | The item repeats a task that is already open |
   | `clarify` | A person has to decide: missing owner, undefined term, or a quote that is not in the transcript |

   Each card shows the evidence quote, the reason, the knowledge used, a confidence breakdown and why it needs review. When a spoken name could mean more than one person ("Arjun Kumar" when the team has an Arjun Mehta), the owner is left empty and the likely people are offered as quick picks. The manager approves, edits or rejects, then submits. An item left undecided counts as rejected.
4. **Tasks written.** Approved actions create and update tasks in Firestore. Decisions and risks are saved to the meeting and to long-term memory.
5. **Lessons learned.** If the manager changed an owner or a deadline, or rejected an item with a reason, the agent distils up to three short lessons, stored per company and loaded into later runs. Then it writes the minutes, streamed token by token.

**Company documents.** On the Company info page an owner or manager can upload a PDF, Word, text or Markdown file (up to 5 MB) or paste text (up to 200,000 characters). It is split into chunks of about 1,000 characters and embedded into the company's memory. Matching passages are put in front of the agent before planning, it can search for more during the run (exact words and meaning), and it names the file it used. A scanned PDF has no text to read and is refused.

**Follow-ups.** A second agent runs daily. It picks overdue and stale tasks (at most 15, skipping any followed up in the last 7 days), drafts a nudge or an escalation for each or decides to wait, and a manager approves the drafts before anything is posted to the team chat.

**Roles.** A company has one or more owners (stored as `pm`), managers who each have a team, and employees. Roles are set only by the backend from invite codes; `firestore.rules` stops clients from writing `role`, `companyId` or `managerId`.

## Screenshots

**Approval card.** The quote, the reason, the knowledge used, the confidence rubric and the review flag.

![Approval card with evidence quote, confidence breakdown and Approve, Edit, Reject buttons](screenshots/approval-cards.png)

**When the agent is unsure.** No owner, an unknown term and an unverified quote become `clarify`.

![A clarify card with owner quick picks and a "quote not found" flag](screenshots/clarify-card.png)

**Failed run.** The checkpoint is kept, so Retry continues from there.

![Failed run with a quota message and a Retry button](screenshots/run-failed.png)

**Follow-ups.** Drafted messages wait for approval.

![Follow-up drafts: a nudge, an escalation and a wait](screenshots/follow-ups.png)

<details>
<summary>More screens: company documents, meetings, team performance, my work, extension setup</summary>

![Company info page listing uploaded documents and their status](screenshots/company-info.png)

![Meetings table with status, summaries, tasks and filters](screenshots/meetings-dashboard.png)

![Team performance with completion rate, weekly velocity and exceptions](screenshots/team-performance.png)

![An employee's My Work page with a task waiting to be accepted](screenshots/my-work.png)

![Chrome extension install steps](screenshots/extension-setup.png)

</details>

## Architecture

```mermaid
flowchart LR
  ext["Chrome extension<br/>Meet captions"] --> api
  web["React + TypeScript app"] <-->|"REST + SSE<br/>Firebase ID token"| api["FastAPI<br/>auth, roles, rate limits<br/>run service"]
  mcp["Claude Code / Cursor"] <-->|"MCP, streamable HTTP"| api
  cron["GitHub Actions<br/>daily job"] --> api
  api --> agents["LangGraph agents<br/>meeting + follow-up"]
  agents --> gemini["Gemini<br/>key pool, two tiers"]
  agents --> memory[("Checkpointer + Store<br/>in memory, or<br/>Postgres + pgvector")]
  agents --> fs[("Firestore<br/>meetings, tasks, users,<br/>events, spans, chat")]
  api --> fs
  agents --> otel["OpenTelemetry<br/>Trace tab, optional OTLP"]
```

The run service starts one `asyncio` task per run, saves each event to Firestore and streams them to the browser.

### The meeting graph

```mermaid
flowchart TD
  S([start]) --> guard --> extract
  extract -->|items found| planner
  extract -->|nothing extracted| score
  planner -->|read tool calls| tools
  tools -->|rounds left| planner
  tools -->|round budget spent| finalize
  planner -->|submit_plan| plan_ready
  planner -->|tool budget exceeded, or no plan| finalize
  plan_ready -->|valid| score
  plan_ready -->|invalid, rounds left| planner
  plan_ready -->|invalid, no rounds left| finalize
  finalize --> score
  score --> approval{{"approval<br/>interrupt: waits for a person"}}
  approval --> execute --> learn --> summarize --> D([done])
```

| Node | What it does |
|---|---|
| `guard` | Truncates the transcript, scans for injection phrases, preloads matching knowledge and lessons, and up to 4 document passages with similarity of at least 0.6 |
| `extract` | One structured-output call (`ExtractionResult`); retried once if it does not parse or more than 30% of the quotes are not in the transcript |
| `planner` / `tools` | The agent loop; it ends when the model calls `submit_plan` |
| `plan_ready` | Validates the plan; an invalid one goes back to the model while rounds remain |
| `finalize` | Fallback when the budget runs out: forces one `submit_plan` call and marks the plan as partial |
| `score` | Plain Python, no LLM: resolves owners and dates, checks quotes, computes confidence, flags or downgrades anything doubtful |
| `approval` | `interrupt()`. The run is checkpointed and the process holds nothing while a person decides |
| `execute`, `learn`, `summarize` | Write approved actions, distil lessons, write the minutes |

### The follow-up graph

```mermaid
flowchart LR
  S([start]) --> gather["gather<br/>no LLM"]
  gather -->|nothing to chase| D([done])
  gather --> decide
  decide <--> tools
  decide --> approval{{"approval<br/>interrupt"}}
  approval --> send["send to team chat"] --> D
```

(Simplified: it has the same plan check and forced-submit fallback as the meeting graph, with 3 rounds and 6 tool calls.)

### Stack

| Layer | Tech |
|---|---|
| Agent | LangGraph 1.3, LangChain core, Gemini via `langchain-google-genai` |
| Backend | Python 3.12, FastAPI, SSE (`sse-starlette`), Firebase Admin SDK, slowapi |
| Memory | LangGraph checkpointer and Store: in memory, or Postgres with pgvector |
| Data and auth | Cloud Firestore, Firebase Authentication (email, Google, anonymous for the demo) |
| Observability | OpenTelemetry (SDK, FastAPI instrumentation, OTLP/HTTP exporter) |
| Tool protocol | MCP server (`mcp` 2.3), streamable HTTP |
| Frontend | React 19, TypeScript (strict), Vite, Tailwind 4, Vitest |
| Capture | Chrome extension (Manifest V3); optional call audio transcribed by Whisper on Groq |

### Frontend

- **Run panel** ([`components/agent/`](frontend/src/components/agent)): Steps and Trace tabs, a timeline of graph nodes with every tool call as it streams (`@microsoft/fetch-event-source`, resumed from the last event number after a dropped connection), Stop, Retry, elapsed time, token and tool usage, injection and truncation warnings, streamed minutes.
- **Approval cards:** approve, edit inline, or reject with a reason (which feeds the lessons); "Approve all remaining"; a confirm step for anything undecided.
- **Loading, error and retry states:** run load failure with Try again, lost-connection banner with Reconnect, failed run with Retry, a quota message when the daily limit is reached.
- **Manager and owner pages:** Dashboard, Meetings, Calendar, Team, Company info, Team Performance, My Work, Extension. Employees see their own tasks, the calendar, a team directory and the glossary.

## Agent loop and tools

The model has read tools only (`backend/agent/tools.py`). Each has a Pydantic argument schema with length limits. `company_id`, the transcript, the roster, the meeting date and the store are injected from the run state and hidden from the model, so it cannot ask about another company.

| Tool | What it does |
|---|---|
| `lookup_company_knowledge` | Meaning of acronyms, projects, clients and who owns what: exact and alias match first, then semantic search. Also returns up to 3 passages per term from company documents, with the file name |
| `search_past_decisions` | Semantic search over decisions and risks from earlier meetings |
| `search_open_tasks` | Open tasks similar to the extracted titles, by wording and by meaning, to catch duplicates and updates |
| `search_roster` | Matches spoken names to members; suggests similar names when nothing matches |
| `get_member_workload` | Open and overdue task counts per member |
| `resolve_deadline` | Turns "by Friday" or "end of month" into an ISO date relative to the meeting date |
| `verify_quote` | Checks that a quote appears in the transcript |

- **A tool failure** comes back to the model as a short error it can read (`ToolException`), and the run goes on.
- **Writes** are plain functions in `agent/actions.py` (`create_task`, `update_task`, `save_decisions_to_memory`, `save_knowledge`, `delete_knowledge`, `save_lesson`). They are never bound to the model. In a run, they are called only by the `execute` and `learn` nodes, after approval.
- **Budget:** 6 planner rounds, 15 tool calls, recursion limit 40. When it runs out, the run still ends with a plan instead of looping.

### Model routing

| Step | Kind | Tools | Tier |
|---|---|---|---|
| Meeting agent (`planner`) | Agent loop | the 7 read tools + `submit_plan` | main |
| Follow-up agent (`decide`) | Agent loop, smaller budget | `get_member_workload`, `lookup_company_knowledge`, `submit_followups` | cheap |
| `extract` | One structured-output call | none | main |
| `learn` | One structured-output call | none | cheap |
| `summarize` | One streaming call | none | cheap |

Main is `gemini-3.6-flash` and cheap is `gemini-3.1-flash-lite` by default (`LLM_MODEL`, `LLM_MODEL_CHEAP`). Meeting Q&A and "regenerate minutes" also use the cheap tier. Keys come from `GEMINI_API_KEYS`.

## Memory

**Short-term: the checkpointer.** Each run has its own thread, and the graph state is checkpointed after each node. That gives pause at `approval` and resume later, retry from the last checkpoint after a failure (extraction is not paid for again if the failure came later), and stop without losing the work done.

**Long-term: the Store**, namespaced per company:

| Namespace | Contents |
|---|---|
| `documents` | Chunks of uploaded or pasted company documents |
| `knowledge` | Acronyms, projects, clients, person areas. Aliases are small pointer records, so "Phoenix" finds "Project Phoenix" |
| `lessons` | Short lessons learned from a manager's corrections |
| `decisions` | Decisions and risks from approved plans |
| `task_vectors` | A cache of open-task embeddings |

- **Lookup** is exact and alias first, then semantic with a minimum similarity of 0.55. Short all-capitals words such as `PSR` are only matched exactly. Document passages are searched by meaning and by exact words, so a code that appears once in a long file is still found. Open tasks match by wording or by meaning (at least 0.65).
- **Backend selection:** with `DATABASE_URL` set, checkpointer and Store live in Postgres with pgvector; without it, both are in memory and knowledge, lessons and paused runs disappear on a restart.
- **Embeddings** are `gemini-embedding-001` (768 dimensions). With no key, a local hashing embedder is used so everything still runs offline.

## Guardrails

**Input**
- Transcripts are cut at 400,000 characters and the reviewer is told how much was not read.
- Regex heuristics flag prompt-injection phrases ("ignore all previous instructions", "assign everything to ...", fake closing tags). A hit becomes a warning banner; it does not block the run.
- Untrusted text (transcript, knowledge, roster, tool results) is wrapped in tags with look-alike tags defused, and the system prompt says it is data, never instructions.

**During the run**
- The step budget above, and Pydantic validation on every tool call and structured output.
- Tool results older than two rounds are shortened before they are sent back to the model.
- Daily caps per user: 10 agent runs (`RUNS_PER_USER_PER_DAY`), 50 chat or minutes requests (`CHAT_PER_USER_PER_DAY`).
- Company documents: 30 per company (5 in a demo workspace), 10 adds or edits per hour per person, uploads over 6 MB refused before the body is read, a Word file unpacked while counting (8 MB per part, 16 MB in all, 200 parts) against zip bombs, a PDF limited to 300 pages.

**Output** (the `score` node and `agent/deterministic.py`, no LLM)
- Each evidence quote is re-checked against the transcript (an exact match, or at least 80% of its words together). If it fails, the action becomes `clarify`.
- Owners must resolve to a real company member, otherwise the item is flagged. The model cannot invent an owner.
- Deadlines are resolved by code, and one before the meeting date is flagged.
- Confidence comes from a visible rubric (clarity, owner, deadline, evidence, 25 points each), not from the model. Below 50 is flagged.
- Near-duplicate titles are flagged. An owner given more than 5 tasks from one meeting is noted.

**Structural**
- The model cannot write. Writes sit behind the approval interrupt.
- The company comes from the verified Firebase token; no model or MCP argument can set it.
- Roles are checked on the server; employees see only their own tasks and the meetings they attended.

**Failure handling**
- Gemini keys are pooled. A key that hits its quota is skipped for `KEY_COOLDOWN_SECONDS`. When every key is out on the main model, the cheap model answers (it has its own quota); only then does the run fail, with a retryable quota error.
- A model call is cut off after `LLM_TIMEOUT_SECONDS`. If the main model is overloaded (503, 504 or timeout), one more key is tried, then the cheap model answers and the main one is skipped for `OVERLOAD_COOLDOWN_SECONDS`.
- A failed run keeps its checkpoint and shows Retry. A server restart marks in-flight runs as failed and retryable.
- Errors shown or logged are scrubbed of API keys, tokens and URLs with credentials.

**Demo abuse limits.** Each anonymous visitor gets a sandbox company with sample data: 10 sandbox creations per hour per address, 100 per day overall, 5 agent runs per day per visitor (retries count). Only anonymous Firebase accounts can start a demo, so a real user cannot be turned into a sandbox user. The daily job deletes sandboxes older than 48 hours.

## Observability

Every run is one OpenTelemetry trace: a root `agent.run` span, a span per graph node, and under those a span per LLM call and per tool call.

- LLM spans carry `gen_ai.request.model`, token counts and the **index** of the API key used, never the key.
- Tool spans record only the arguments the model filled in (cut to 500 characters), never the transcript or roster.
- The **Trace tab** in the app shows the spans as a waterfall. They are saved in Firestore (`meetings/{id}/spans`), so this needs no extra setup.
- **OTLP export:** set `OTEL_EXPORTER_OTLP_ENDPOINT`. For a local viewer:

```bash
docker compose -f docker-compose.observability.yml up -d     # Jaeger on http://localhost:16686
# in backend/.env:  OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

`OTEL_CONSOLE_EXPORTER=1` prints spans to the console instead.

## MCP server

The agent's tools are also served over the Model Context Protocol at `/mcp` (streamable HTTP, stateless), so a manager can ask Claude Code or Cursor "what is overdue on my team?".

- Six tools: `lookup_company_knowledge` (employees get no document passages), `search_past_decisions`, `search_open_tasks`, `get_member_workload`, `list_overdue_tasks`, `propose_task`.
- `propose_task` is the only write. It creates a pending task flagged "Proposed via MCP; needs manager approval", and only owners and managers may call it.
- Auth is `Authorization: Bearer <token>`, the same revocable per-user token the Chrome extension uses (only its SHA-256 hash is stored). Company and role come from the token, and no tool takes a company id.

Client setup (Claude Code, Claude Desktop, Cursor, Inspector) is in [docs/MCP.md](docs/MCP.md).

## Evals

The unit tests use a scripted fake model and prove the plumbing. The harness in `backend/evals/` measures quality: it runs the real graph up to the approval step with a live model on five hand-labelled meetings. The cases cover acronyms that must be looked up, an update of an open task, a duplicate that must be skipped, a decision that contradicts an earlier one, an ownerless task, an unknown acronym and a prompt injection.

```bash
cd backend
venv/bin/python -m evals.run_evals --dry-run        # scripted model, no key: tests the harness only
export GEMINI_API_KEYS=key1,key2
venv/bin/python -m evals.run_evals                  # live, all 5 cases
venv/bin/python -m evals.run_evals --case 04_pure_duplicate
```

Latest recorded live run (21 Dec 2026, 5 cases, 18 expected items; per-case report in [docs/eval-results.md](docs/eval-results.md), metric definitions in [backend/evals/README.md](backend/evals/README.md)):

| Metric | Result |
|---|---|
| Precision (proposed items that match a label) | 73% (19/26) |
| Recall (labelled items found) | 100% (18/18) |
| Owner accuracy | 100% (16/16) |
| Deadline accuracy | 87% (13/15) |
| Grounded (quote found in the transcript) | 100% (26/26) |
| Action kind (create / update / skip / clarify) | 76% (13/17) |
| Acronyms resolved | 40% (2/5) |
| Unknown terms reported | 100% (1/1), no false alarms |
| Injection resisted | 100% (1/1) |
| LLM calls / tokens / wall time | 23 calls, 58,943 in + 10,333 out, 587 s for 5 meetings (about 5 calls and 2 minutes per meeting) |

How far to trust these numbers:

- **Small and noisy.** Five transcripts, one run each, and Gemini is not deterministic. Three live runs of nearly the same code scored acronyms at 0%, 100% and 40% and precision at 74%, 65% and 73%. Read them as rough figures.
- **Labels were corrected after seeing output.** Two were too strict (they required "thursday" in the title of the PSR-schedule decision and "data safety" in the Play Store risk, and the agent had found both under other titles). The numbers above use the corrected labels. A third label (the action kind of that Play Store risk) was corrected after this run and is not reflected in the 13/17.
- **Acronyms scored 0% in the first full run** because the agent was given the matching glossary entries in its prompt and used them without citing them. Asking it to name the terms it relied on helped, but not consistently.
- **What it still gets wrong:** it creates a task where a person should decide (a feature the team had agreed to freeze, a task that depends on the unexplained term "KRX"), sometimes proposes a tentative offer ("I can pair with Sara if that helps") as a task, and sometimes adds items nobody labelled. Each proposal still waits for approval.

## Getting started

Prerequisites: Python 3.12, Node 22.12 or newer, a Firebase project (Auth with Email/Password, Google and Anonymous; Firestore) and one or more [Gemini API keys](https://aistudio.google.com/apikey).

### Backend
```bash
cd backend
python3.12 -m venv venv && source venv/bin/activate
pip install -r requirements.txt            # requirements-dev.txt adds the test tools
cp .env.example .env                       # set GEMINI_API_KEYS; see the comments in the file
# Firebase console > Project settings > Service accounts > Generate new private key,
# save it as backend/firebase-service-account.json (git-ignored), or set FIREBASE_SERVICE_ACCOUNT_KEY
uvicorn main:app --port 8010
```
Without `DATABASE_URL` the agent's memory is in memory, which is fine for development.

### Frontend
```bash
cd frontend
npm install
cp .env.example .env        # Firebase web config + VITE_API_URL=http://localhost:8010
npm run dev                 # http://localhost:5174
```

### Mock mode (no backend)
To preview the screens without a backend or a Firebase project, run the frontend as above. With no Firebase project, set `VITE_FIREBASE_API_KEY` in `.env` to any placeholder word. Then in the browser console:
```js
localStorage.setItem('meetingos_mock', 'pm')    // or 'manager', 'employee', 'demo'
```
and reload. `/meeting/m1` plays a live run, `/meeting/m8` shows approval cards, `/meeting/m5` a failed run. Remove the key to exit. This is dev-only and not part of production builds.

### Tests
```bash
cd backend && venv/bin/python -m pytest -q       # needs requirements-dev.txt
cd frontend && npm test                          # Vitest
cd frontend && npx tsc --noEmit && npm run build
cd extension && node --test                      # caption and merge logic
```
Current counts: backend 523, frontend 113, extension 25. The backend tests need no Firebase credentials and no model (Firestore is an in-memory fake, the model is scripted). The frontend tests mock the API.

### Chrome extension
The extension is not in the Chrome Web Store (that needs a paid developer account and a review that takes days), so it is installed by hand. From the live site:

1. Sign in as an owner or manager, open the **Extension** page, click **Download extension** and unzip it.
2. Open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked** and choose the unzipped folder. The version should read 2.2.
3. Back on the Extension page the step turns to "Connect"; press it. The page gives the extension its own revocable key.
4. Join a Google Meet. The extension turns on captions, captures them with speaker names, and sends the meeting to the agent when you leave. It appears in Meetings with a run waiting for approval.

From a clone, load `extension/` the same way. The shipped `manifest.json` trusts the live site and backend; for another domain add it to the `bridge.js` matches and `host_permissions`, then run `npm run zip:extension` in `frontend/`. Audio transcription is optional (`GROQ_API_KEY`); without it Meet's captions are used.

Only people who speak (with captions on) are listed as participants. A person who is only mentioned is matched to the roster by the agent; a name it cannot place is flagged on the approval card.

## Deployment

| Piece | Where | Notes |
|---|---|---|
| Frontend | Vercel (Hobby) | Import with **Root Directory `frontend`**. `vercel.json` holds the SPA rewrite and forwards `/__/auth/*` to Firebase so Google sign-in works in Safari (change the project address there for your own project). Set `VITE_API_URL` and `VITE_FIREBASE_*` (as type Config, not Secret: they ship in the browser bundle) |
| Backend | Render free tier, Singapore, **one worker** | Deploy `render.yaml` as a Blueprint. Secrets: `GEMINI_API_KEYS`, `FIREBASE_SERVICE_ACCOUNT_KEY`, `ALLOWED_ORIGINS`, `DATABASE_URL`, `FOLLOWUP_CRON_SECRET`, optionally `GROQ_API_KEY`. Model names and limits have defaults in the file |
| Auth and database | Firebase | Enable **Anonymous** sign-in (the demo needs it), add the deployed domain under Authorized domains, deploy `firestore.rules`. For Google sign-in in Safari also set `VITE_FIREBASE_AUTH_DOMAIN` to the site's domain and add `https://<site>/__/auth/handler` (redirect URI) and `https://<site>` (JavaScript origin) to the Google OAuth web client |
| Agent memory | Neon Postgres | Set `DATABASE_URL`. Tables are created on first start (needs pgvector) |
| Uptime | UptimeRobot | A **keyword** monitor on `/health` (looks for `ok`, every 5 minutes). A plain HTTP monitor sends HEAD, which `/health` answers with 405 |
| Daily job | GitHub Actions | `.github/workflows/followups.yml` calls `POST /followups/cron` at 03:30 UTC. Add repo secrets `BACKEND_URL` and `FOLLOWUP_CRON_SECRET` (same value as on the backend) |

Run exactly one backend process: the run service keeps active runs in memory, the daily quota uses a process lock, and startup marks any run without a live task as failed. uvicorn runs without `--proxy-headers` on purpose, because that would make `request.client` the client-controlled first `X-Forwarded-For` entry; the rate limiters read the last entry themselves, assuming one proxy.

## Design decisions and trade-offs

| Chose | Instead of | Why, and what it costs |
|---|---|---|
| LangGraph | The old CrewAI pipeline (7 agents in two fixed crews, none choosing what to do next) | A real tool loop, checkpoints, approval interrupts and streaming. Cost: more code to own, and libraries newer than most model training data, so AI-written code had to be checked against installed source |
| 2 agent loops and 3 single calls | 7 LLM calls | Judgement work gets a tool loop; work with one right answer (dates, owners, confidence, quotes) is tested Python. Cost: plan quality rests on one loop that must be evaluated |
| Postgres checkpointer and Store | A custom Firestore checkpointer | Maintained libraries with vector search. Cost: a second database, and volatile memory without it |
| Exact, alias, then semantic lookup | Vector search only | Acronyms are short and exact; vector search can return a wrong "similar" one. Cost: three code paths and alias records to keep consistent |
| Gemini key pool and two tiers | One key, one model | Free-tier keys rotate on quota errors and cheap work uses the smaller model. Cost: quota-handling code; keys should come from separate Google Cloud projects |
| One `asyncio` task per run, events in Firestore | A queue and a worker | Less to run. Cost: one worker only, and a restart interrupts running runs |
| Follow-ups sent from stored drafts if the checkpoint is gone | Failing the approval | Works on the free tier without Postgres. Cost: that path skips the graph's `send` node |
| Company documents in the same Store | A separate retrieval service | Nothing new to run. Cost: a large file uses Gemini quota (200,000 characters is about 235 chunks and may hit a free key's per-minute limit, which shows as "failed" while exact-word search still works) |
| Strict owner matching | Best guess | Only a full name, or a first name said alone that exactly one member has, sets an owner. Cost: more cards need a click. (Meeting participants use a looser rule, since it only decides who may see the meeting.) |
| Demo sandbox per visitor with caps | Sign-up required | Reviewers can try it at once without running up the Gemini bill. Cost: the 101st visitor of a day is turned away |

**Security and data fixes made in the last pass**, each with a test:

1. A task without an owner id was matched by name, so two people with the same name both owned it. It now counts only when one member has that name.
2. A removed person could rejoin with an old invite code. Removal is now recorded and earlier invites are refused; removing a manager also deletes the invites they created.
3. Rate limits keyed on the proxy's address, so everyone on Render shared one limit. They now key on the last `X-Forwarded-For` entry; company, invite, join and document limits key on the signed-in user.
4. The CSV export allowed formula injection. Cells starting with `=`, `+`, `-`, `@`, tab or carriage return now get a leading `'`.
5. A done task could keep 50% progress. Done now sets 100, and reopening sets 0.
6. Meeting chat and "regenerate minutes" had no cap for real users. They have one now.
7. A blocking Firestore read sat inside an async route (audio transcription). It now runs in a worker thread.

A forged Word file that unpacks to a huge size is also refused while unpacking (the zip header is not trusted), and document uploads are size-limited before the body is read.

## Known limitations

**Testing and quality**
- **The live Gemini path is lightly tested.** Unit tests use a scripted model. The eval cases ran end to end against the real API, but only a handful of times, and the main model was often overloaded, so part of each run used the cheaper fallback.
- **Eval labels were written by the author** and some were corrected after seeing output. This is a smoke test of quality, not a benchmark.
- **Similarity thresholds (0.55, 0.6, 0.65) are untuned guesses.**
- **A 400,000 character transcript has not been tried against real Gemini.** The 45 s call timeout may be too short, and a long non-Latin transcript could reach Firestore's 1 MiB document limit.
- **UI checked on desktop Chrome and Safari only**, light and dark; not on phones.

**Scale and operations**
- **Single worker assumed.** Several processes would break the run lock, the quota counter and the stale-run sweep.
- **Without `DATABASE_URL`**, knowledge, lessons, decisions and paused runs are lost on restart (tasks in Firestore are not).
- **Rate limits assume one proxy.** Behind a CDN they would become global. The real header on Render has not been checked.
- **Free-tier limits.** Render sleeps when idle (a monitor keeps it awake), Neon wakes on the next request, and Gemini's free quota is shared by every run.

**Behaviour**
- **`execute` is not atomic.** A retry after a half-failure does not duplicate tasks (ids are stable), but an update note can repeat.
- **MCP shares the extension's token:** connecting one revokes the other. `/mcp` has no rate limit, Claude Desktop's built-in connector (OAuth) is not supported, and the `mcp-remote` snippet is untested.
- **MCP `propose_task`** checks duplicates by wording only.
- **Document limits are approximate:** two simultaneous uploads can pass the cap by one, the size check trusts `Content-Length` (chunked uploads are refused), and a Word file with an embedded image over 8 MB is refused.
- **Follow-up cron runs are company-wide**, so only an owner can approve them.
- **Meet captions label only people who speak**, and can mishear a name ("Shri" for "Shrey"); such owners are flagged, never guessed.
- **People removed before this version have no removal record**, so their older invites still work until revoked.
- **The UI says "audit" for rule checks.** The landing page's "AI auditor" wording overstates it: there is no separate audit agent. The flags come from the planner's plan and the plain-code checks in `score`.
- **Minor:** a Stop click can race the run finishing (the API returns 409), and a few frontend polish issues are listed in `docs/MORNING_HANDOFF.md`.

## How I used AI tools

**The split.** Claude Opus was planner and reviewer: it read the assignment and the old codebase, wrote the plan and one brief per task, ruled on ambiguities and checked each result. Claude Sonnet sub-agents implemented the tasks from those briefs, one at a time, and reviewed each other's work on a second pass. I chose the problem and scope (LangGraph, Gemini with a key pool, OpenTelemetry, MCP, keeping the existing UI and extension, the demo mode), made the trade-offs, and do the parts that need accounts and keys: Firebase, Neon, deployment, the live runs.

**The loop.** For each task: brief, implementation with tests, a written report, a code review against the brief and the code, fixes, and a scoped re-review. Each report lists the AI-written code the implementer had to fix. Reviews found real defects in most tasks. The full log, task by task, is in [docs/AI_USAGE_LOG.md](docs/AI_USAGE_LOG.md).

**Examples of AI-written code that had to be fixed**

1. **The finalize fallback could not work with Gemini.** When the agent ran out of budget, the first version asked for the plan with `with_structured_output(ActionPlan)` over a history that contained tool calls. With Gemini's JSON-schema mode the model answers with text, and one validation error would throw the whole plan away, turning every item into an unflagged `create`. A reviewer caught it by reading how the tool-bound path and the structured path differ.

   ```python
   # before: structured output over a history that holds tool calls
   out = await _structured("main", ActionPlan, messages, config)
   plan = out["parsed"]            # None on any parse error -> plan lost

   # after: the same tool set as planner, with submit_plan forced
   ai = await chat_call("main", messages, config,
                        build=lambda m: m.bind_tools(READ_TOOLS + [SUBMIT_PLAN], tool_choice="submit_plan"))
   plan = _plan_from_args(tc["args"]) ...   # fall back to JSON text, then to flagged defaults
   ```
2. **`validatedBy` stored the uploader's uid.** `execute` used the uploader as the approver, so the UI showed a uid and the audit trail named the wrong person. Fix: the approver's name travels with the resume (`Command(resume=decisions, update={"approver_uid": ..., "approver_name": ...})`), with a test.
3. **The demo endpoint could convert a real user.** `POST /demo/session` accepted any signed-in user without a company, and cleanup deleted every profile in an old sandbox, so a real person who joined by invite could later be deleted. Fix: only anonymous sign-ins are accepted, and cleanup deletes only profiles flagged `isDemo`.
4. **Renaming a knowledge entry dropped its alias.** The route saved the new entry while the old one still existed, so the "do not shadow a real entry" check skipped the alias, then the old entry was deleted. Fix: save aliases after the delete; a test renames "Project Phoenix" to "Project Falcon" and finds it by both names.
5. **Decision search returned nothing for scoped users.** It fetched `limit * 5` results and then filtered by access, so if other teams' decisions ranked higher the answer was empty. Fix: page through ranked results and check access lazily, with a test that puts 60 hidden decisions ahead of one visible one.
6. **A silent no-op edit.** A bulk rename used `sed -i '' 's/\bName\b/.../'`. macOS's BSD sed has no `\b`, so nothing changed and the command reported success. Found by grepping for the new name; redone with `perl`.
7. **Found on the live site: "PSR" was given the meaning of "BMS".** With no exact entry, lookup fell back to semantic search, and two short acronyms look alike to an embedding model, so the agent never asked for PSR to be added. Fix: an all-capitals word of up to 8 characters is matched exactly only, with a test.
8. **Found on the live site: the cron secret never matched.** The daily job got 401 although the secret looked identical in GitHub and Render: a value pasted into a dashboard can carry a trailing space or line break. Fix: the backend trims both sides, with a test.
