# MeetingOS user guide

What the app does in one line: you give it a meeting transcript, an AI agent turns it into tasks with owners and deadlines, you approve the plan, and only then anything is saved.

## The three kinds of people

| Role | Who | Sees |
|---|---|---|
| Owner | Registered the company | The whole company |
| Manager | Leads a team | Their own team |
| Employee | Does the work | Only their own tasks and the meetings they were in |

Owners and managers get the full menu (Dashboard, Meetings, Calendar, Team, Company info, Team Performance, My Work, Extension). Employees get My Work and Knowledge.

## Getting started (normal mode)

You need three separate browser sessions, one per person. Use normal Chrome, an incognito window and Safari (or three Chrome profiles).

1. **Owner.** Open the site, press Get started, sign up (Google, or email with the verification link). Choose **Register a new company** and go through the four steps (your path, about you, your company, review).
2. **Manager invite.** As Owner, open **Team Performance**, then the **Members & invites** tab. Press **Create invite code**, choose **A manager**, and copy the code.
3. **Manager.** In another browser, sign in with a second account. Choose **Join as a manager / PM** and enter the code, then your details. In their own Members & invites tab, press **Create team invite code**; that code is for employees.
4. **Employee.** In a third browser, sign in with a third account. Choose **Join as an employee** and paste the employee code.

Tip: one Gmail can make many accounts: `you+owner@gmail.com`, `you+manager@gmail.com`, `you+employee@gmail.com`. All verification emails arrive in your normal inbox.

## The main flow

### 1. Upload a transcript (Owner or Manager)
Dashboard, **Upload transcript**. Give it a title, the participants (full names exactly as in your team, comma separated), the meeting date, and paste the transcript. Try `docs/sample-transcripts/release-readiness.txt`. Press **Send to the agent**. You have 10 agent runs per day.

### 2. Watch the agent work
Open the meeting. The **Agent run** panel shows each step live: it reads the transcript, calls tools (look up company terms, search open tasks, check the roster, resolve deadlines, verify quotes), then writes a plan. You can press **Stop** at any time and **Retry** later; a retry continues from where it stopped instead of starting over.

### 3. Approve the plan
The status becomes **Awaiting approval**. For every proposed action (create, update, skip, ask for clarification) you see the owner, the deadline, a confidence score, the reason and the exact quote from the transcript. Approve, edit or reject each one, or approve all. **Nothing is saved until you approve.**

### 4. Tasks appear
Approved actions become tasks. The meeting page now has tabs: **Tasks**, **Summary** (minutes, decisions, risks), **Transcript** and **Agent logs** (every step, with timings). **Export minutes** downloads the minutes.

### 5. The employee's side (My Work)
The employee sees "1 new task waiting for you to accept". They **Accept** it or **Decline** with a reason (the manager is told). Then they **Update progress**, **Mark done**, or **Escalate** if blocked. Each task shows the exact words from the meeting it came from.

### 6. Track delivery (Owner and Manager)
- **Dashboard**: what needs approval, what is due or overdue, recent meetings.
- **Team Performance**: completion rate, who is at risk, weekly velocity, delivery per meeting, people who need a nudge. **Export audit log** gives a CSV.
- **Team**: each person's tasks by state (waiting to accept, accepted, declined, overdue, done).
- **Calendar**: meetings and task deadlines on a month grid.
- **Meetings**: every meeting in a table with search, date and person filters.

## Smarter features

- **Company info.** Three tabs. *Documents*: upload handbooks (PDF, Word, text); the agent reads the parts that match each meeting. *Glossary*: company shorthand (for example BMS, Orion) so the agent understands it. *Learned lessons*: when you edit or reject an action, the agent remembers why and uses it next time. You can delete any lesson.
- **Follow-ups** (Dashboard). **Run follow-up check**: the agent drafts polite nudges for overdue work. You edit and approve each message; approved ones are posted to the team chat. A task is nudged at most once a week.
- **Ask your meeting.** On a meeting page, ask questions about that meeting. Answers come only from the transcript.
- **Team chat.** The button at the bottom right is a chat for everyone in the company.
- **Chrome extension** (Extension page). Joins Google Meet, captures captions with speaker names, and sends the meeting when you leave.
- **MCP.** The same tools can be used from Claude Desktop or Cursor. See `docs/MCP.md`.
- **Dark mode.** The sun/moon button in the top bar.

## How an interviewer uses it (demo mode)

They do not need three accounts. **Explore the live demo** (on the landing page and the login page) signs them in anonymously and builds a private sandbox company in about a second:

- They are the **Owner** of "Northwind Robotics (demo)".
- The company already has 2 managers, 5 employees, 10 open tasks, a past meeting, a glossary (BMS, Orion, PSR, Q3 review) and past decisions.
- The Upload form offers **three sample transcripts** to pick with one click, so nobody has to find or paste one.
- Everything the Owner can do works: run the agent, watch the steps, approve the plan, see tasks land on the seeded people, Team, Team Performance, Calendar, Company info, Follow-ups, Ask your meeting.
- It is private to each visitor, labelled with a "Demo workspace" banner, and wiped after 48 hours. Demo runs are capped (5 per visitor per day) so the Gemini keys stay safe.

What the demo cannot show: the **employee's own screen** (accept, decline, mark done), because the seeded employees are not real logins. To cover that, show it in your video using your three real accounts, and mention it in the README.
