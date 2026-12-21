# Changes to apply later

Collected while walking through the code. The items under "Done" were applied on 21 Dec; the item under "After submission" and the open points below them were not.

## Done (21 Dec)

Backend
- **#1 Long transcripts:** the limit is 400,000 characters. A longer transcript gets a `Transcript too long: ...` warning that says how much was not read; it is not one of the prompt-injection warnings. (`agent/guardrails.py`, `guard` in `agent/graph.py`)
- **#3 Uncertain owners:** only an exact full name, or a lone first name that one member has, sets an owner. Otherwise the owner is empty, the action is flagged and lists `owner_candidates`. (`resolve_owner` in `agent/deterministic.py`)
- **#4 Task search by meaning:** `search_open_tasks` matches wording and meaning, with task embeddings cached in the Store; it falls back to wording when embedding fails. (`agent/tools.py`)
- **#5 Company info as documents (backend):** upload PDF, Word, TXT or Markdown, or paste text; chunks embedded in the Store; the guard step preloads matching passages and `lookup_company_knowledge` searches by exact words and meaning, naming the file. Routes under `/knowledge/documents`. (`agent/documents.py`, `routes/knowledge.py`)
- **#11 Cheaper model on quota:** when every key is out of quota on the main model, the cheaper model answers. (`agent/llm.py`)
- **#12 Minutes without invented next steps:** Next Steps lists only what was discussed or approved. (`agent/prompts.py`)
- **Meeting date:** upload and extension upload accept `meeting_date`; list rows carry `summary` and `tasks`; `GET /analytics/team-work` added (backend side of #6, #7, #8).

Frontend (`frontend/src`)
- **#2 Dashboard:** an overview only.
- **#6 Meetings tab:** table with summary, tasks and assignees, search and filters, transcript shown in place.
- **#7 Calendar:** hand-built month grid with meetings and task deadlines; meeting date field on the upload form.
- **#8 Team tab:** tasks per person grouped as waiting to accept, accepted, declined, done, overdue.
- **#9 Company info tab:** documents (upload, paste, list, open, edit, delete); glossary and lessons are secondary tabs.
- **Approval card:** owner quick picks from `owner_candidates`; "Transcript too long" has its own warning box.

Gaps found during the walkthrough
- **G1** a name-only task belongs to someone only when one member has that name.
- **G2** a removed person cannot rejoin with an invite created before the removal.
- **G3** rate limits key on the last `X-Forwarded-For` entry; company, invite and join limits key on the signed-in user.
- **G4** CSV export prefixes cells that start with `= + - @` tab or CR.
- **G5** marking a task done sets progress 100 (reopening sets it back to 0).
- **G6** meeting chat and regenerate-summary have a daily cap for real users (`CHAT_PER_USER_PER_DAY`, default 50).
- **G7** the blocking Firestore read in the extension's transcribe route runs in a thread.

Also added in review: size and rate limits on documents (`DOCUMENTS_PER_COMPANY`, `DEMO_DOCUMENTS_PER_COMPANY`, 10 adds or edits an hour per person, 6 MB request limit), real unpacking checks for Word files, a 300-page limit for PDFs, deletion of a removed manager's invites, and `resolve_participant` for meeting participants.

Tests at the end: backend 499, frontend 87, extension 25. The frontend lint is unchanged at 3 errors and 7 warnings.

## Not finished or not checked

- Everything that needs a real Gemini key, a real Postgres or a browser. The new screens have only been run in jsdom and mock mode.
- The similarity thresholds (documents 0.55 and 0.6, task meaning 0.65) are guesses.
- A 400,000 character transcript has not been tried on real Gemini (`LLM_TIMEOUT_SECONDS` 45 may be too short).
- Check the real `X-Forwarded-For` header on Render (the limiters assume one proxy).
- People removed before G2 was deployed have no removal record: revoke their old invites. Tasks already done keep their old progress (no backfill).
- MCP `propose_task` still checks duplicates by wording only.
- The per-company document cap can be passed by one with two simultaneous uploads; the size check trusts `Content-Length`.

## After submission

### 10. Use Firebase only for login and keep all data in Neon
- **Why:** the data is relational, and one database is simpler to run.
- **Why not now:** 20 backend files and 110 collection calls use Firestore, plus about 15 test files, login profiles and the live team chat. High risk and no visible difference before the deadline.

### 13. Design ideas from Stitch (21 Dec). Not applied; decided they are not needed for the submission
Small: rename "Company info" to "Agent Memory" with a purpose line and visible limits; runs left in the demo banner; "approve all with confidence 80 or more"; amber highlight for a missing or past deadline on approval cards; a "Reconnecting to live stream" note; resend verification email; starter questions in the meeting chat; calendar filters and a list view; skeleton loaders.
Medium: merge navigation from 8 items to about 5 (Team, Team Performance and Members in one hub); keyboard shortcuts on approval; Meetings and Team as cards on phones; a horizontal step bar and friendlier tool-call wording.
Skip: split-screen evidence panel (3 to 4 hours); two-step company creation (the backend requires industry, size and country); a bottom tab bar (a mobile menu already exists); smaller corner radii.
