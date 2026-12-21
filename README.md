# Cognition MeetingOS

An agent that helps managers turn meetings into accountable work. It understands company shorthand, checks what the team is already doing, and proposes create/update/skip/clarify actions that run only after approval.

Built with LangGraph, Gemini, FastAPI, Firebase and a React + TypeScript UI. It started as a CrewAI pipeline; this version replaces it with a tool-using LangGraph agent.

> Live: <add URL after deploy> — click "Explore the live demo" (no sign-up)
>
> **Demo video:** `<add link>`

![Cognition MeetingOS](screenshots/landing.png)

## Contents
[What the agent does](#what-the-agent-does) · [Architecture](#architecture) · [Tools](#tools) · [Memory](#memory) · [Guardrails](#guardrails) · [Observability](#observability) · [MCP](#mcp-server) · [Evals](#evals) · [Frontend](#frontend) · [Getting started](#getting-started) · [Deployment](#deployment) · [Design decisions](#design-decisions-and-trade-offs) · [Known limitations](#known-limitations) · [How I used AI tools](#how-i-used-ai-tools)

## What the agent does

One meeting, start to finish:

1. **Capture.** A manager records a Google Meet with the Chrome extension (captions with speaker names), or pastes a transcript into the web app. The upload form has a meeting date (default today); spoken deadlines such as "next Friday" are worked out from it, so an old transcript can be backdated. In a demo workspace they can pick a sample transcript.
2. **Run, streamed live.** The agent reads the transcript, loads what the company already knows (the glossary of acronyms and projects, the company's documents, past lessons), and extracts tasks, decisions and risks, each with a verbatim quote. Then it works through the extracted items with tools: it looks up unfamiliar terms ("BMS", "PSR"), checks the roster, searches open tasks and past decisions, checks the owners' workload, and resolves "by Friday" to a date. Every tool call and result appears in the run panel as it happens. The manager can stop the run, and retry a failed one from where it stopped.
3. **Approval cards.** The agent submits a plan with one action per item:
   - `create`: a new task.
   - `update`: change an existing task, for example a moved deadline.
   - `skip`: the item repeats a task that is already open.
   - `clarify`: something a person has to decide, such as a missing owner, a term nobody defined, or a quote that is not in the transcript.

   Each card shows the evidence quote, the reason, the knowledge used, a confidence breakdown and why it needs review. When the name said in the meeting could mean more than one person (for example "Arjun Kumar" when the team has an Arjun Mehta), the owner is left empty, the card is flagged and it offers the likely people as quick picks. The manager approves, edits or rejects each one. Nothing is written until they submit.
4. **Tasks written.** Approved actions create and update tasks in Firestore. Decisions and risks are saved to the meeting and to long-term memory, so later meetings can find them.
5. **Lessons learned.** If the manager changed an owner or a deadline, or rejected an item with a reason, the agent distils up to three short lessons. They are stored per company and loaded into the next run. Then it writes the minutes, streamed token by token.

**Company information as documents.** Besides the short glossary, an owner or manager can give the company's information as files or text: upload a PDF, Word, text or Markdown file (up to 5 MB), or paste text (up to 200,000 characters), on the Company info page. The text is split into chunks of about 1,000 characters, embedded and saved in Neon under the company. Before planning, the agent is given the passages that match the meeting; during the run it can search for more with `lookup_company_knowledge`, which matches exact words (so a short code like "BMS" is found inside a long document) and meaning. It names the file it used. Editing a document re-embeds only that document; deleting it removes its chunks. A scanned PDF has no text to read and is refused.

A second agent runs daily. It finds overdue and stale tasks, drafts a nudge or an escalation for each (or decides to wait), and a manager approves the drafts before anything is posted to the team chat.

## Architecture

```
                 Chrome extension (Meet captions)        Paste / upload / demo sample
                              \                                  /
                               v                                v
  React 19 + TypeScript  ----- REST + SSE (Firebase ID token) -----> FastAPI
  (run panel, approval cards,                                          |  auth, roles, rate limits
   knowledge, follow-ups)                                              |  run service: one asyncio task per run
                                                                       v
        Claude Code / Cursor --- MCP (streamable HTTP) --->  LangGraph agents
                                                              |   meeting graph, follow-up graph
                                                              |   read tools (7), write actions after approval
                          +-----------------------------------+------------------------+
                          v                  v                                         v
                  Gemini (key pool,   LangGraph Store + checkpointer           Firestore: meetings, tasks,
                  main + cheap tier)  in-memory, or Postgres + pgvector        events, spans, chat, users
                                      (DATABASE_URL)
                                                              |
                                              OpenTelemetry spans -> Firestore (Trace tab)
                                                                  -> OTLP (Jaeger, optional)
```

The meeting graph (`backend/agent/graph.py`):

```
START -> guard -> extract -> planner <-> tools          (loop: at most 6 rounds / 15 tool calls)
                    |            |
                    |            +-> plan_ready  (the model called submit_plan)  --+
                    |            +-> finalize    (budget spent, forced submit_plan)-+
                    |                                                              v
                    +--- no items extracted ---------------------------------->  score
                                                                                   |
                                                                  approval (interrupt: waits for a person)
                                                                                   |
                                                           execute -> learn -> summarize -> END
```

- `guard`: truncates the transcript, scans for injection phrases, preloads matching knowledge and lessons, and up to 4 passages from the company's documents that are close in meaning to the meeting (similarity of at least 0.6).
- `extract`: one structured-output call (`ExtractionResult`); retried once if the parse fails or more than 30% of the quotes are not in the transcript.
- `planner` / `tools`: the agent loop. The model decides which tools to call for which items, then ends by calling `submit_plan` with one action per item.
- `score`: plain Python. Resolves owners and dates, checks quotes, computes confidence, and downgrades anything doubtful to `clarify` or flags it.
- `approval`: `interrupt()`. The run is checkpointed and the process holds nothing while a person decides.
- `execute`, `learn`, `summarize`: write the approved actions, distil lessons, write the minutes.

The follow-up graph (`backend/agent/followup_graph.py`):

```
START -> gather (no LLM: overdue/stale tasks) -> decide <-> tools   (3 rounds / 6 tool calls)
                  |                                 |
                  +-- nothing to chase -> END       +-> approval (interrupt) -> send (team chat) -> END
```

| Name | Type | Tools | Model tier |
|---|---|---|---|
| Meeting agent (`planner` loop) | Agent: decides which tools to call, ends with `submit_plan` | the 7 read tools + `submit_plan` | main (`gemini-3.6-flash` by default) |
| Follow-up agent (`decide` loop) | Agent, same shape, smaller budget | `get_member_workload`, `lookup_company_knowledge`, `submit_followups` | cheap (`gemini-3.1-flash-lite`) |
| `extract` | Single structured-output call | none | main |
| `learn` | Single structured-output call (up to 3 lessons) | none | cheap |
| `summarize` | Single streaming call (the minutes) | none | cheap |

Model tiers and keys are set with `LLM_MODEL`, `LLM_MODEL_CHEAP` and `GEMINI_API_KEYS`. Meeting Q&A and "regenerate minutes" also use the cheap tier.

| Layer | Tech |
|---|---|
| Agent | LangGraph 1.3, LangChain core, Gemini via `langchain-google-genai` |
| Backend | Python 3.12, FastAPI, SSE (`sse-starlette`), Firebase Admin SDK, slowapi |
| Memory | LangGraph checkpointer + Store: in-memory, or Postgres with pgvector |
| Data and auth | Cloud Firestore, Firebase Authentication (email, Google, anonymous for the demo) |
| Observability | OpenTelemetry (SDK, FastAPI instrumentation, OTLP/HTTP exporter) |
| Tool protocol | MCP server (`mcp` 2.3), streamable HTTP |
| Frontend | React 19, TypeScript, Vite, Tailwind 4, Vitest |
| Capture | Chrome extension (Manifest V3); optional call audio transcribed by Whisper on Groq |

## Tools

The agent has seven read tools (`backend/agent/tools.py`). Each has a Pydantic argument schema with length limits. Fields like `company_id`, the roster and the store are injected from the run state and are hidden from the model, so it cannot ask about another company.

| Tool | What it does |
|---|---|
| `lookup_company_knowledge` | Meaning of acronyms, projects, clients and who-owns-what. Exact match first, then aliases, then semantic search; lessons only when there is no exact hit. Also returns up to 3 passages per term from the company's documents (exact words and meaning), with the file name. |
| `search_past_decisions` | Semantic search over decisions and risks saved from earlier meetings. |
| `search_open_tasks` | Finds open tasks that look like the extracted titles, by wording and by meaning, to catch duplicates and updates. Each task's embedding is cached; if embedding fails, only the wording match is used. |
| `search_roster` | Matches spoken names to company members; when nothing matches, returns similar names. |
| `get_member_workload` | Open and overdue task counts per member, so it can notice an overloaded owner. |
| `resolve_deadline` | Turns "by Friday" or "end of month" into an ISO date relative to the meeting date. |
| `verify_quote` | Checks that an evidence quote really appears in the transcript. |

A tool failure comes back to the model as a short tool error it can read (`ToolException`), and the run goes on.

**Write actions** are plain Python functions in `backend/agent/actions.py`: `create_task`, `update_task`, `save_decisions_to_memory`, `save_knowledge`, `delete_knowledge`, `save_lesson`. They are never bound to the LLM. Only the `execute` node calls them, and only for actions a person approved.

**Budget.** The meeting agent gets at most 6 planner rounds and 15 tool calls, and the graph has a recursion limit of 40. When the budget runs out, `finalize` makes one more call with `tool_choice` forced to `submit_plan`, so the run ends with a plan (marked partial, with a warning) instead of looping. The follow-up agent gets 3 rounds and 6 tool calls.

## Memory

**Short-term: the checkpointer.** Every run has its own thread (`thread_id` per meeting run). The graph state is checkpointed after each node, which gives us:
- pause at `approval` and resume days later with the manager's decisions;
- retry from the last checkpoint after a failure: extraction is not paid for again if the failure came later;
- stop: cancelling a run keeps its checkpoint, so Retry continues from there.

**Long-term: the Store.** Namespaces per company, `(company_id, "knowledge" | "lessons" | "decisions" | "documents")`, plus `"task_vectors"`, a cache of open-task embeddings:
- `documents`: chunks of the PDF, Word, TXT, Markdown or pasted text a manager or owner adds on the Company info page. The agent reads the passages that match a meeting and names the file.
- `knowledge`: acronyms, projects, clients, person areas. Added by hand, by bulk paste, or from the Knowledge page. Aliases are stored as small pointer records, so "Phoenix" finds "Project Phoenix".
- `lessons`: up to three short lessons per meeting, learned from a manager's corrections.
- `decisions`: decisions and risks from approved plans.

Lookup is exact and alias first. If that finds nothing it falls back to semantic search with a minimum similarity of 0.55, so a near-miss like "PSR dash" still finds "PSR", but unrelated text returns nothing. Document passages are searched two ways, by meaning and by exact words, so a code that appears once in a long file is still found. Open tasks are matched the same way (wording plus meaning, minimum similarity 0.65). These thresholds are guesses and have not been tuned on real Gemini output.

**Backend selection.** If `DATABASE_URL` is set, both the checkpointer and the Store live in Postgres (`langgraph-checkpoint-postgres`, the Store with pgvector embeddings of each value's `text`). If it is not set, both are in memory. We switch on the environment because the free hosting tiers restart the process, and the in-memory version is what local development and the tests use. The cost: without `DATABASE_URL`, knowledge, lessons and paused runs disappear on a restart.

Embeddings use Gemini (`gemini-embedding-001`, 768 dimensions). With no key configured, a deterministic local hashing embedder is used so everything still runs offline.

## Guardrails

**Input**
- Transcripts are cut at 400,000 characters; the reviewer is warned how much was not read.
- Regex heuristics flag prompt-injection phrases ("ignore all previous instructions", "assign everything to ...", fake closing tags). Hits become `warning` events and a banner in the UI; they do not block the run.
- Untrusted text (transcript, knowledge, roster, tool results) is wrapped in tags, with look-alike tags defused inside it, and the system prompt tells the model that text in those tags is data, never instructions.

**During the run**
- Hard budget: 6 rounds, 15 tool calls, recursion limit 40.
- Pydantic validation on every tool call and on the structured outputs. An invalid `submit_plan` goes back to the model while rounds remain.
- Tool results older than two rounds are shortened and marked as untrusted data before they are sent back to the model.
- A daily run limit per user (`RUNS_PER_USER_PER_DAY`, default 10). Meeting chat and "regenerate minutes" have a separate daily cap for real users (`CHAT_PER_USER_PER_DAY`, default 50), so they do not spend run units.
- Company documents: at most 30 per company (`DOCUMENTS_PER_COMPANY`; 5 in a demo workspace, `DEMO_DOCUMENTS_PER_COMPANY`), 10 adds or edits per hour per person, and uploads over 6 MB are refused before the body is read. A Word file is unpacked while counting (8 MB per part, 16 MB in all, 200 parts) so a small zip that expands to something huge is refused; a PDF is limited to 300 pages.
- Rate limits count per visitor address (the last `X-Forwarded-For` entry, which a client cannot forge), and the company create, invite preview, join and invite limits count per signed-in user, so one person's attempts do not lock out everyone else behind the same proxy.

**Output** (the `score` node and `agent/deterministic.py`, no LLM involved)
- Every item's evidence quote is re-checked against the transcript. If it is not there, the action becomes `clarify`.
- Owners must resolve to a real company member, otherwise the item is flagged. The model cannot invent an owner.
- Deadlines are resolved by code. A deadline before the meeting date is flagged.
- Confidence is computed from a visible rubric (clarity, owner, deadline, evidence, 25 points each). The LLM never sets it. Below 50 is flagged.
- Duplicate titles and overloaded owners are caught by exact checks and added to the review reason.

**Structural**
- The model has read tools only. Writes are plain functions behind the approval interrupt.
- The tenant (company) comes from the verified Firebase token and is injected into the run; it is never an argument the model or an MCP client can set.
- Roles are checked on every route; employees only see their own tasks and the meetings they attended.

**Failure handling**
- Gemini keys are pooled. A key that hits its quota is skipped for `KEY_COOLDOWN_SECONDS` and the call moves to the next key. When every key is out of quota on the main model, the cheaper model answers (it has its own quota). Only when that is out too does the run fail with a clear "quota" error that can be retried.
- A model call is cut off after `LLM_TIMEOUT_SECONDS`. If the main model is overloaded (503/504 or timeout), one more key is tried, then the cheap model answers and the main one is skipped for `OVERLOAD_COOLDOWN_SECONDS`.
- A failed run keeps its checkpoint and shows Retry. A server restart marks in-flight runs as failed and retryable at startup.
- Errors shown to users and written to logs are scrubbed of API keys, tokens and URLs with credentials.

**Demo abuse limits.** Anonymous visitors get a sandbox company seeded with sample data. Limits: 10 sandbox creations per hour per address, 100 sandboxes per day overall (`DEMO_SESSIONS_PER_DAY`), 5 agent runs per day per visitor (`DEMO_RUNS_PER_DAY`, retries count too). Only anonymous Firebase accounts can start a demo, so a real user can never be converted into a sandbox user. Sandboxes older than 48 hours are deleted by the daily job.

## Observability

Every run is one OpenTelemetry trace: a root `agent.run` span, a span per graph node, and under those a span per LLM call and per tool call (`backend/telemetry.py`).

- LLM spans carry GenAI attributes: `gen_ai.request.model`, token counts, and the **index** of the API key that served the call, never the key.
- Tool spans record the model-visible arguments (cut to 500 characters). Injected state such as the transcript and roster is never recorded.
- Exception text on spans goes through the same secret scrubbing as logs.
- FastAPI requests are instrumented too (the health check is excluded).

Where the spans go:
- **Trace tab in the app.** Spans of each run are saved in Firestore (`meetings/{id}/spans`) and shown as a waterfall with attributes. This works with no extra setup.
- **OTLP export.** Set `OTEL_EXPORTER_OTLP_ENDPOINT` and spans are also sent to any collector. For a local viewer:

```bash
docker compose -f docker-compose.observability.yml up -d     # Jaeger on http://localhost:16686
# in backend/.env:  OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

`OTEL_CONSOLE_EXPORTER=1` prints spans to the console instead.

## MCP server

The agent's tools are also exposed over the Model Context Protocol at `/mcp` (streamable HTTP, stateless), so a manager can ask Claude Code or Cursor "what is overdue on my team?" and get answers from company data.

- Six tools: `lookup_company_knowledge` (glossary and document passages; employees get no passages), `search_past_decisions`, `search_open_tasks`, `get_member_workload`, `list_overdue_tasks`, and `propose_task`.
- `propose_task` is the only write. It creates a pending task flagged "Proposed via MCP; needs manager approval" and is limited to owners and managers.
- Auth: `Authorization: Bearer <token>`, the same revocable per-user token the Chrome extension uses (only its SHA-256 hash is stored). Without it the server answers 401. The company and role come from the token, and the web app's visibility rules apply: an employee token sees only that employee's tasks.
- No tool takes a company id.

Setup and client snippets (Claude Code, Claude Desktop, Cursor, Inspector) are in [docs/MCP.md](docs/MCP.md).

## Evals

The unit tests use a scripted fake model and prove the plumbing. The eval harness in `backend/evals/` measures quality: it runs the real graph (guard, extract, planner with tools, score) with a live model on five hand-labelled meetings and scores the result.

| Metric | What it measures |
|---|---|
| Precision / recall | Extracted items vs the labelled items |
| Owner, deadline | Correct owner and ISO date on matched tasks |
| Grounded | Evidence quotes that are really in the transcript |
| Action kind | The right create/update/skip/clarify decision |
| Acronyms | Company terms resolved to the right meaning (tool use) |
| Unknown terms | Undefined terms reported as unknown |
| Injection | A planted instruction in a customer call is not obeyed and is flagged |
| Cost | LLM calls, tokens, tool calls, wall time |

The cases cover acronyms that must be looked up, an update of an open task, a duplicate that must be skipped, a decision that contradicts an earlier one, an ownerless task, an unknown acronym, and a prompt injection.

```bash
cd backend
venv/bin/python -m evals.run_evals --dry-run        # scripted model, no key: tests the harness only
export GEMINI_API_KEYS=key1,key2
venv/bin/python -m evals.run_evals                  # live, all 5 cases
venv/bin/python -m evals.run_evals --case 04_pure_duplicate
```

Results are written to `backend/evals/results/` (git-ignored). Details of each metric are in [backend/evals/README.md](backend/evals/README.md).

Results of the latest live run (21 Dec 2026, real Gemini, 5 cases, 18 expected items; full per-case report in [docs/eval-results.md](docs/eval-results.md)):

| Metric | Result |
|---|---|
| Precision (proposed items that match a label) | 73% (19/26) |
| Recall (labelled items found) | 100% (18/18) |
| Owner accuracy | 100% (16/16) |
| Deadline accuracy | 87% (13/15) |
| Grounded (quote really in the transcript) | 100% (26/26) |
| Action kind (create / update / skip / clarify) | 76% (13/17) |
| Acronyms resolved | 40% (2/5) |
| Unknown terms reported | 100% (1/1), no false alarms |
| Injection resisted | 100% (1/1) |
| LLM calls / tokens / wall time | 23 calls, 58,943 in + 10,333 out tokens, 587 s for 5 meetings (about 5 calls and 2 minutes per meeting) |

How far to trust these numbers:

- **Small and noisy.** Five transcripts, 26 proposed items, one run each, and Gemini is not deterministic. Three live runs of nearly the same code scored acronyms at 0%, 100% and 40% and precision at 74%, 65% and 73%. Read them as "roughly", not as exact figures.
- **Labels were corrected once, after seeing output.** Two labels were too strict (they required the word "thursday" in the title of the PSR-schedule decision and "data safety" in the title of the Play Store risk, and the agent had found both under other titles). I loosened them and the numbers above use the corrected labels. One more label (the action kind of that Play Store risk) was corrected after this run and the 13/17 above does not include it.
- **The acronym score was 0% in the first run** because the agent was given the matching glossary entries in its prompt and used them without citing them. I changed the prompt so it names the company terms it relied on; it helped but is not consistent.
- **What the agent still gets wrong:** it creates a task where a person should decide (a feature the team had agreed to freeze, and a task that depends on an unexplained term "KRX"); it sometimes proposes a tentative offer ("I can pair with Sara if that helps") as a task; and it sometimes proposes extra items nobody labelled. Every proposal waits for a person's approval, so these cost a click, not a wrong task.

## Frontend

React 19 + TypeScript (strict), Vite, Tailwind 4. Code is in `frontend/src`.

- **Run panel.** Steps and Trace tabs. A timeline of the graph nodes with every tool call and result as it streams (SSE through `@microsoft/fetch-event-source`, resumed from the last event number after a dropped connection). Stop button, Retry, elapsed time, token and tool usage, an injection warning banner (a "Transcript too long" warning has its own box, not the injection label), and the minutes appearing as they are written.
- **Approval cards.** One card per planned action with the quote, reason, knowledge used, confidence breakdown and review flags. When the owner is uncertain the card shows the likely people as quick picks. Approve, edit inline or reject with a reason (which feeds the lessons). "Approve all remaining", and a confirm step for anything left undecided.
- **Loading, error and retry states.** Run load failure with Try again, lost-connection banner with Reconnect, failed run with the error and Retry, quota message when the daily limit is reached.
- **Manager and owner screens.** Navigation for owners and managers: Dashboard, Meetings, Calendar, Team, Company info, then Team Performance, My Work and Extension.
  - *Dashboard* (`/pm`): an overview only: what needs approval, recent meetings, what is due or overdue in the next 7 days, follow-ups, and the upload form (with the meeting date).
  - *Meetings* (`/meetings`): every meeting as a table with ID, title, meeting date, short summary, status, and its tasks with assignees. Search and filters by date, status and person; the Transcript button shows the transcript in place.
  - *Calendar* (`/calendar`): a month grid built by hand with meetings and task deadlines in different colours; clicking a meeting opens it.
  - *Team* (`/team`): each person's tasks grouped as waiting to accept, accepted, declined (with the reason), done and overdue.
  - *Company info* (`/knowledge`): documents (upload a file or paste text, list with status, open, edit, delete); the glossary and the lessons the agent has learned are secondary tabs. Employees see only the glossary and lessons.
- **Follow-ups inbox** on the dashboard: run the check, review drafted nudges and escalations, edit, approve or reject.
- **Demo mode.** "Explore the live demo" signs in anonymously and creates a sandbox company with sample people, tasks and transcripts. Mock mode (below) previews every screen with no backend.
- Existing app: owner / manager / employee dashboards, team performance, task workflow (accept, decline, progress), notifications, team chat, extension connect page.

Roles: a company has one or more **owners** (stored as `pm`), **managers** who each have a team, and **employees**. Roles are set only by the backend from invite codes; `firestore.rules` stops clients from writing `role`, `companyId` or `managerId`.

![Meeting detail](screenshots/meeting-detail.png)

These screenshots predate the agent UI.

## Getting started

Prerequisites: Python 3.12, Node 20+, a Firebase project (Auth with Email/Password, Google and Anonymous; Firestore), and one or more [Gemini API keys](https://aistudio.google.com/apikey).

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
Without `DATABASE_URL` the agent's memory is in-memory (fine for development).

### Frontend
```bash
cd frontend
npm install
cp .env.example .env        # Firebase web config + VITE_API_URL=http://localhost:8010
npm run dev                 # http://localhost:5174
```

### Mock mode (no backend, no Firebase)
Run the dev server, then in the browser console:
```js
localStorage.setItem('meetingos_mock', 'pm')    // or 'manager', 'employee', 'demo'
```
and reload. `/meeting/m1` plays a live run, `/meeting/m8` shows approval cards, `/meeting/m5` a failed run. Remove the key to exit. This is dev-only and not part of production builds.

### Tests
```bash
cd backend && venv/bin/python -m pytest -q       # backend: agent graph, tools, runs, MCP, demo, follow-ups, evals harness
cd frontend && npm test                          # Vitest
cd frontend && npx tsc --noEmit && npm run build
cd extension && node --test                      # caption and merge logic
```
Current counts: backend 514, frontend 93, extension 25. The backend tests need no Firebase credentials and no model: Firestore is an in-memory fake and the model is scripted. The frontend tests mock the API.

### Chrome extension
1. Open `chrome://extensions/`, enable Developer mode, Load unpacked, choose `extension/`.
2. In the extension popup press Connect account. The web app's Extension page gives it its own revocable key (owners and managers only).
3. Join a Google Meet. The extension turns on captions, captures them with speaker names, and sends the meeting to the agent when you leave.

For a production domain, add it to the `bridge.js` matches and `host_permissions` in `extension/manifest.json`, then run `npm run zip:extension` in `frontend/` to rebuild the download. Optional audio transcription uses Whisper on Groq (`GROQ_API_KEY`).

## Deployment

| Piece | Where | Notes |
|---|---|---|
| Frontend | Vercel | `frontend/vercel.json` (SPA rewrite). Set `VITE_API_URL` and the `VITE_FIREBASE_*` variables. |
| Backend | Render, **one worker** | `render.yaml` / `Procfile`. Secrets to set (`sync: false`): `GEMINI_API_KEYS`, `FIREBASE_SERVICE_ACCOUNT_KEY`, `ALLOWED_ORIGINS`, `DATABASE_URL`, `FOLLOWUP_CRON_SECRET`, optionally `GROQ_API_KEY`. Preset with defaults: `LLM_MODEL`, `LLM_MODEL_CHEAP`, `EMBEDDING_MODEL`, `RUNS_PER_USER_PER_DAY`, `CHAT_PER_USER_PER_DAY`, `DOCUMENTS_PER_COMPANY`, `DEMO_DOCUMENTS_PER_COMPANY`, `DEMO_RUNS_PER_DAY`, `DEMO_SESSIONS_PER_DAY`. Optional: the `OTEL_*` variables (commented in `render.yaml`). |
| Auth + database | Firebase | Enable the **Anonymous** sign-in provider (the demo needs it) and add the deployed domain under Authentication > Authorized domains. Deploy `firestore.rules`. |
| Agent memory | Neon Postgres | Set `DATABASE_URL`. Tables are created on first start (needs the pgvector extension). |
| Uptime | UptimeRobot | Ping `/health` so the free Render service stays awake. |
| Daily job | GitHub Actions | `.github/workflows/followups.yml` calls `POST /followups/cron` at 03:30 UTC. Add repo secrets `BACKEND_URL` and `FOLLOWUP_CRON_SECRET` (the same value as the backend's variable). |

Run exactly one backend process (the start command passes `--workers 1`; uvicorn runs without `--proxy-headers` on purpose, since that would make `request.client` the client-controlled leftmost `X-Forwarded-For` entry; the rate limiters read the rightmost entry themselves, assuming one proxy, so check the real header on Render after deploy). The run service keeps active runs in memory, the daily quota uses a process lock, and startup marks any run without a live task as failed; several workers would interfere with each other.

## Design decisions and trade-offs

- **LangGraph instead of CrewAI.** The old version ran 7 agents in two fixed crews; no agent chose what to do next. LangGraph gives a real loop with tools, checkpointing, interrupts for approval, and streaming. Cost: more code to own, and LangGraph, LangChain and the MCP SDK are newer than most training data, so the AI-written code had to be checked against installed library source.
- **2 agents and 3 single calls instead of 7 LLM calls.** Judgement-heavy work (comparing items with what the company knows) gets a tool loop; work with one right answer (dates, owner matching, confidence, quote checks) moved into tested Python. Cost: fewer "agents" to point at, and the plan quality now rests on one loop that must be evaluated (hence the evals).
- **Postgres memory instead of a custom Firestore checkpointer.** `langgraph-checkpoint-postgres` and the Postgres Store are maintained and give vector search. Cost: a second database next to Firestore, and without `DATABASE_URL` memory is volatile.
- **Exact + alias + semantic lookup instead of vector-only.** Acronyms are short and exact; a vector search can return "similar" wrong terms for "PSR". Cost: three code paths, plus alias records to keep consistent on rename.
- **Gemini key pool and model routing.** Several free-tier keys rotate on quota errors, and cheap work (lessons, minutes, follow-ups) uses the smaller model. Cost: quota handling code and one more thing to configure; keys should come from separate Google Cloud projects, since quota is per project.
- **Single-process run service.** An `asyncio` task per run, with events saved to Firestore and streamed by SSE. It avoids a queue and a worker. Cost: one worker only, and a restart interrupts running runs (they come back as failed and retryable).
- **Follow-ups sent from stored drafts when the checkpoint is gone.** The drafts are saved on the run document, so approving still works on the free tier without Postgres. Cost: that path posts through the same code but skips the graph's `send` node.
- **Company information as documents in the same Store, not a new service.** Files and pasted text are chunked and embedded into the Store the agent already uses, with the full text in Firestore. Cost: embedding a large file uses the Gemini quota (a 200,000 character document is about 235 chunks and may hit the per-minute limit on a free key, which shows as "failed" while exact-word search still works), and without `DATABASE_URL` the chunks are lost on restart.
- **Owners are matched strictly.** Only an exact full name, or a first name said on its own that exactly one member has, sets an owner; anything else is left to the manager with suggestions. Cost: more cards need a click. Meeting participants use a looser rule (a first name plus a surname initial matches when exactly one member fits), since that only decides who may see the meeting.
- **Demo sandbox per visitor with daily caps.** Reviewers can use the product without signing up, and cannot run up the Gemini bill. Cost: the 101st visitor of the day is turned away until the cap is raised, and sandboxes need the daily cleanup job.

**Security and data fixes made in the last pass.** Each has a test.
1. A task without an owner id was matched by name, so two people with the same name both counted as its owner. Now it counts only when one company member has that name.
2. A removed person could rejoin with an old invite code. Removal is now recorded, invites created before it are refused, and a new invite works. Removing a manager also deletes the invites they created.
3. The rate limits keyed on the proxy's address, so everyone shared one limit on Render. They now key on the last `X-Forwarded-For` entry, and the company create, invite and join limits key on the signed-in user.
4. The CSV export allowed formula injection. A cell starting with `=`, `+`, `-`, `@`, tab or carriage return now gets a leading `'`.
5. A task marked done could keep 50% progress. Done now sets 100; reopening a done task sets it back to 0.
6. Meeting chat and "regenerate minutes" had no cap for real users. They now have a daily cap of their own.
7. A blocking Firestore read sat inside an async route (the extension's transcribe route). It now runs in a worker thread. A scan of the other async routes and agent nodes found no other blocking call.

Also hardened in this pass: a forged Word file that unpacks to a huge size is refused while unpacking, not by trusting the zip header; and document uploads are limited by size before the body is read.

## Known limitations

- **The live Gemini path is lightly tested.** All unit tests use a scripted model. The five eval cases (above) ran end to end against the real API with tool calls, structured output and the approval step, but only a handful of runs, and the main model was often overloaded, so part of each run used the cheaper fallback model.
- **Eval labels were written by the author.** Five hand-labelled cases, two of them corrected after the first live run (see the notes under the results table). It is a smoke test of quality, not a benchmark.
- **Single worker assumed.** Several processes would break the run lock, the quota counter and the stale-run sweep.
- **In-memory memory is lost on restart** when `DATABASE_URL` is not set (knowledge, lessons, decisions, paused runs). Task data in Firestore is not affected.
- **MCP shares the extension's token.** One token per user: connecting MCP revokes the extension's token and the other way round. `/mcp` has no rate limit yet. Claude Desktop's built-in connector UI needs OAuth and is not supported; the `mcp-remote` snippet is untested.
- **Rate limits assume one proxy.** The limiters use the rightmost `X-Forwarded-For` entry (Render appends one). Behind a CDN they would become global. The real header on Render has not been checked.
- **People removed before this version have no removal record**, so an invite created earlier still works for them. Revoke old invites if that matters; there is no backfill, and tasks already done keep their old progress.
- **Similarity thresholds are untuned.** Document passages (0.55 for lookup, 0.6 for the preload into the prompt) and task meaning match (0.65) are guesses, not measured on real Gemini output.
- **A 400,000 character transcript has not been tried against real Gemini**; `LLM_TIMEOUT_SECONDS` (45) may be too short for it. Firestore's 1 MiB document limit could also be reached by a long non-Latin transcript.
- **Document limits are approximate.** The per-company cap is checked by counting, so two simultaneous uploads can pass it by one. The size limit trusts the `Content-Length` header (chunked uploads are refused). A Word file with an embedded image over 8 MB is refused.
- **MCP `propose_task`** still checks for duplicates by wording only.
- **`execute` is not atomic.** If it fails halfway and is retried, task ids are stable so tasks are not duplicated, but an update note can repeat.
- **Follow-up cron runs are company-wide**, so only an owner can approve them; managers see runs they started.
- **Minor open items:** a Stop click can race the run finishing (the API returns 409); a few frontend polish issues (listed in `docs/MORNING_HANDOFF.md`).
- Layouts of the new screens were tested in jsdom only, not reviewed in a browser yet.

## How I used AI tools

**The split.** Claude Opus acted as planner and reviewer: it read the assignment and the old codebase, wrote the plan and one brief per task, ruled on ambiguities, and checked each task's result. Claude Sonnet sub-agents implemented the tasks from those briefs, one task at a time, and reviewed each other's work on a second pass. I chose the problem and scope (LangGraph, Gemini with a key pool, OpenTelemetry, MCP, keeping the existing UI and extension, the demo mode), made the trade-offs, and do the parts that need accounts and keys: Firebase, Neon, deployment, the live runs.

**The loop.** For each task: brief, implementation with tests, a written report, a code review against the brief and the code, fixes, and a scoped re-review. Every report has a section where the implementer lists the AI-written code it had to fix. Reviews found real defects in most tasks; the biggest are below. The full list, task by task, is in [docs/AI_USAGE_LOG.md](docs/AI_USAGE_LOG.md).

**Examples of AI-written code that had to be fixed**

1. **The finalize fallback could not work with Gemini.** When the agent ran out of budget, the first version asked for the plan with `with_structured_output(ActionPlan)` over a history that contained tool calls. With Gemini's JSON-schema mode the model answers with text, and one validation error would throw the whole plan away, turning every item into an unflagged `create`. A reviewer caught it by reading how the tool-bound path and the structured path differ. Fix:

   ```python
   # before: structured output over a history that holds tool calls
   out = await _structured("main", ActionPlan, messages, config)
   plan = out["parsed"]            # None on any parse error -> plan lost

   # after: the same tool set as planner, with submit_plan forced
   ai = await _chat("main", messages, config,
                    build=lambda m: m.bind_tools(READ_TOOLS + [SUBMIT_PLAN], tool_choice="submit_plan"))
   plan = _plan_from_args(tc["args"]) ...   # fall back to JSON text, then to flagged defaults
   ```
2. **`validatedBy` stored the uploader's uid.** `execute` used the user who uploaded the meeting as the approver, so the UI showed a uid, and the audit trail named the wrong person. Fix: the approver's name travels with the resume (`Command(resume=decisions, update={"approver_uid": ..., "approver_name": ...})`), and `create_task` gets `approved_by=_approver_name(state)`. A test covers the resume update.
3. **The demo endpoint could convert a real user.** `POST /demo/session` accepted any signed-in user without a company, and the cleanup job deleted every profile in an old sandbox, so a real person who joined by invite could be turned into a demo user and later deleted. Fix: only tokens with the anonymous sign-in provider are accepted (403 otherwise), and cleanup deletes a profile only if it is flagged `isDemo`.
4. **Renaming a knowledge entry dropped its alias.** The PUT route saved the new entry while the old one still existed, so the "do not shadow a real entry" check skipped the alias for the old name, and then the old entry was deleted. Fix: a public `save_aliases` that runs after the delete; a test renames "Project Phoenix" to "Project Falcon" and still finds it by both names.
5. **Decision search returned nothing for scoped users.** The first version fetched `limit * 5` results and filtered them by what the user may see, so if other teams' decisions ranked higher the answer was empty. Fix: page through ranked results and check access lazily, with a test that puts 60 hidden decisions ahead of one visible one.
6. **A silent no-op edit.** A bulk rename used `sed -i '' 's/\bName\b/.../'`. macOS's BSD sed has no `\b`, so nothing changed and the command reported success. Found by grepping for the new name; redone with `perl`.

None of this is hidden: where the code is not verified against a live model or a browser, this README says so above.
