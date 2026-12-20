# Interview notes

## 30-second answer
"MeetingOS turns a meeting transcript into tracked work. A LangGraph agent reads the transcript, looks up company knowledge and the team's existing tasks with tools, proposes create / update / skip / clarify actions, and waits for a human to approve. Nothing is written before that."

## What was there before, and why I changed it
A fixed CrewAI chain of 7 LLM calls with no tools. It could not check anything: it created duplicate tasks and did not know company shorthand. A fixed chain is a pipeline, not an agent.

## What happens in one run
| Step | What it does | LLM? |
|---|---|---|
| guard | length limit (400,000 characters, with a warning if it cuts), prompt-injection check, loads roster, relevant memory and matching passages from company documents | no |
| extract | pulls tasks, decisions, risks, each with a quote; retries if over 30% of quotes are not in the transcript | yes |
| planner ⇄ tools | the model picks tools, reads results, decides per item; at most 6 rounds / 15 tool calls | yes |
| score | resolves dates and owners in Python, gives a 0-100 confidence | no |
| approval | graph pauses (`interrupt`) until a person approves, edits or rejects | no |
| execute | writes only what was approved | no |
| learn | turns the person's edits into lessons for next time | yes |
| summarize | streams the minutes | yes |

Code: `backend/agent/graph.py`.

## The 7 tools (all read-only)
`lookup_company_knowledge`, `search_past_decisions`, `search_open_tasks`, `search_roster`, `get_member_workload`, `resolve_deadline`, `verify_quote`.
Company ID is injected by the server, so the model cannot ask for another company's data.

## Points you must be able to explain
- **Why LangGraph:** I needed a loop with tool calls, a pause for approval that survives a restart, and streaming. It gives all three.
- **What makes it an agent:** the model decides which tools to call, in what order, and when it has enough.
- **Short-term memory:** the checkpointer saves the graph state per run. Used for the approval pause, Stop and Retry.
- **Long-term memory:** the Store keeps knowledge, lessons and past decisions across meetings.
- **Is it RAG?** Yes, a small one: exact and alias lookup first, then vector search (Neon + pgvector). It is a tool the agent chooses to call.
- **Company documents:** a manager uploads a PDF, Word, text or Markdown file, or pastes text. It is split into chunks of about 1,000 characters and embedded. The guard step adds the best matching passages to the prompt, and the lookup tool searches by exact words as well as meaning, so a code like "BMS" is found inside a long file. The agent names the file it used. The thresholds (0.55 lookup, 0.6 preload) are guesses, not tuned.
- **Owner suggestions:** an owner is set only for an exact full name or a lone first name. "Arjun Kumar" is not given to Arjun Mehta; the card is flagged and shows the likely people as quick picks.
- **Task search by meaning:** `search_open_tasks` matches wording and meaning (task embeddings are cached), so "Users can't sign in" finds "Fix the login bug". If embedding fails it falls back to wording.
- **Manager screens:** Dashboard (overview), Meetings (table with summary, tasks and in-place transcript), Calendar (meetings and deadlines), Team (tasks per person by accepted, declined, done, overdue), Company info (documents). The upload form has a meeting date so spoken deadlines are resolved from the right day.
- **Why exact match before vectors:** an acronym like BMS has one right answer; similarity search can miss it.
- **Guardrails:** transcript is wrapped as data, quotes must exist, owners must be on the roster, the model has no write tool at all. So an injected "delete all tasks" has nothing to call.
- **Why Python does dates and scores:** they have one right answer and can be unit tested.
- **Confidence:** 25 points each for clarity, owner, deadline, evidence. It is a rule, not the model's opinion.
- **Databases:** Firestore holds the product data and sign-in is Firebase Auth. Neon holds only the agent's memory.
- **Failure handling:** two API keys rotate on quota errors; if the main model is overloaded, times out, or is out of quota on every key, the cheaper model takes over; Retry resumes from the last saved step.
- **MCP:** `/mcp` lets Claude Desktop or Cursor use the same lookups; `propose_task` only creates a pending task.
- **Observability:** OpenTelemetry spans for each run, step, model call and tool call, with tokens and latency.
- **Streaming:** server-sent events from the backend; Stop cancels the run on the server.
- **Second agent:** follow-ups. Finds overdue tasks, drafts nudges, waits for approval, never nudges twice within 7 days.

## Trade-offs to admit
- One reasoning agent instead of many: fewer calls and easier to debug, but one prompt does more.
- The run service assumes one server process.
- Free-tier Render sleeps; a ping service keeps it awake.
- Evals are 5 hand-labelled meetings, run once each. That is a smoke test, not a benchmark.
- On the first live run the acronym lookup score was weak (1 of 4).
- The similarity thresholds for documents and task search are untuned, the rate limits assume one proxy, nothing has been run in a real browser, and a 400,000 character transcript has not been tried on real Gemini.

## Problems we actually hit (good interview stories)
1. The fallback that forced the agent to submit its plan could not work with Gemini's structured output, so the plan was silently lost. Fixed by forcing the `submit_plan` tool call.
2. A real email user could have been turned into a demo user and later deleted by the demo cleanup. Fixed by allowing only anonymous sign-ins.
3. A rate limit trusted a header the client can fake. Later we found a second problem with the same limiter: it keyed on the proxy's address, so on Render every visitor shared one limit. Now it uses the last `X-Forwarded-For` entry (the one the proxy adds), and the invite and join limits count per signed-in user.
4. On the first live run the main model returned 503 and 504 errors; added timeouts and fallback to the cheaper model.
5. A forged Word file. A .docx is a zip, and the first check trusted the sizes in the zip header, which an attacker controls. A file under 1 MB zipped could unpack to 120 MB. Review caught it; the reader now unpacks each part and stops one byte past the cap. A test builds that file and checks it is refused in seconds with little memory.
6. A removed person could rejoin with an old invite code, and two people with the same name both counted as the owner of an old task. Both were found by walking through the code and are fixed with removal records and unique-name matching.

## If they ask about AI tools
Be direct: you used Claude Code to plan, write and review. You chose the problem, the scope and the trade-offs. Details are in `docs/AI_USAGE_LOG.md`. Before the interview, open `graph.py`, `tools.py` and `llm.py` and be able to change something small in each, because the assignment says you may be asked to modify or debug the app.
