"""What needs the signed-in person's attention, for the bell in the top bar.

Items are computed on the fly from tasks and meetings (no separate notifications store). Each has a stable id and
a timestamp, so the web app can count what's new since the person last opened the bell.
"""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends

import analytics as an
from access import assignee_matcher, can_manage_task, direct_report_uids, visible_meetings, visible_tasks
from auth_middleware import get_current_user

router = APIRouter(prefix="/notifications", tags=["notifications"])
MAX_ITEMS = 30


def _iso(value):
    return value.isoformat() if hasattr(value, 'isoformat') else value


@router.get("")
def my_notifications(user: dict = Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    today = now.date()
    items = []
    snaps = visible_tasks(user)
    reports = direct_report_uids(user)
    staff = user['role'] in ('pm', 'manager')
    is_mine = assignee_matcher(user)

    for snap in snaps:
        t, tid = snap.to_dict(), snap.id
        link = f"/meeting/{t['meeting_id']}" if t.get('meeting_id') else '/meetings'
        task_link = f"{link}?task={tid}" if t.get('meeting_id') else '/team'   # opens the meeting scrolled to this task
        at = _iso(t.get('statusUpdatedAt') or t.get('declinedAt') or t.get('createdAt'))
        mine = is_mine(t)
        if mine and t.get('acceptance') == 'pending' and t.get('status') != 'done':
            items.append({'id': f'accept:{tid}', 'kind': 'accept', 'severity': 'info', 'at': _iso(t.get('createdAt')), 'link': '/employee',
                          'title': 'New task for you', 'body': f"“{t.get('title', '')}” is waiting for you to accept it."})
        if mine and an.is_overdue(t, today):
            items.append({'id': f'overdue:{tid}', 'kind': 'overdue', 'severity': 'critical', 'at': at, 'link': '/employee',
                          'title': 'Overdue task', 'body': f"“{t.get('title', '')}” was due {an.deadline_of(t).strftime('%b %d') if an.deadline_of(t) else 'earlier'}."})
        elif mine and t.get('status') != 'done':
            due = an.deadline_of(t)
            if due and 0 <= (due - today).days <= 2:
                items.append({'id': f'due:{tid}:{due}', 'kind': 'due', 'severity': 'warning', 'at': _iso(datetime.combine(due - timedelta(days=2), datetime.min.time(), timezone.utc)),
                              'link': '/employee', 'title': 'Due soon', 'body': f"“{t.get('title', '')}” is due {'today' if due == today else due.strftime('%b %d')}."})
        if staff and can_manage_task(user, t, reports):
            who = (t.get('assigned_to') or 'Someone').title()
            if t.get('status') == 'escalated':   # the assignee flagged it as blocked: their manager needs to step in
                items.append({'id': f'escalated:{tid}', 'kind': 'escalated', 'severity': 'critical', 'at': at, 'link': task_link,
                              'title': 'Task escalated', 'body': f"{who} escalated “{t.get('title', '')}”. It needs your attention."})
            elif t.get('status') == 'done' and not mine and isinstance(t.get('completedAt'), datetime) and t['completedAt'] > now - timedelta(days=7):
                items.append({'id': f'done:{tid}', 'kind': 'done', 'severity': 'info', 'at': _iso(t['completedAt']), 'link': task_link,
                              'title': 'Task completed', 'body': f"{who} finished “{t.get('title', '')}”."})
            elif t.get('acceptance') == 'declined':
                items.append({'id': f'declined:{tid}', 'kind': 'declined', 'severity': 'critical', 'at': _iso(t.get('declinedAt')), 'link': task_link,
                              'title': 'Task declined', 'body': t.get('review_reason') or f"“{t.get('title', '')}” was declined."})
            elif t.get('needs_review') and t.get('validated') == 'pending':
                items.append({'id': f'review:{tid}', 'kind': 'review', 'severity': 'warning', 'at': _iso(t.get('createdAt')), 'link': task_link,
                              'title': 'Needs your approval', 'body': f"“{t.get('title', '')}”: {t.get('review_reason') or 'flagged by the agents'}"})

    if staff:
        week_ago = now - timedelta(days=7)
        for snap in visible_meetings(user):
            m = snap.to_dict()
            when = m.get('createdAt') or m.get('date')   # news is about the upload, not the day the meeting was held
            if user['role'] == 'pm' or user['uid'] in (m.get('uploadedBy'), m.get('teamManagerId')):
                for i, r in enumerate(m.get('risks') or []):   # an unresolved risk stays on the bell until someone acts on it
                    if r.get('status', 'open') == 'resolved':
                        continue
                    high = r.get('severity') == 'high'
                    items.append({'id': f'risk:{snap.id}:{i}', 'kind': 'risk', 'severity': 'critical' if high else 'warning',
                                  'at': _iso(r.get('updated_at') or when), 'link': f'/meeting/{snap.id}',
                                  'title': 'High risk raised' if high else 'Risk raised',
                                  'body': f"“{r.get('title', '')}” in “{m.get('title', '')}”: " + ('being handled' if r.get('status') == 'mitigating' else 'needs an owner or a task.' if not r.get('owner_uid') else f"owned by {r.get('owner_name') or 'someone'}.")})
            if (m.get('status') == 'awaiting_approval' and user['uid'] in (m.get('uploadedBy'), m.get('teamManagerId'))
                    and isinstance(when, datetime)):   # a plan waits for the person who uploaded the meeting and its team manager, however old
                items.append({'id': f'approval:{snap.id}', 'kind': 'approval', 'severity': 'warning', 'at': _iso((m.get('run') or {}).get('finished_at') or when),
                              'link': f'/meeting/{snap.id}', 'title': 'Plan ready for approval',
                              'body': f"The agent has a plan for “{m.get('title', '')}”. Review it and approve."})
                continue
            if not isinstance(when, datetime) or when < week_ago:
                continue
            if m.get('status') == 'completed':
                items.append({'id': f'meeting:{snap.id}', 'kind': 'meeting', 'severity': 'info', 'at': _iso(when), 'link': f'/meeting/{snap.id}',
                              'title': 'Meeting processed', 'body': f"“{m.get('title', '')}” is ready: {m.get('flagged_count', 0)} task(s) to review."})
            elif m.get('status') == 'failed':
                items.append({'id': f'failed:{snap.id}', 'kind': 'failed', 'severity': 'critical', 'at': _iso(when), 'link': f'/meeting/{snap.id}',
                              'title': 'Processing failed', 'body': f"“{m.get('title', '')}” could not be processed. Open it to see why."})

    items.sort(key=lambda i: i.get('at') or '', reverse=True)
    return {'items': items[:MAX_ITEMS], 'total': len(items)}
