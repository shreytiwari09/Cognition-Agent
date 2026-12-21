"""Deterministic logic shared by the agent and the routes.

Anything that has a correct answer (dates, scores, name lookups, grounding checks)
is computed here in plain Python instead of being delegated to an LLM.
"""
import calendar
import difflib
import hashlib
import re
from collections import Counter
from datetime import datetime, timedelta

import dateparser
from dateutil import parser as dparser
from dateparser.search import search_dates

UNSPECIFIED = {'', 'not specified', 'none', 'n/a', 'tbd', 'unknown'}

_DATE_SETTINGS_BASE = {'PREFER_DATES_FROM': 'future', 'RETURN_AS_TIMEZONE_AWARE': False}


# ── Grounding ──────────────────────────────────────────────────────────────────

def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or '').lower())


def quote_in_transcript(quote: str, transcript: str, threshold: float = 0.8) -> bool:
    """True if `quote` appears in the transcript, allowing for small wording/punctuation drift."""
    q = _words(quote)
    if len(q) < 2:
        return False
    t = _words(transcript)
    if ' '.join(q) in ' '.join(t):
        return True
    # Best overlap of the quote's words with any same-sized window of the transcript
    n, needed = len(q), set(q)
    best = 0
    for i in range(0, max(1, len(t) - n + 1)):
        best = max(best, len(needed & set(t[i:i + n])))
        if best / len(needed) >= threshold:
            return True
    return False


def ungrounded_indexes(items, transcript: str) -> list[int]:
    return [i for i, item in enumerate(items) if not quote_in_transcript(item.evidence_quote, transcript)]


# ── Deadlines ──────────────────────────────────────────────────────────────────

def resolve_deadline(text: str, meeting_date: datetime) -> str | None:
    """Turn a spoken deadline ('by Friday', 'end of month') into an ISO date relative to the meeting date."""
    t = (text or '').strip().lower()
    if t in UNSPECIFIED:
        return None
    base = meeting_date.replace(tzinfo=None)

    # "end of next month" / "end of this week": the end of the period the speaker named, not of the current one
    month = re.search(r'\bend of (?:the |this |next )?month\b', t)
    if month:
        offset = 1 if 'next' in month.group(0) else 0
        y, m = divmod(base.year * 12 + base.month - 1 + offset, 12)
        return base.replace(year=y, month=m + 1, day=calendar.monthrange(y, m + 1)[1]).date().isoformat()
    week = re.search(r'\bend of (?:the |this |next )?week\b', t)
    if week:
        if 'next' in week.group(0):
            return (base + timedelta(days=7 - base.weekday() + 4)).date().isoformat()
        return (base + timedelta(days=(4 - base.weekday()) % 7)).date().isoformat()

    # "EOD" and "end of day" only mean today when nothing else says which day: "EOD Friday" and "EOD tomorrow" keep their day
    day_end = r'\b(eod|end of (the )?day|close of business|cob)\b'
    if re.search(day_end, t):
        rest = re.sub(r'\b(by|at|the|of|on)\b', ' ', re.sub(day_end, ' ', t)).strip()
        if not rest or rest in ('today', 'tonight'):
            return base.date().isoformat()
        t = rest
    elif re.search(r'\b(today|tonight)\b', t):
        return base.date().isoformat()

    settings = {**_DATE_SETTINGS_BASE, 'RELATIVE_BASE': base}
    parsed = dateparser.parse(t, settings=settings)
    if not parsed:
        found = search_dates(t, settings=settings)
        parsed = found[0][1] if found else None
    return parsed.date().isoformat() if parsed else None


# ── Team scope ─────────────────────────────────────────────────────────────────

def in_team_scope(task: dict, team_manager_id: str | None) -> bool:
    """May a meeting of team `team_manager_id` touch `task`? Owner meetings (no team manager) cover the whole company.
    Same as access.can_manage_task for a manager: the team's own tasks, plus legacy tasks that have no teamManagerId field."""
    if not team_manager_id:
        return True
    return 'teamManagerId' not in task or task.get('teamManagerId') == team_manager_id


# ── Owners ─────────────────────────────────────────────────────────────────────

def resolve_owner(name: str, team: list[dict]) -> dict | None:
    """Match a name to a company member, only when certain: an exact full name, or a first name said on its own that
    exactly one member has. "Arjun Kumar" is not Arjun Mehta."""
    n = (name or '').strip().lower()
    if n in UNSPECIFIED or n == 'unassigned':
        return None
    exact = [m for m in team if (m.get('name') or '').strip().lower() == n]
    if len(exact) == 1:
        return exact[0]
    if len(n.split()) > 1:
        return None
    by_first = [m for m in team if (m.get('name') or '').strip().lower().split()[:1] == [n]]
    return by_first[0] if len(by_first) == 1 else None


def resolve_participant(name: str, team: list[dict]) -> dict | None:
    """Who a meeting's participant is, for deciding who may open the meeting (never for choosing a task owner). As
    `resolve_owner`, and also a first name with the initial of the surname ("Priya S.") that exactly one member fits."""
    member = resolve_owner(name, team)
    if member:
        return member
    words = re.findall(r"\w+", (name or "").lower())
    if len(words) != 2 or len(words[1]) != 1:
        return None
    fits = [m for m in team if (parts := re.findall(r"\w+", (m.get("name") or "").lower())) and len(parts) > 1
            and parts[0] == words[0] and parts[-1][0] == words[1]]
    return fits[0] if len(fits) == 1 else None


def owner_candidates(name: str, team: list[dict]) -> list[dict]:
    """The members an uncertain name could mean, for a person to pick from: those sharing a word of it, else (for a
    single word of three letters or more) those whose first name starts the same way."""
    words = re.findall(r'\w+', (name or '').lower())
    if (name or '').strip().lower() in UNSPECIFIED | {'unassigned'} or not words:
        return []
    parts = [(m, re.findall(r'\w+', (m.get('name') or '').lower())) for m in team]
    found = [m for m, p in parts if {w for w in words if len(w) > 1} & set(p)]
    if not found and len(words) == 1 and len(words[0]) >= 3:
        found = [m for m, p in parts if p and p[0][:3] == words[0][:3]]
    return found[:5]


# ── Confidence ─────────────────────────────────────────────────────────────────

def confidence_breakdown(*, title: str, description: str, owner_resolved: bool, owner_named: bool,
                         deadline_resolved: bool, grounded: bool, owner_stated: bool = True) -> dict[str, int]:
    """Transparent rubric: up to 25 points each for clarity, owner, deadline and evidence.
    Owner: 25 if the meeting named a real team member, 15 if the AI had to infer one, 10 if a name
    was given that isn't on the team, 0 if there is none."""
    if len(title.split()) >= 3 and len(description.split()) >= 5:
        clarity = 25
    elif len(title.split()) >= 2:
        clarity = 15
    else:
        clarity = 0
    return {
        'clarity': clarity,
        'owner': (25 if owner_stated else 15) if owner_resolved else 10 if owner_named else 0,
        'deadline': 25 if deadline_resolved else 0,
        'evidence': 25 if grounded else 0,
    }


def confidence_score(**kwargs) -> int:
    return sum(confidence_breakdown(**kwargs).values())


def task_doc_id(meeting_id: str, title: str) -> str:
    """Stable ID so re-running a meeting overwrites its tasks instead of duplicating them."""
    return hashlib.sha1(f"{meeting_id}:{title.strip().lower()}".encode()).hexdigest()[:12]


# ── Task deadlines ─────────────────────────────────────────────────────────────

def deadline_date(task: dict):
    """A task's deadline as a date, or None. Legacy tasks only have a free-text `deadline`."""
    if task.get('deadline_date'):
        return datetime.fromisoformat(task['deadline_date']).date()
    deadline_str = task.get('deadline') or ''
    if deadline_str.upper() in ('TBD', 'N/A', 'NONE', 'NOT SPECIFIED', ''):
        return None
    try:
        return dparser.parse(deadline_str, fuzzy=True).date()
    except (ValueError, OverflowError):
        return None


# ── Knowledge terms and similar tasks ──────────────────────────────────────────

def normalize_term(term: str) -> str:
    """Canonical key for a company term: lowercase, only letters/digits/space/&/-, single spaces."""
    kept = ''.join(c for c in (term or '').lower() if c.isalnum() or c in ' &-' or c.isspace())
    return ' '.join(kept.split())


def find_similar_tasks(query: str, tasks: list[dict], limit: int = 3, threshold: float = 0.5) -> list[tuple[dict, float]]:
    """Tasks that look like `query`, best first. Score = max(title string ratio, word overlap of title+description)."""
    q = (query or '').strip().lower()
    q_words = set(_words(q))
    scored = []
    for task in tasks:
        title = (task.get('title') or '').lower()
        ratio = difflib.SequenceMatcher(None, q, title).ratio()
        t_words = set(_words(f"{title} {task.get('description') or ''}"))
        jaccard = len(q_words & t_words) / len(q_words | t_words) if q_words and t_words else 0.0
        score = max(ratio, jaccard)
        if score >= threshold:
            scored.append((task, round(score, 3)))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored[:limit]


# ── Audit ──────────────────────────────────────────────────────────────────────

def automated_audit_checks(tasks: list[dict], meeting_date: datetime) -> list[dict]:
    """Cheap, exact checks that run before the audit agent, which then only looks for what needs judgement."""
    findings = []
    held_on = meeting_date.date().isoformat()

    for i, t in enumerate(tasks):
        if t.get('deadline_date') and t['deadline_date'] < held_on:
            findings.append({'severity': 'warning', 'category': 'deadline', 'task_index': i, 'source': 'automated',
                             'message': f"Deadline {t['deadline_date']} is before the meeting date ({held_on})."})

    for i, t in enumerate(tasks):
        for j in range(i):
            ratio = difflib.SequenceMatcher(None, t['title'].lower(), tasks[j]['title'].lower()).ratio()
            if ratio >= 0.85:
                findings.append({'severity': 'warning', 'category': 'duplicate', 'task_index': i, 'source': 'automated',
                                 'message': f"Looks like a duplicate of task #{j} ('{tasks[j]['title']}')."})
                break

    per_owner = Counter(t['owner_uid'] for t in tasks if t.get('owner_uid'))
    for uid, count in per_owner.items():
        if count > 5:
            first = next(i for i, t in enumerate(tasks) if t.get('owner_uid') == uid)
            findings.append({'severity': 'info', 'category': 'ownership', 'task_index': first, 'source': 'automated',
                             'message': f"{tasks[first]['assigned_to'].title()} has been given {count} tasks from this meeting."})
    return findings
