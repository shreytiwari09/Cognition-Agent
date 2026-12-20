# AI usage log

Raw notes for the README's "How I used AI tools" section, recorded while building. They're kept honest: each entry is a real problem in AI-written code and how it was caught.

## How the work was split
- **Planning and review:** Claude Opus 5.5 in Claude Code. It read the assignment PDF and the old codebase, wrote the plan and per-task briefs, and reviewed every task's diff before the next task started.
- **Implementation:** Claude Sonnet 5.5 sub-agents, one per task, working from written briefs. They checked library APIs against the installed package source, because LangGraph, LangChain and the MCP SDK are newer than the models' training data.
- **Me (the developer):** chose the problem, the scope and all trade-offs (LangGraph, Gemini with a key pool, OpenTelemetry, keeping the existing UI and Chrome extension, the demo mode). I review and test the result, and do the parts that need accounts and keys.

## Fixes to AI-written code

### Task 1: agent foundation
- **Dead, broken branch in the key pool** (`agent/llm.py`): the first draft of the "no API key configured" branch referenced a class that didn't exist, inside an `if False else …` expression. It would have crashed the first time someone ran without a key. Caught on re-reading; replaced with a plain runnable and covered by a test.
- **Logic didn't match the spec** (`agent/tools.py::lookup_company_knowledge`): the first draft searched learned lessons even after an exact glossary hit, adding noise to the agent's context and contradicting "only if there's no exact hit". Fixed before the first test run.
- **Wrong test expectations:** three first-draft assertions assumed similarity scores the hashing embedder can't produce (for example, asserting cosine > 0.9 when the real value is 2/√6 ≈ 0.816). The tests caught them; the test data was corrected, not the code.

### Task F1: JavaScript → TypeScript migration
- **A silent no-op edit:** a bulk rename used `sed -i '' 's/\bName\b/…/'`. macOS's BSD sed has no `\b`, so it changed nothing and reported success. Caught by grepping for the new name; redone with `perl`.
- **Type inference that didn't fit the component:** the generic `Segmented` control inferred `T = string` from literal options, so passing a typed state setter failed in 5 places. Fixed with explicit generics and `as const`, with no runtime change.
- **Real bugs that strict mode surfaced:** date arithmetic like `date - today` and `Number.isNaN(date)` on `Date` objects (works in JS by coercion, rejected by TS) was rewritten with `.getTime()`. A `StatCard` tone type missed the `'info'` value that `rateTone()` returns for an empty rate.

### Task 1: review findings (fix rounds 1 and 2)
- **Postgres could be skipped at startup** (`agent/memory.py`, review, important). The memory getters created in-memory singletons on first use, and `init_memory` returned early when a singleton existed, so anything that touched memory before startup left the app on the in-memory store even with `DATABASE_URL` set. Fixed with an `_initialized` flag that only `init_memory` sets, so it replaces the lazy instances, plus a warning when a getter creates an in-memory store while `DATABASE_URL` is set. Tests patch the Postgres constructors; a real database has not been exercised.
- **`update_task` was not the same as the reassign route it mirrors.** An owner change did not set `assigned_to`, reset acceptance, clear the decline reason or add the new owner to the meeting's `memberUids`. That was fixed in round 1; round 2 then fixed that `memberUids` targeted the wrong meeting (it must be the task's source meeting), that the `if new_owner` guard skipped un-assigning, and a missing company check. Found by comparing with `routes/tasks.py`.

### Task 2: meeting graph and guardrails
- **The `finalize` fallback could not work with Gemini** (`agent/graph.py`). When the agent ran out of budget, the first version asked for the plan with `with_structured_output(ActionPlan)` over a history that held tool calls. With Gemini's JSON-schema mode the model answers with text, and a single validation error would throw the plan away, so every item became an unflagged `create`. The test fake could not show this because it did not imitate that mode. A reviewer caught it. Fixed by calling the same tool-bound runnable as `planner` with `tool_choice="submit_plan"`, then a JSON-text fallback, then flagged defaults. The fake gained a `ParseFailure` that returns JSON-ish text with no tool calls, like Gemini does.
- **Two items with the same title overwrote each other.** Task ids come from a hash of the title, so a second approved task with the same title silently replaced the first (found in review). Fixed with `_unique_title` (`Title (2)`), a warning event, and a test. My first fix did not strip the title, so a trailing space produced a double space and the collision was missed; the collision test showed it.
- **`learn` hid a parse failure.** If the lessons did not parse, the node reported "Learned 0 lessons". Now it raises into the handler and the user sees "Could not learn from the corrections this time."
- **Roster and participant names were not treated as untrusted**, so an instruction hidden in a name would have been read as part of the prompt. Wrapped with `wrap_untrusted("roster", ...)`.
- **Weak tests that could not fail:** `... or state["preloaded_knowledge"] == ""` and an `or len(structured) == 2` escape hatch. Replaced with exact assertions. A `.replace('entrys', 'entries')` pluralisation hack and `checkpointer or get_checkpointer()` (wrong for a falsy-but-valid object) were fixed on re-read.

### Task 3: wiring the agent into the app
- **`validatedBy` stored the uploader's uid.** `execute` used `state.user_uid`, so the UI showed a uid and the audit trail named the wrong person. Review caught it. Fixed by carrying the approver through `Command(resume=decisions, update={"approver_uid": ..., "approver_name": ...})` and storing `approved_by=_approver_name(state)`. Tests cover the real route and the no-approver fallback.
- **No test proved that retry skips extraction.** A late failure (in `score`) followed by Retry must not call the model for extraction again. Added a test that asserts the extract and planner call counts stay at 1 (review).
- **Deterministic coverage was lost in the move.** Deleting `crew/` removed the tests for the owner-point matrix, the overloaded-owner finding and the default risk severity. Restored as `tests/test_deterministic.py` (review).
- **Cancel raced the final write.** A cancel that arrived while the closing write was in flight could skip the publish or be reported as success. Fixed with one shielded write-and-publish future and a re-read of the status; a test blocks the write in a thread and checks that exactly one outcome is recorded (confirmed to fail when the fix is removed).
- **A stream branch that could never return data.** The first draft drained the queue with `asyncio.wait_for(queue.get(), timeout=0)`. Reading the asyncio source showed a zero timeout cancels the inner task, so queued items would be lost. Replaced with an `is_active` check and `get_nowait()`; found before any test ran.
- **A warning I reported as clean.** My "12 stable runs" claim only counted passes. A `PytestUnhandledThreadExceptionWarning` came from a test's `threading.Timer` still posting when the app shut down. Fixed by joining the timer; the first report's "no warnings" claim was not true and the fix round says so.
- Smaller: `RESTART_MESSAGE if False else ...` leftover expressions, a nested-flag retry flow rewritten as `_prepare()`, and a `sed -i` that failed on macOS (BSD sed needs an argument).

### Task 4: OpenTelemetry
- **Spans would have leaked raw exception text.** OpenTelemetry's default `start_as_current_span` records the exception message on the span. Reading the installed source showed the flags `record_exception=False, set_status_on_exception=False`; errors are now recorded by our code after `scrub_secrets` and truncation. A test locks it in.
- **The transcript would have been on a span.** My first plan was to record every tool argument. Injected state (transcript, roster, store) arrives as keyword arguments too. Replaced with a filter over the schema's non-injected fields (found by checking `InjectedState` / `InjectedStore` in the field metadata); a test asserts the recorded args exactly.
- **Instrumenting one helper would have missed three LLM call sites.** The brief said "one helper", but the code had that helper plus three direct `ainvoke` calls (planner, finalize, summarize). Added `_chat` and routed all four through it.
- Test scaffolding: an abandoned junk test and an inline `__import__` shortcut were removed; the trace-route test first returned zero spans because `routes.runs` imports `db` itself and the fixture did not patch it (the product code was right).

### Task 5: knowledge and lessons API
- **Renaming an entry dropped the old name's alias** (review, important). The route saved the new entry while the old one still existed, so the "never shadow a real entry" check skipped the alias, then the old entry was deleted. Fixed with a public `actions.save_aliases` that runs after the delete; the test renames "Project Phoenix" to "Project Falcon" and looks it up by both names.
- **The list would have been cut by alias records.** Alias pointer records share the namespace and count against `limit` (default 10). The first draft called `asearch(ns, limit=500)` once; checking the installed store led to a paged helper and a test with 130 entries plus 130 aliases.
- **Wrong Firestore API for the fake.** `collection(...).add(...)` does not exist in the project's test fake; switched to `document(uuid).set(...)`. A second `aput` just to keep `created_at` was folded into one write.

### Task 6: MCP server
- **A library that moved.** The draft used `mcp.server.fastmcp.FastMCP`, which MCP SDK 2.x removed (it is `MCPServer` now), and the error semantics differ: a non-`ToolError` exception shows the client only "Error executing tool". Found by reading the installed package; the wrapper turns every failure into a scrubbed `ToolError`.
- **Stateful sessions would have served user A's identity to user B.** Reading the SDK showed the server task keeps the first request's contextvars. Switched to stateless mode so each request resolves its own user.
- **Scoped decision search returned nothing** (review, important). The first filter post-filtered `limit * 5` hits, so if other teams' decisions ranked above the visible ones the answer was empty. Replaced with paging plus lazy per-meeting access checks and a test with 60 hidden decisions ahead of one visible one.
- **`propose_task` let a manager attach a task to a meeting they only attended.** Now requires full view of the meeting. Whitespace-only titles were accepted; fixed with pydantic string constraints. A scrubbed exception string was still reaching clients, since scrubbing is pattern-based; clients now get a generic message and the detail goes to the log.
- The first version checked whether the gateway was running before authenticating, so unauthenticated requests got 503 instead of 401, and a bare token without "Bearer" was accepted through the shared resolver; both fixed and tested. A tautological assertion (`saved | {...} == saved | {...}`) was removed.

### Task 7: demo sandbox
- **A real user could be converted into a demo user** (review, important). `POST /demo/session` accepted any signed-in user without a company, and cleanup deleted every profile in an old sandbox. A real person who joined through an invite would have been deleted. Fixed: only tokens whose sign-in provider is `anonymous` are accepted (403 otherwise), and cleanup deletes a profile only when it is flagged `isDemo`; others just lose their company fields. Tested with Google, password and provider-less tokens.
- **The abuse limit was spoofable and the whole demo shared one bucket.** The first limiter used `get_remote_address`, which behind Render is the proxy's address (one global limit); the first fix keyed on the first `X-Forwarded-For` entry, which a client can forge. Now it uses the rightmost entry (the one Render appends), plus a global `DEMO_SESSIONS_PER_DAY` cap.
- **Retry bypassed the demo's daily run cap.** Retry started a new run without consuming quota. Now it consumes quota for demo users and refunds it if the retry cannot start.
- **Cleanup called `col.document()` on a filtered query**, which has no such method (found before running), and deleted document by document with no limits. Now batched (450 per commit), capped at 50 companies and 120 s per call.
- Test mistakes: the first agent-run test counted 13 tasks (12 is right), and the failed-setup test assumed the counter document would vanish.

### Task 8: follow-up agent
- **A lost checkpoint blocked the whole company** (review, important). A run waiting for approval depended on the in-memory checkpoint, which a restart wipes; approving then failed, and the stale `awaiting_approval` run blocked every new check. Fixed by storing the drafts on the run document and sending from them when the graph is no longer paused (same posting code), plus a 3-day expiry.
- **A manager was blocked by a run they could not see.** The 409 now says who started it, and `GET /followups` returns stubs of other people's open runs.
- **Exception handling that hid real failures.** The first routes caught bare `RuntimeError` for two different meanings (not ready, run failed), which would have mapped unrelated errors to the wrong status. Replaced with `NotReady` and `RunFailed`. The cron's per-company `except Exception` would have swallowed `NotReady` and returned 200 with `started: 0`.
- **A LangGraph input-schema trap, avoided.** `instrumented` copies the wrapped function's annotations; annotating follow-up nodes with `MeetingState` would have added all of the meeting graph's channels to the new graph.
- **Two agents edited the same fake at once.** Both added a `Batch` class to `tests/fake_firestore.py`; the later one silently replaced the first and broke the demo cleanup test. Kept one. Also: my first send-time cooldown check would have made every re-approval skip the messages it had already posted; the "already posted" check now comes first. A leftover `... in (405, 404) or True` assertion was removed.

### Task 9: evals harness
- **An unused parameter** (`expected_text`) left over from a more generic matcher draft; removed with its call sites.
- **A test that could not fail:** `assert all(... or True ...)` over the demo transcripts. Replaced with a real check that every acronym a case expects resolves to a meaning in the demo knowledge.
- **A `sed -i` on macOS again** failed to patch the README; redone with a small Python edit.
- **A claim I could not prove:** the report says 10 failures appeared once in a full run (demo cleanup and follow-up tests that use threads and timed waits) and 7 later runs passed. The cause was not found; it is listed as a flaky-under-load suspicion, not as fixed.

### Task F2a: agent-run UI
- **Every warning was labelled "possible prompt injection"** (review, important). The panel put all `warning` events under the injection headline. The reducer now files a warning under the injection banner only if it arrives while the `guard` node runs; others go into a neutral "The agent noted" box.
- **A failed run fetch caused an endless spinner and a frozen "Running..."** (review, important). Load errors are now stored and shown with Try again; a failed refresh after a stream closes is treated as "not at rest" and reconnects.
- **Status from events was the wrong design.** I planned to set the status from `awaiting_approval` and `done` events, then saw that replaying stored events after a page reload during `executing` would flip the status back. Redesigned so only `GET /runs/{id}` sets status and events only trigger a refresh.
- **StrictMode bug in the hook.** Setting the "already replayed" flag when the stream starts would skip the replay when React runs the effect twice. Moved to the stream's normal close. A reset-on-id-change effect raced the initial load and was removed.
- **A UI wart found by a jsdom smoke run:** the Retry button read "Retrying..." while the run was only being stopped, and clicking it while disabled did nothing. The label is fixed and the test waits for the button to be enabled.

### Task F2b: knowledge, follow-ups, demo entry
- **A dead profile could be kept after sign-in** (review, important). The `AuthContext` race guard for anonymous users kept the previous profile even when it was only cached from an earlier session, so a visitor with a stale profile could stay on a dashboard that no longer matched a real workspace. Now the profile is kept only when `refreshProfile` loaded it in this session; two tests, each checked by mutating the guard both ways.
- **A race in the demo flow, caught by reading:** `onAuthStateChanged` fetches the profile at anonymous sign-in and could resolve after `refreshProfile`, overwriting the new profile with `null` and bouncing the visitor to `/login`.
- **"Wait" follow-up drafts were shown as postable** (review). A run where every draft was `wait` could not be closed, leaving the run in `awaiting_approval` with the run button disabled. Wait drafts are now information-only, and an all-wait run shows "Dismiss".
- **A bulk-import result vanished when the reload failed.** The Retry button set `loading`, which unmounted the whole panel. Retry now only reloads.
- **The mock returned its own mutable array**, so after a bulk paste React saw the same reference and showed no new rows. Found by a jsdom walkthrough; the mock returns copies.
- Small: a handler named `useSample` would have tripped the hooks lint rule (renamed `pickSample`); the first AuthContext test assigned to a variable during render and failed the React compiler lint; a `sed -i` failed on macOS again.

### Task F1: review finding
- **Server error text disappeared in mock mode.** `errors.ts` read `response` only from errors that pass axios' `isAxiosError()`, but the dev mock adapter rejects with plain `Error` objects carrying a `response`, so a bad invite code showed a generic message. Found in review; fixed by duck-typing `response` with `unknown` narrowing.

### Cleanup wave (the deferred minor items)
- **A test that patched `asyncio.wait` globally broke other code.** To prove that a stop which does not finish in time answers 409, the first test replaced `asyncio.wait` with a fake that took only `(tasks, timeout)`. Other code on the same loop calls it with `return_when=...` and the test failed intermittently. Replaced with a module constant (`CANCEL_WAIT_SECONDS`) that the test sets to 0.
- **`monkeypatch.undo()` in the middle of a test undid the shared fixture too.** I restored `asyncio.wait` with `undo()`, which also removed the `db` patches the `env` fixture had made, so the meeting never left `processing`. The fix was to restore only the one attribute.
- **A sort key that would have mis-ordered old spans.** My first trace sort was `(start_ns or 0, start)`: summaries saved before `start_ns` existed would all sort ahead of new ones. Changed to `(start, start_ns)`, since the ISO string already orders by microsecond and `start_ns` only breaks ties.
- **A "Retry" that replaced the error with the wrong empty state.** The first Knowledge page change cleared the error when a retry began, so while it ran the page showed "No company terms yet" (the list was empty only because it had not loaded). A test for the pending Retry caught it. The error now stays until the new answer arrives, and the empty state waits for a first successful load.
- **`sed -i` on macOS again** (no backup suffix) failed twice in this wave; the edits were redone with small Python scripts.
- **A `scrub_secrets` pattern had to keep an existing test passing.** Narrowing the URL rule to "an `@` before the first `/`" would have stopped hiding `postgres://user:pa/ss@db/app` (a password containing `/`), which an existing test requires. The final pattern has a second branch for `user:password/with/slash@host` that skips a plain port (`host:8080/@x`).

### Gaps pass: seven fixes and the deferred feature list
Three implementers worked in turn (backend fixes, backend features, frontend), each writing a report with its own mistakes, and a reviewer read the backend features afterwards.

**Backend fixes (worker A)**
- **A test used a module it never imported** (`prompts` in a new minutes test). The first run failed with a name error; the import was added.
- **The stricter owner match also cut meeting participants.** Making name matching strict for G1 meant a participant typed as "Priya S." was no longer added to the meeting's members. The implementer reported it as a concern; it was fixed later by a separate `resolve_participant` (see the review below).
- **Five existing tests had to change because behaviour changed**, not because they were wrong: the two quota pool tests, three quota-failure tests that now also have to fail the cheap model, and the client-IP test. Listed in the report so the change is not hidden.
- **A claim left open:** a 400,000 character transcript was never sent to real Gemini, so whether `LLM_TIMEOUT_SECONDS=45` is enough is not known.

**Backend features (worker B)**
- **A new required argument broke three tests.** `search_open_tasks` first required a store argument; the existing tool tests did not pass one. The argument became optional (wording only without a store).
- **Identical chunks crashed indexing.** LangGraph's in-memory store raises when one batch holds two equal texts, which a document with a repeated paragraph produces. `memory.put_texts` now keeps equal texts in separate batches.
- **A scratch copy of `backend/` held secrets.** To snapshot the code the implementer copied `backend/` into the scratchpad, which briefly included `.env` and the service account file. They were deleted at once without being read or printed, and the copy was removed later. Noted here because it is the kind of slip the rules are written to prevent.
- **Someone else was editing the same files** (meeting-chat history in `routes/meetings.py`, `tests/test_runs.py`, docs). The implementer left those edits alone and ran the full suite with them in; the report says so.

**Review of the documents feature (found by a reviewer, fixed in a fix round)**
- **A forged Word file could use all the memory** (important). The first size check read the sizes written in the .docx zip header, which the sender controls, so a file under 1 MB zipped could unpack to 120 MB. Fixed by unpacking each part and stopping one byte past the cap (8 MB a part, 16 MB in all, 200 parts), plus a 300-page cap on PDFs. The test builds that file and checks it is refused in under 5 seconds and under 16 MB of peak memory.
- **The upload was read before it was refused** (important). A 5 MB limit that is checked after the body is read still lets someone send a huge body. A small ASGI layer (`body_limit.py`) now answers 411 without a Content-Length and 413 above 6 MB before reading, only on the two document paths.
- **No cap on documents, so a demo visitor could spend the embedding quota.** Added a per-person limit of 10 adds or edits an hour and a per-company cap (30, or 5 in a demo workspace).
- **Smaller review findings:** removing a manager left their invites usable (now deleted); the guard preloaded weakly related passages into every prompt (now only passages scoring at least 0.6); strict participant matching dropped "Priya S." (new `resolve_participant`); the document list read the full text of every file (now `select` without text); blank chat turns used up slots in the last-6 history (now dropped first).

**Frontend (worker C)**
- **A type clash in the mock data** between the list rows' `tasks` and the meeting detail's `tasks`.
- **Two lint errors** introduced by the new screens (an unused variable, and a state update inside an effect), fixed before the report so the baseline of 3 errors did not grow.
- **Approve after an edit did not keep the edit**, which mattered once owners could be picked from suggestions. The report says Approve now keeps the edit and Undo clears it.
- **Not checked:** nothing was looked at in a real browser, and the screens were built before the backend was finished, so the response shapes were checked against it afterwards (a CRLF line-ending difference in pasted text was flagged for the backend in advance).

