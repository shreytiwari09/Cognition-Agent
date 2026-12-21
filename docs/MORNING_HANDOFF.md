# Morning handoff

For Shrey. Plain and short. Everything below was checked against the code on the day it was written.

## What was built overnight

| Task | What |
|---|---|
| T1 | Agent foundation: deterministic rules moved out of CrewAI, Pydantic schemas, Gemini key pool, memory (Store + checkpointer), 7 read tools, write actions |
| T2 | Meeting graph (guard, extract, planner with tools, finalize, score, approval, execute, learn, summarize) and guardrails |
| T3 | Run service, `/runs/*` routes with SSE, stop/retry/approve, daily quota; `crew/` deleted; requirements trimmed |
| T4 | OpenTelemetry spans, Firestore trace, `/runs/{id}/trace`, Jaeger compose file |
| T5 | Company knowledge and lessons API |
| T6 | MCP server at `/mcp` with 6 tools and `docs/MCP.md` |
| T7 | Demo sandbox: anonymous sign-in, seeded company, samples, abuse limits, cleanup |
| T8 | Follow-up agent, `/followups/*`, daily cron workflow |
| T9 | Evals harness with 5 labelled cases and a dry run |
| T10 | README, AI usage log, project context, this file |
| F1 | Frontend converted from JavaScript to TypeScript |
| F2a | Agent UI: run panel, approval cards, trace tab, mock data |
| F2b | Knowledge page, follow-ups inbox, demo button and banner, quota line, new meeting statuses |
| Gaps | Seven security and data fixes (name-only owners, removed people rejoining, shared rate limit, CSV formulas, done tasks at 50%, chat cap, a blocking call in an async route) |
| Features | Company information as documents, Meetings, Calendar and Team screens, meeting date, owner suggestions, task search by meaning, 400,000 character transcripts, cheaper model when the main one is out of quota, minutes without invented next steps |

### Test status (run when this file was written)

| Check | Result |
|---|---|
| `cd backend && venv/bin/python -m pytest -q` | 523 passed (also with `-W error`) |
| `cd frontend && npx vitest run` (same as `npm test`) | 113 tests passed |
| `cd frontend && npx tsc --noEmit` | exit 0, no output |
| `cd frontend && npm run build` | passed (only the existing "chunk larger than 500 kB" notice) |
| `cd extension && node --test` | 25 passed, 0 failed |
| `cd frontend && npm run lint` | 3 errors, 7 warnings, the same as the baseline before any of this work |

Not tested: anything that needs a real Gemini key, a real Postgres, a real Firebase project, or a browser. All agent tests use a scripted model.

## Nothing is committed

The repo has one commit (the starting point). All the work is in the working tree, on `main`.

Review and push, on a branch:

```bash
cd /Volumes/SSD-MAC/Projects/Nebula9.ai/Cognition-Agent
git checkout -b agent-rebuild
git status                                   # new and deleted files; backend/crew/ is deleted on purpose
git diff --stat                              # changed tracked files
git add -A && git status                     # check no .env or firebase-service-account.json is listed
git commit -m "Rebuild the meeting pipeline as a LangGraph agent"
git push -u origin agent-rebuild
```

`.superpowers/` holds the per-task reports and diffs. It is already git-ignored by its own nested `.gitignore`, so `git add -A` skips it. `backend/.env` and the Firebase service account are git-ignored too.

## What needs you, in order

- [ ] **Gemini keys.** Create keys in separate Google Cloud projects (quota is per project), and set `GEMINI_API_KEYS=key1,key2` in `backend/.env`.
- [ ] **Decide on Neon.** If yes, create a project, copy the connection string into `DATABASE_URL`. Without it agent memory is in-memory and resets on every restart. The Postgres path has only been tested with patched constructors.
- [ ] **Run the agent locally on the demo samples.** Start the backend and frontend, click Explore the live demo (needs Anonymous sign-in, below), upload each sample, and watch the run. This is the first time the real Gemini API sees the graph. Things most likely to need a fix: tool binding with the nested `submit_plan` schema, the `finalize` fallback, parallel tool calls, and tool-call ids.
- [ ] **Run the evals and paste the results into the README.** `cd backend && venv/bin/python -m evals.run_evals`. Fill the "Results of the live run" table. Run it twice; live runs are noisy. Check the labels in `backend/evals/cases/` against what the model actually did (the first-draft labels were written blind).
- [ ] **Look at the new screens.** Mock mode first: `localStorage.setItem('meetingos_mock','pm')`, then `/meeting/m1`, `/meeting/m8`, `/meeting/m5`, `/knowledge` (Documents tab), `/pm`, `/meetings`, `/calendar`, `/team`. Then `'demo'`. No one has seen these in a browser yet, only in jsdom. Sticky approval footer and the Trace tab are the likeliest layout problems.
- [ ] **Firebase.** Authentication > Sign-in method: enable **Anonymous**. Add the deploy domain under Authorized domains. Deploy `firestore.rules` if they changed (`firebase deploy --only firestore:rules`).
- [ ] **Deploy.** Vercel for the frontend (`VITE_API_URL`, `VITE_FIREBASE_*`). Render for the backend, **one worker** (do not scale out). Optional env vars with defaults (already in `render.yaml` and `backend/.env.example`): `DOCUMENTS_PER_COMPANY` (30), `DEMO_DOCUMENTS_PER_COMPANY` (5), `CHAT_PER_USER_PER_DAY` (50). In the Render dashboard set `GEMINI_API_KEYS`, `DATABASE_URL`, `FOLLOWUP_CRON_SECRET`, `FIREBASE_SERVICE_ACCOUNT_KEY`, `ALLOWED_ORIGINS`, optionally `GROQ_API_KEY`. `render.yaml` now lists every variable the code reads (secrets are `sync: false`: fill them in the dashboard) and starts one worker without `--proxy-headers` on purpose (the rate limiters read the rightmost `X-Forwarded-For` entry themselves). Add an UptimeRobot monitor on `/health`.
- [ ] **GitHub secrets.** `BACKEND_URL` (no trailing slash) and `FOLLOWUP_CRON_SECRET` (the same long random value as on Render). Run the "Daily follow-ups" workflow once by hand (workflow_dispatch) to check them.
- [ ] **Extension.** Add the production domain to the `bridge.js` matches (and `host_permissions` if the backend URL changed) in `extension/manifest.json`, then `cd frontend && npm run zip:extension` to rebuild the download.
- [ ] **Test sign-in on the live domain:** Google, email and password, and Explore the live demo.
- [ ] **Check the real `X-Forwarded-For` on Render.** Every rate limiter takes the rightmost entry and assumes exactly one proxy. If you add a CDN in front, they become global limits.
- [ ] **Try a very long transcript and a real document upload against real Gemini.** A 400,000 character transcript may need a longer `LLM_TIMEOUT_SECONDS` than 45; a 200,000 character document may hit the embedding per-minute limit and show "failed".
- [ ] **Make the repo public** (check no keys in history first), and fill the two placeholders in the README: the live URL and the demo video link.
- [ ] **Record the video** (script below).

## Demo video script (2 to 5 minutes)

1. Landing page, click **Explore the live demo**. Show the seeded company and the banner.
2. Upload panel: pick a sample transcript (the weekly sync has the acronyms BMS, PSR, DoD).
3. Watch the run panel: the guard step, extraction, then the tool calls streaming in. Point out the lookups for "BMS" and "PSR", the open-task search, and the deadline resolution.
4. Click **Stop**, then **Retry** to show it resumes from the checkpoint rather than starting over.
5. Approval cards: show an `update` (a moved deadline on an existing task), a `skip` (duplicate), and a `clarify` (missing owner or unverified quote). Edit one owner, reject one with a reason, approve the rest, submit.
6. Tasks appear; the minutes stream in. Open the next run or the Knowledge page and show the **lesson learned** from the edit.
7. **Trace** tab: nodes, LLM calls, tool calls, token counts, key index. Mention the optional Jaeger export.
8. **Knowledge** page: the glossary and the learned lessons.
9. Dashboard **Follow-ups**: run the check, review a drafted nudge, approve.
10. **MCP**: in Claude Code, connect with the token from the Extension page and ask "what is overdue on my team?" or "what does BMS mean?".

## Known small issues left for later

Fixed in the gaps pass and no longer listed: the seven gaps above (name-only owners, removed people rejoining with an old invite, the shared rate limit, CSV formulas, a done task at 50%, no chat cap, the blocking call in the transcribe route) and the deferred changes 1 to 9, 11 and 12 from `docs/CHANGES_TODO.md`. Fixed in the final wave and the cleanup wave, and no longer listed: the Trace tab keys, the stale "7 agents" copy (and the loose "AI agents" wording in the app and the extension), ISO deadlines in the planner prompt, team scoping of agent updates, the demo cap on chat, summary and follow-up checks, `TypeError` in the plan parsers, scheduling errors in `start_meeting`, log scrubbing (a URL path or query with an `@` is no longer hidden), embedding key failover (a network error now retries once and raises instead of writing a hashing vector), the follow-ups UI gaps, the Stop 409, retry reporting `executing`, cancel reporting a run that did not stop in time, the OTel test hygiene and span ordering, interrupts no longer recorded as error spans, the knowledge `truncated` flag and log write, the MCP workload, Bearer and span fixes, the demo slot date and release, the follow-up expiry, notes and starter lookups, the eval matcher and its dependency on the tests package, the Knowledge page reload and load states, the sample picker confirm, and the demo start for a signed-in real user.

**From the last review (not fixed)**
- Invites of people removed before this version was deployed still work for them (no removal record exists). Revoke old invites if it matters.
- The similarity thresholds are untuned guesses: document lookup 0.55, document preload into the prompt 0.6, task meaning match 0.65.
- `X-Forwarded-For` on Render has not been checked; the limiters assume one proxy.
- No browser test exists: the new screens (Dashboard, Meetings, Calendar, Team, Company info) have only been run in jsdom and mock mode.
- MCP `propose_task` finds duplicates by wording only.
- The per-company document cap can be passed by one when two uploads arrive at once; the upload size check trusts `Content-Length`; a Word file with an embedded image over 8 MB is refused.
- Tasks already marked done keep their old progress (no backfill).

**Backend runs and API**
- `execute` is not atomic: a retry after a partial failure repeats an `update_task` note. Lessons can be duplicated if the process dies inside `learn`.
- Failed or fallback LLM calls are not counted in `usage`.

**Observability**
- Follow-up runs have no root span stored in Firestore (node, LLM and tool spans only go to the exporter).

**Knowledge and MCP**
- An explicit POST or bulk term can overwrite another entry's alias record.
- MCP: no rate limit on `/mcp`; a separate MCP token type is a follow-up.

**Demo**
- Soft caps are per instance; 409 and 500 responses count against the limiter; Postgres checkpoints of deleted sandboxes are not purged; Firebase anonymous accounts are not deleted.
- The seeded Q3 review text carries a long date with its ISO form ("Tuesday, March 4, 2026 (2026-03-04)") because the agent has to turn it into a deadline; the app itself shows short dates ("Mar 4").

**Follow-ups**
- Rejected and `wait` drafts are re-drafted every day; legacy tasks without `teamManagerId` in manager runs.

**Frontend**
- The run edit form cannot clear an owner or deadline.
- `types.ts`: `Notification.at` should be `string | null`; `eslint.config.js` is not itself linted; `package-lock` churn from `@types/node`.
- The 3 lint errors of the baseline remain: two `react-refresh/only-export-components` (the hooks `useAuth` and `useToast` live next to their providers; moving them touches every import) and one `set-state-in-effect` in `CompanyChat` (clearing the unread count).

## Google sign-in on the live site (Safari and other browsers that block third-party storage)
Safari and some Chrome settings block the cookies Firebase's Google pop-up uses when the sign-in address (`...firebaseapp.com`) differs from the site's own address. To avoid that:
1. In Vercel, set `VITE_FIREBASE_AUTH_DOMAIN` to your site's own domain (for example `your-app.vercel.app`, no `https://`). `frontend/vercel.json` already forwards `/__/auth/*` to Firebase.
2. Firebase console, Authentication, Settings, Authorized domains: add that domain.
3. Google Cloud console (same project), APIs & Services, Credentials, the "Web client (auto created by Google Service)": add `https://your-app.vercel.app/__/auth/handler` under Authorized redirect URIs (and the domain under Authorized JavaScript origins).
4. Redeploy and test Google sign-in in Safari and Chrome. Email sign-in and "Explore the live demo" do not depend on this.
