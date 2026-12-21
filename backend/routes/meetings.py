from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import List, Literal
import os
import re
import threading
import uuid

from fastapi import APIRouter, HTTPException, BackgroundTasks, Depends
from firebase_admin import firestore as admin_firestore
from pydantic import BaseModel, Field

from access import FULL, assignee_matcher, direct_report_uids, can_view_task, meeting_view, visible_meetings, visible_tasks
from auth_middleware import get_current_user, require_role
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agent import runner
from agent.runner import safe_message
from agent.deterministic import resolve_owner, resolve_participant
from agent.guardrails import DATA_RULE, truncate_transcript, wrap_untrusted
from agent.llm import get_runnable
from agent.prompts import summary_system, summary_user
from analytics import deadline_of
from firebase_config import db

router = APIRouter(prefix="/meetings", tags=["meetings"])


class ParticipantInput(BaseModel):
    name: str = Field(max_length=120)
    role: str = Field("employee", max_length=40)
    department: str = Field("General", max_length=80)

class TranscriptUpload(BaseModel):
    title: str = Field("Untitled Meeting", max_length=200)
    department: str = Field("General", max_length=80)
    participants: List[ParticipantInput] = Field(max_length=100)
    transcript: str = Field(min_length=20, max_length=400_000)   # the agent's own limit; a bigger text would not fit a Firestore document anyway
    team_manager_id: str | None = None   # owners may assign the meeting to a manager's team
    duration_minutes: int | None = Field(None, ge=1, le=600)   # the extension measures this
    meeting_date: str | None = None   # YYYY-MM-DD, the day it was held; spoken deadlines are worked out from it

class TaskCreate(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    description: str = Field('', max_length=1000)
    assignee: str = Field(min_length=1, max_length=80)          # a team member's name or uid
    deadline: str = Field('', max_length=60)                    # ISO date or words like "next Friday"
    evidence_quote: str = Field('', max_length=500)
    risk_index: int | None = Field(None, ge=0, le=500)         # the risk this task was made to deal with

WORDS_PER_MINUTE = 140   # typical speaking rate, used to estimate a pasted meeting's length

CHAT_HISTORY_TURNS = 6         # earlier chat turns the model sees, so "who owns it?" makes sense
CHAT_HISTORY_TURN_CHARS = 2000   # longer turns are shortened to this

class ChatTurn(BaseModel):
    role: Literal['user', 'ai']
    content: str = Field(max_length=20000)

class RiskUpdate(BaseModel):
    status: Literal['open', 'mitigating', 'resolved'] | None = None
    owner_uid: str | None = Field(None, max_length=128)   # "" clears the owner
    note: str | None = Field(None, max_length=300)


class ChatMessage(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: List[ChatTurn] = Field(default_factory=list, max_length=50)   # sent by the client; nothing is stored


def _ts(dt):
    """Convert datetime/Firestore timestamp to ISO string safely."""
    if dt is None:
        return None
    return dt.isoformat() if hasattr(dt, 'isoformat') else str(dt)


def _log(meeting_id: str, agent: str, action: str):
    db.collection('meetings').document(meeting_id).collection('logs').document(uuid.uuid4().hex[:8]).set({
        'agent': agent,
        'action': action,
        'timestamp': datetime.now(timezone.utc),
    })


def _company_team(company_id: str) -> list[dict]:
    """The company roster. The agent uses jobTitle and managerId to pick owners."""
    team = []
    for d in db.collection('users').where('companyId', '==', company_id).stream():
        u = d.to_dict()
        team.append({'uid': d.id, 'name': u.get('name', ''), 'role': u.get('role', 'employee'),
                     'jobTitle': u.get('jobTitle', ''), 'managerId': u.get('managerId')})
    return team


# ── Daily run quota (counted on the user doc as runQuota: {date, count}) ───────

_quota_lock = threading.Lock()   # one process; keeps two quick uploads from reading the same count


def run_limit(demo: bool = False) -> int:
    """Agent runs one user may start per day. Visitors in a demo workspace get the smaller DEMO_RUNS_PER_DAY."""
    var, default = ('DEMO_RUNS_PER_DAY', 5) if demo else ('RUNS_PER_USER_PER_DAY', 10)
    try:
        return max(0, int(os.getenv(var, str(default))))
    except ValueError:
        return default


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def runs_today(uid: str) -> int:
    doc = db.collection('users').document(uid).get()
    quota = (doc.to_dict().get('runQuota') if doc.exists else None) or {}
    return int(quota.get('count', 0)) if quota.get('date') == _today() else 0


def consume_run_quota(uid: str, demo_only: bool = False) -> bool:
    """Count one agent run for `uid` today, or raise 429 when they are at the daily limit.
    With `demo_only` the unit is counted only for demo visitors (other model calls are free for real users).
    Returns whether a unit was consumed, so the caller knows whether to refund."""
    with _quota_lock:
        ref = db.collection('users').document(uid)
        doc = ref.get()
        profile = (doc.to_dict() if doc.exists else None) or {}
        if demo_only and not profile.get('isDemo'):
            return False
        quota = profile.get('runQuota') or {}
        used = int(quota.get('count', 0)) if quota.get('date') == _today() else 0
        limit = run_limit(bool(profile.get('isDemo')))
        if used >= limit:
            raise HTTPException(status_code=429, detail=f"Daily agent run limit reached ({limit}/day).")
        new_quota = {'runQuota': {'date': _today(), 'count': used + 1}}
        ref.update(new_quota) if doc.exists else ref.set(new_quota)
        return True


def chat_limit() -> int:
    """Meeting chat questions and minutes rewrites one real user may ask for per day."""
    try:
        return max(0, int(os.getenv('CHAT_PER_USER_PER_DAY', '50')))
    except ValueError:
        return 50


def consume_model_call(uid: str) -> str:
    """Count one model call outside an agent run (chat, minutes rewrite), or raise 429. A demo visitor pays a run unit;
    a real user has their own daily count. Returns which count was charged, for `refund_model_call`."""
    if consume_run_quota(uid, demo_only=True):
        return 'runQuota'
    with _quota_lock:
        ref = db.collection('users').document(uid)
        doc = ref.get()
        quota = ((doc.to_dict() if doc.exists else None) or {}).get('chatQuota') or {}
        used = int(quota.get('count', 0)) if quota.get('date') == _today() else 0
        limit = chat_limit()
        if used >= limit:
            raise HTTPException(status_code=429,
                                detail=f"Daily limit for meeting chat and minutes reached ({limit}/day). Try again tomorrow.")
        new_quota = {'chatQuota': {'date': _today(), 'count': used + 1}}
        ref.update(new_quota) if doc.exists else ref.set(new_quota)
    return 'chatQuota'


def refund_model_call(uid: str, charged: str) -> None:
    if charged == 'runQuota':
        return refund_run_quota(uid)
    with _quota_lock:
        ref = db.collection('users').document(uid)
        quota = (ref.get().to_dict() or {}).get('chatQuota') or {}
        if quota.get('date') == _today() and quota.get('count', 0) > 0:
            ref.update({'chatQuota': {'date': _today(), 'count': quota['count'] - 1}})


def refund_run_quota(uid: str) -> None:
    """Give back one run counted by `consume_run_quota` (the run never started)."""
    with _quota_lock:
        used = runs_today(uid)
        if used > 0:
            db.collection('users').document(uid).update({'runQuota': {'date': _today(), 'count': used - 1}})


def run_view(run: dict | None) -> dict | None:
    """The meeting's `run` map as JSON (Firestore timestamps become ISO strings)."""
    if not run:
        return None
    return {**run, 'started_at': _ts(run.get('started_at')), 'finished_at': _ts(run.get('finished_at'))}


def _get_meeting(meeting_id: str, user: dict, need_full: bool = False):
    """The meeting snapshot and the caller's view of it ('full' or 'member'); 403 if they may not see it."""
    doc = db.collection('meetings').document(meeting_id).get()
    if not doc.exists:
        raise HTTPException(status_code=404, detail="Meeting not found")
    view = meeting_view(user, doc.to_dict())
    if view is None or (need_full and view != FULL):
        raise HTTPException(status_code=403, detail="Forbidden")
    return doc, view


def _held_at(meeting_date: str | None) -> datetime:
    """The meeting's `date`: the day given (as midnight UTC, which the web app shows as a plain day), else now.
    One day ahead of UTC is allowed, for people east of it."""
    now = datetime.now(timezone.utc)
    if not meeting_date:
        return now
    try:
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', meeting_date):
            raise ValueError(meeting_date)
        day = date.fromisoformat(meeting_date)
        if day.year < 2000:
            raise ValueError(meeting_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="The meeting date must be a date like YYYY-MM-DD")
    if day > now.date() + timedelta(days=1):
        raise HTTPException(status_code=400, detail="The meeting date cannot be in the future")
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def start_meeting(data: TranscriptUpload, background_tasks: BackgroundTasks, user: dict, source: str = 'upload') -> dict:
    """Save a meeting and start the agent run. Shared by uploads and the Chrome extension.
    `background_tasks` is kept so the routes call this the same way; the run lives in agent.runner."""
    company_id = user['companyId']
    held_at = _held_at(data.meeting_date)
    team = _company_team(company_id)
    if user['role'] == 'manager':
        team_manager_id = user['uid']  # a manager's uploads always belong to their own team
    else:
        team_manager_id = data.team_manager_id or None
        if team_manager_id and not any(m['uid'] == team_manager_id and m['role'] == 'manager' for m in team):
            raise HTTPException(status_code=400, detail="That user is not a manager in your company")
    participant_uids = sorted({m['uid'] for p in data.participants if (m := resolve_participant(p.name, team))})
    consume_run_quota(user['uid'])

    meeting_id = uuid.uuid4().hex[:8]
    meeting_ref = db.collection('meetings').document(meeting_id)

    meeting_ref.set({
        'title': data.title,
        'department': data.department,
        'transcript': data.transcript,
        'mom': '',
        'status': 'processing',
        'run': {'run_number': 0, 'status': 'processing', 'last_seq': 0, 'usage': {}},
        'date': held_at,
        'createdAt': datetime.now(timezone.utc),
        'companyId': company_id,
        'uploadedBy': user['uid'],
        'source': source,
        'teamManagerId': team_manager_id,
        'participantUids': participant_uids,
        'memberUids': participant_uids,
        'participantNames': [p.name.strip() for p in data.participants if p.name.strip()][:50],
        'durationMinutes': data.duration_minutes or max(1, round(len(data.transcript.split()) / WORDS_PER_MINUTE)),
        'durationEstimated': data.duration_minutes is None,
    })

    for p in data.participants:
        meeting_ref.collection('participants').document(uuid.uuid4().hex[:8]).set({
            'name': p.name,
            'role': p.role,
            'department': p.department
        })

    _log(meeting_id, 'System', f"Meeting '{data.title}' uploaded. The agent is starting.")
    try:
        runner.start_run(meeting_id)
    except Exception as exc:   # the runner is not up (RuntimeError), a scheduling timeout, or anything else: the run never started
        runner.log_failure(f"Could not start the agent run for meeting {meeting_id}")
        refund_run_quota(user['uid'])
        meeting_ref.update({'status': 'failed', 'run': {'run_number': 0, 'status': 'failed', 'last_seq': 0, 'usage': {},
                            'error': {'message': 'The agent service is not ready. Try again.', 'code': 'internal', 'retryable': True}}})
        raise HTTPException(status_code=503, detail="The agent service is starting. Try again in a moment.") from exc

    return {
        'meeting_id': meeting_id,
        'status': 'processing',
        'message': 'Transcript received. The agent is now working...',
        'participants': len(data.participants)
    }


@router.post("/upload-transcript")
def upload_transcript(
    data: TranscriptUpload,
    background_tasks: BackgroundTasks,
    user: dict = Depends(require_role('pm', 'manager')),
):
    return start_meeting(data, background_tasks, user)


def _highlight(meeting: dict) -> dict | None:
    """One quote that represents the meeting on its card: the first decision, else the first risk."""
    for item in (meeting.get('decisions') or []) + (meeting.get('risks') or []):
        if item.get('evidence_quote'):
            return {'quote': item['evidence_quote'], 'speaker': item.get('speaker', ''), 'title': item.get('title', '')}
    return None


SUMMARY_MAX = 300


def _summary(mom: str | None) -> str:
    """The minutes' executive summary as short plain text, "" when there is none."""
    section = re.search(r'^#{1,6}[ \t]*\**(?:\d+\.[ \t]*)?Executive Summary\b[^\n]*\n(.*?)(?=^#{1,6}[ \t]|\Z)', mom or '',
                        re.IGNORECASE | re.MULTILINE | re.DOTALL)
    if not section:
        return ''
    lines = (re.sub(r'^\s*(?:[-*+>]|\d+\.)\s+', '', line) for line in section.group(1).splitlines())
    text = ' '.join(re.sub(r'\*\*|__|`|(?<!\w)\*|\*(?!\w)', '', ' '.join(lines)).split())
    return text if len(text) <= SUMMARY_MAX else text[:SUMMARY_MAX - 1].rstrip() + '…'


def _newest_first(snap) -> tuple:
    """Meetings by the day they were held; on the same day, the latest upload first."""
    m = snap.to_dict()
    held = m.get('date') or datetime.min.replace(tzinfo=timezone.utc)
    return held.date(), m.get('createdAt') or held


def _task_ref(task_id: str, task: dict, names: dict) -> dict:
    """A task as a meeting row lists it."""
    assigned = task.get('assigned_to') or ''
    due = deadline_of(task)
    return {'id': task_id, 'title': task.get('title', ''),
            'owner_name': names.get(task.get('owner_uid')) or (assigned.title() if assigned not in ('', 'unassigned') else None),
            'status': task.get('status', 'pending'), 'acceptance': task.get('acceptance'),
            'deadline': due.isoformat() if due else None}


@router.get("/")
def get_all_meetings(user: dict = Depends(get_current_user)):
    """Only the meetings the caller may see: everything for owners, their team's for managers, their own for employees."""
    docs = visible_meetings(user)
    docs.sort(key=_newest_first, reverse=True)
    # One query for all tasks and one for the names, instead of one per meeting (only tasks the caller may see)
    task_counts, listed = Counter(), defaultdict(list)
    names = {d.id: d.to_dict().get('name', '') for d in db.collection('users').where('companyId', '==', user['companyId']).stream()}
    for snap in visible_tasks(user):
        t = snap.to_dict()
        task_counts[t.get('meeting_id')] += 1
        if t.get('validated') != 'rejected':
            listed[t.get('meeting_id')].append(_task_ref(snap.id, t, names))
    result = []
    for doc in docs:
        m = doc.to_dict()
        result.append({
            'id': doc.id,
            'title': m.get('title', ''),
            'department': m.get('department', ''),
            'date': _ts(m.get('date')),
            'status': m.get('status', ''),
            'task_count': task_counts.get(doc.id, 0),
            'teamManagerId': m.get('teamManagerId'),
            'decision_count': len(m.get('decisions') or []),
            'risk_count': len(m.get('risks') or []),
            'open_risk_count': sum(1 for r in (m.get('risks') or []) if r.get('status', 'open') != 'resolved'),
            'flagged_count': m.get('flagged_count', 0),
            'participant_count': len(m.get('participantUids') or []),
            'highlight': _highlight(m),
            'source': m.get('source', 'upload'),
            'participant_names': (m.get('participantNames') or [])[:8],
            'duration_minutes': m.get('durationMinutes'),
            'duration_estimated': m.get('durationEstimated', True),
            'summary': _summary(m.get('mom')),
            'tasks': listed.get(doc.id, []),
        })
    return result


@router.get("/{meeting_id}")
def get_meeting(meeting_id: str, user: dict = Depends(get_current_user)):
    doc, view = _get_meeting(meeting_id, user)
    m = doc.to_dict()
    meeting_ref = db.collection('meetings').document(meeting_id)

    participants = [p.to_dict() for p in meeting_ref.collection('participants').stream()]
    reports, mine = direct_report_uids(user), assignee_matcher(user)
    tasks_raw = db.collection('tasks').where('meeting_id', '==', meeting_id).where('companyId', '==', user['companyId']).stream()
    tasks = [{'id': t.id, **t.to_dict()} for t in tasks_raw if can_view_task(user, t.to_dict(), reports, mine)]
    titles = {d.id: d.to_dict().get('jobTitle', '') for d in db.collection('users').where('companyId', '==', user['companyId']).stream()} if tasks else {}
    for t in tasks:
        for key, value in list(t.items()):
            if hasattr(value, 'isoformat'):
                t[key] = value.isoformat()
        for update in t.get('updates') or []:
            update['at'] = _ts(update.get('at'))
        t['assignee_title'] = titles.get(t.get('owner_uid'), '')

    meeting = {
        'id': meeting_id,
        'view': view,
        'title': m.get('title'),
        'department': m.get('department'),
        'date': _ts(m.get('date')),
        'status': m.get('status'),
        'mom': m.get('mom'),
        'decisions': m.get('decisions', []),
        'risks': m.get('risks', []),
        'participants': [{'name': p.get('name'), 'role': p.get('role')} for p in participants],
        'duration_minutes': m.get('durationMinutes'),
        'duration_estimated': m.get('durationEstimated', True),
        'tasks': tasks,
    }
    if view != FULL:
        # Participants get the minutes and their own tasks, never the raw transcript or the AI audit trail
        return {**meeting, 'transcript': None, 'validation_summary': '', 'audit': None, 'logs': [], 'run': None, 'plan': None}

    logs_raw = meeting_ref.collection('logs').order_by('timestamp').stream()
    logs = [{'agent': l.to_dict().get('agent'), 'action': l.to_dict().get('action'), 'timestamp': _ts(l.to_dict().get('timestamp'))} for l in logs_raw]
    return {**meeting, 'transcript': m.get('transcript'), 'validation_summary': m.get('validation_summary', ''),
            'audit': m.get('audit'), 'logs': logs, 'run': run_view(m.get('run')), 'plan': m.get('plan')}


@router.post("/{meeting_id}/tasks")
def add_task(meeting_id: str, data: TaskCreate, user: dict = Depends(require_role('pm', 'manager'))):
    """Owners and the team's manager add a task the AI missed. It's approved; the assignee still has to accept it."""
    from agent.deterministic import resolve_deadline, task_doc_id
    doc, _ = _get_meeting(meeting_id, user, need_full=True)
    meeting = doc.to_dict()
    team = [{'uid': d.id, **d.to_dict()} for d in db.collection('users').where('companyId', '==', user['companyId']).stream()]
    member = next((m for m in team if m['uid'] == data.assignee), None) or resolve_owner(data.assignee, team)
    if not member:
        raise HTTPException(status_code=400, detail="Pick an assignee from your company")
    now = datetime.now(timezone.utc)
    deadline_date = resolve_deadline(data.deadline, now) if data.deadline.strip() else None
    task_id = task_doc_id(meeting_id, data.title) + 'm'
    if db.collection('tasks').document(task_id).get().exists:
        raise HTTPException(status_code=409, detail="This meeting already has a task with that title")
    task = {
        'meeting_id': meeting_id, 'companyId': user['companyId'], 'teamManagerId': meeting.get('teamManagerId'),
        'title': data.title.strip(), 'description': data.description.strip(),
        'assigned_to': member.get('name', '').strip().lower(), 'owner_uid': member['uid'],
        'deadline': deadline_date or data.deadline.strip() or 'not specified', 'deadline_text': data.deadline.strip() or 'not specified',
        'deadline_date': deadline_date, 'status': 'pending', 'confidence': None, 'validated': 'approved',
        'validatedBy': user.get('name', ''), 'validatedAt': now, 'needs_review': False, 'review_reason': '',
        'evidence_quote': data.evidence_quote.strip(), 'speaker': '', 'escalated_to': None,
        'acceptance': 'pending', 'source': 'manual', 'createdBy': user.get('name', ''), 'createdAt': now,
    }
    if data.risk_index is not None and data.risk_index < len(meeting.get('risks') or []):
        task['risk_index'] = data.risk_index   # finishing this task resolves that risk
    db.collection('tasks').document(task_id).set(task)
    db.collection('meetings').document(meeting_id).update({'memberUids': admin_firestore.ArrayUnion([member['uid']])})
    _log(meeting_id, f"{user.get('name') or 'Reviewer'} (Human)", f"Added task '{task['title']}' for {member.get('name')}")
    return {'id': task_id, **{k: (v.isoformat() if hasattr(v, 'isoformat') else v) for k, v in task.items()}}


@router.get("/{meeting_id}/logs")
def get_meeting_logs(meeting_id: str, user: dict = Depends(get_current_user)):
    _get_meeting(meeting_id, user, need_full=True)
    logs = db.collection('meetings').document(meeting_id).collection('logs').order_by('timestamp').stream()
    return [
        {'agent': l.to_dict().get('agent'), 'action': l.to_dict().get('action'), 'timestamp': _ts(l.to_dict().get('timestamp'))}
        for l in logs
    ]


def regenerate_summary_task(meeting_id: str, refund_uid: str | None = None, charged: str = 'runQuota'):
    """Rewrite the minutes. `refund_uid` is the user whose `charged` count is given back if this fails."""
    meeting_ref = db.collection('meetings').document(meeting_id)
    try:
        m = meeting_ref.get().to_dict()
        participants = [p.to_dict() for p in meeting_ref.collection('participants').stream()]
        task_docs = [t.to_dict() for t in db.collection('tasks')
                     .where('meeting_id', '==', meeting_id).where('companyId', '==', m.get('companyId')).stream()]
        tasks = [{'title': t.get('title', ''), 'owner_name': t.get('assigned_to'), 'deadline': t.get('deadline')} for t in task_docs]
        ai = get_runnable('cheap').invoke([
            SystemMessage(summary_system()),
            HumanMessage(summary_user(m.get('title', ''), participants, tasks, m.get('decisions') or [], m.get('risks') or [],
                                      truncate_transcript(m.get('transcript', '')))),
        ])
        mom_text = str(ai.text).strip()

        meeting_ref.update({'mom': mom_text})
        _log(meeting_id, 'Meeting Summary Specialist', 'MoM regenerated for existing meeting.')
    except Exception as e:
        runner.log_failure(f"MoM regeneration failed for meeting {meeting_id}")
        if refund_uid:
            refund_model_call(refund_uid, charged)
        _log(meeting_id, 'System', f'MoM regeneration failed: {safe_message(e)}')


@router.post("/{meeting_id}/regenerate-summary")
def regenerate_summary(meeting_id: str, background_tasks: BackgroundTasks,
                       user: dict = Depends(require_role('pm', 'manager'))):
    doc, _ = _get_meeting(meeting_id, user, need_full=True)
    if not doc.to_dict().get('transcript'):
        raise HTTPException(status_code=400, detail="No transcript available to summarize")

    charged = consume_model_call(user['uid'])
    _log(meeting_id, 'System', 'MoM regeneration requested by user.')
    try:
        background_tasks.add_task(regenerate_summary_task, meeting_id, user['uid'], charged)
    except Exception:
        refund_model_call(user['uid'], charged)
        raise
    return {'meeting_id': meeting_id, 'status': 'regenerating', 'message': 'Summary Agent is regenerating the MoM...'}


@router.patch("/{meeting_id}/risks/{index}")
def update_risk(meeting_id: str, index: int, data: RiskUpdate, user: dict = Depends(require_role('pm', 'manager'))):
    """Owners and the team's manager act on a risk raised in a meeting: give it an owner, mark it mitigating or resolved."""
    doc, _ = _get_meeting(meeting_id, user, need_full=True)
    risks = list(doc.to_dict().get('risks') or [])
    if not 0 <= index < len(risks):
        raise HTTPException(status_code=404, detail="Risk not found")
    risk, now = dict(risks[index]), datetime.now(timezone.utc).isoformat()
    if data.owner_uid is not None:
        if data.owner_uid == '':
            risk.pop('owner_uid', None); risk.pop('owner_name', None)
        else:
            member = db.collection('users').document(data.owner_uid).get()
            if not member.exists or member.to_dict().get('companyId') != user['companyId']:
                raise HTTPException(status_code=400, detail="Pick someone from your company")
            risk['owner_uid'], risk['owner_name'] = data.owner_uid, member.to_dict().get('name', '')
    if data.status is not None:
        risk['status'] = data.status
        if data.status == 'resolved':
            risk['resolved_by'], risk['resolved_at'] = user.get('name', ''), now
        else:
            risk.pop('resolved_by', None); risk.pop('resolved_at', None)
    if data.note is not None:
        risk['note'] = data.note.strip()
    risk['updated_by'], risk['updated_at'] = user.get('name', ''), now
    risks[index] = risk
    db.collection('meetings').document(meeting_id).update({'risks': risks})
    bits = [f"status {risk.get('status', 'open')}" if data.status else '', f"owner {risk.get('owner_name') or 'none'}" if data.owner_uid is not None else '']
    _log(meeting_id, f"{user.get('name') or 'Reviewer'} (Human)", f"Risk '{risk.get('title', '')}': " + ', '.join(b for b in bits if b))
    return {'index': index, 'risk': risk}


CHAT_RECORD_MAX_TASKS = 60
CHAT_RECORD_MAX_CHARS = 9000


def _chat_record(meeting_id: str, m: dict, user: dict) -> str:
    """What the app itself knows about the meeting: who the tasks went to, deadlines, progress, decisions, risks and the minutes.
    The chat answers who-owns-what from this, and what-was-said from the transcript."""
    def line(*parts) -> str:
        return " | ".join(str(p) for p in parts if p not in (None, ""))

    out: list[str] = [line(f"Meeting: {m.get('title') or 'Untitled'}", f"status: {m.get('status')}", f"department: {m.get('department')}")]
    names = [p.to_dict().get('name') for p in db.collection('meetings').document(meeting_id).collection('participants').stream()]
    if any(names):
        out.append("Participants: " + ", ".join(n for n in names if n))
    if m.get('mom'):
        out += ["", "Minutes:", str(m['mom'])[:3000]]

    raw = db.collection('tasks').where('meeting_id', '==', meeting_id).where('companyId', '==', user['companyId']).stream()
    tasks = [t.to_dict() for t in raw]
    if tasks:
        out += ["", "Tasks saved from this meeting (these are the real assignments):"]
        for t in tasks[:CHAT_RECORD_MAX_TASKS]:
            due = deadline_of(t)
            last = (t.get('updates') or [])[-1:] or []
            out.append("- " + line(t.get('title'), f"owner: {(t.get('assigned_to') or 'unassigned').title()}",
                                   f"due: {due.isoformat() if due else (t.get('deadline_text') or 'no deadline')}",
                                   f"status: {t.get('status') or 'pending'}", f"accepted: {t.get('acceptance') or 'pending'}",
                                   f"progress: {t['progress']}%" if t.get('progress') else "",
                                   f"latest note: {str(last[0].get('note') or last[0].get('text') or '')[:160]}" if last else ""))
    plan = m.get('plan') or {}
    if m.get('status') == 'awaiting_approval' and plan.get('actions'):
        out += ["", "Proposed by the agent, NOT yet approved or saved:"]
        for a in plan['actions'][:CHAT_RECORD_MAX_TASKS]:
            out.append("- " + line(a.get('title'), a.get('item_type'), a.get('kind'), f"owner: {a.get('owner_name') or 'none'}",
                                   f"due: {a.get('deadline') or a.get('deadline_text') or 'none'}"))
    for label, key in (("Decisions", 'decisions'), ("Risks", 'risks')):
        items = m.get(key) or []
        if items:
            out += ["", f"{label} recorded:"]
            out += ["- " + line(i.get('title'), i.get('description'), f"severity: {i['severity']}" if i.get('severity') else "",
                                f"mitigation: {i['mitigation']}" if i.get('mitigation') else "") for i in items[:30]]
    return "\n".join(out)[:CHAT_RECORD_MAX_CHARS]


@router.post("/{meeting_id}/chat")
def chat_meeting(meeting_id: str, payload: ChatMessage, user: dict = Depends(require_role('pm', 'manager'))):
    doc, _ = _get_meeting(meeting_id, user, need_full=True)
    m = doc.to_dict()
    transcript = m.get('transcript', '')
    if not transcript:
        raise HTTPException(status_code=400, detail="No transcript available")

    system_prompt = f"""You are an AI assistant helping a user understand one meeting.
You have two sources, both given below as data:
- the meeting record: the tasks that were saved (with owner, deadline, status and progress), decisions, risks and minutes. Use it for who owns what, due dates and current progress.
- the transcript: what people actually said. Use it for what was discussed, who said what, and the reasons behind things.
Answer ONLY from these two sources. If the answer is in neither, say "I cannot find the answer in this meeting's transcript or records."
Earlier messages only show what the latest question refers to; the two sources are the only source of facts.

{DATA_RULE}

{wrap_untrusted('meeting_record', _chat_record(meeting_id, m, user))}

{wrap_untrusted('transcript', truncate_transcript(transcript))}
"""
    turns = [t for t in payload.history if t.content.strip()]   # an empty turn can make the model refuse the request
    history = [(HumanMessage if t.role == 'user' else AIMessage)(t.content[:CHAT_HISTORY_TURN_CHARS])
               for t in turns[-CHAT_HISTORY_TURNS:]]
    charged = consume_model_call(user['uid'])
    try:
        answer = get_runnable('cheap', temperature=0.3).invoke(
            [SystemMessage(system_prompt), *history, HumanMessage(payload.message)])
        return {"response": str(answer.text).strip()}
    except Exception:
        runner.log_failure(f"Meeting chat failed for meeting {meeting_id}")
        refund_model_call(user['uid'], charged)
        raise HTTPException(status_code=502, detail="The AI service failed to answer. Try again.")
