"""Manual tasks, acceptance by the assignee, reassignment, progress, notifications, export and new analytics."""
from datetime import date, datetime, timedelta, timezone
import csv
import io

import pytest
from fastapi.testclient import TestClient

import access
import analytics as an
import auth_middleware
from agent import runner
from main import app
from routes import analytics as analytics_routes, meetings, tasks
from tests.fake_firestore import FakeDb

NOW = datetime.now(timezone.utc)
CO = 'co_1'
OWNER = {'uid': 'owner', 'name': 'Olivia Owner', 'role': 'pm', 'companyId': CO}
MGR = {'uid': 'mgrA', 'name': 'Alan Alpha', 'role': 'manager', 'companyId': CO}
ANIKA = {'uid': 'anika', 'name': 'Anika Rao', 'role': 'employee', 'companyId': CO, 'managerId': 'mgrA', 'jobTitle': 'Frontend Developer'}
RAHUL = {'uid': 'rahul', 'name': 'Rahul Verma', 'role': 'employee', 'companyId': CO, 'managerId': 'mgrA'}


def seed():
    data = {f"users/{u['uid']}": {k: v for k, v in u.items() if k != 'uid'} for u in (OWNER, MGR, ANIKA, RAHUL)}
    data['meetings/m1'] = {'companyId': CO, 'status': 'completed', 'teamManagerId': 'mgrA', 'uploadedBy': 'mgrA', 'title': 'Sync',
                           'date': NOW, 'transcript': 'x', 'memberUids': ['anika'], 'flagged_count': 1}
    data['tasks/t1'] = {'companyId': CO, 'teamManagerId': 'mgrA', 'meeting_id': 'm1', 'title': 'Ship page', 'owner_uid': 'anika',
                        'assigned_to': 'anika rao', 'status': 'pending', 'validated': 'pending', 'needs_review': True,
                        'acceptance': 'pending', 'createdAt': NOW, 'confidence': 80.0}
    return data


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    fake = FakeDb(seed())
    for module in (meetings, tasks, access, auth_middleware, analytics_routes):
        monkeypatch.setattr(module, 'db', fake)
    yield fake
    app.dependency_overrides.clear()


client = TestClient(app)


def as_user(user):
    app.dependency_overrides[auth_middleware.get_current_profile] = lambda: user


def task(fake, tid='t1'):
    return fake.data[f'tasks/{tid}']


# ── Adding tasks by hand ──────────────────────────────────────────────────────

def test_manager_adds_a_task_that_the_assignee_must_accept(fake_db):
    as_user(MGR)
    r = client.post('/meetings/m1/tasks', json={'title': 'Write release notes', 'assignee': 'Rahul Verma', 'deadline': '2026-12-01'})
    assert r.status_code == 200
    t = task(fake_db, r.json()['id'])
    assert (t['owner_uid'], t['validated'], t['acceptance'], t['source'], t['deadline_date']) == ('rahul', 'approved', 'pending', 'manual', '2026-12-01')
    assert 'rahul' in fake_db.data['meetings/m1']['memberUids']
    assert client.post('/meetings/m1/tasks', json={'title': 'Write release notes', 'assignee': 'rahul'}).status_code == 409
    assert client.post('/meetings/m1/tasks', json={'title': 'Something else', 'assignee': 'Nobody Here'}).status_code == 400


def test_employees_cannot_add_tasks():
    as_user(ANIKA)
    assert client.post('/meetings/m1/tasks', json={'title': 'My own idea', 'assignee': 'anika'}).status_code == 403


def test_meeting_detail_includes_assignee_job_title():
    as_user(MGR)
    t = client.get('/meetings/m1').json()['tasks'][0]
    assert t['assignee_title'] == 'Frontend Developer' and isinstance(t['createdAt'], str)


# ── Acceptance ────────────────────────────────────────────────────────────────

def test_assignee_accepts(fake_db):
    as_user(ANIKA)
    assert client.patch('/tasks/t1/acceptance', json={'accept': True}).json()['acceptance'] == 'accepted'
    assert task(fake_db)['acceptance'] == 'accepted'


def test_declining_needs_a_reason_and_goes_back_to_the_manager(fake_db):
    as_user(ANIKA)
    assert client.patch('/tasks/t1/acceptance', json={'accept': False}).status_code == 400
    assert client.patch('/tasks/t1/acceptance', json={'accept': False, 'reason': 'I am on leave next week'}).status_code == 200
    t = task(fake_db)
    assert t['acceptance'] == 'declined' and t['needs_review'] and 'on leave' in t['review_reason']
    as_user(MGR)
    kinds = [i['kind'] for i in client.get('/notifications').json()['items']]
    assert 'declined' in kinds


def test_only_the_assignee_decides_acceptance():
    as_user(RAHUL)
    assert client.patch('/tasks/t1/acceptance', json={'accept': True}).status_code == 403
    as_user(MGR)
    assert client.patch('/tasks/t1/acceptance', json={'accept': True}).status_code == 403


def test_marking_done_implies_acceptance(fake_db):
    as_user(ANIKA)
    client.patch('/tasks/t1/status', json={'status': 'done'})
    assert task(fake_db)['acceptance'] == 'accepted'


# ── Reassigning and approving ─────────────────────────────────────────────────

def test_reassign_resets_acceptance_for_the_new_owner(fake_db):
    task(fake_db)['acceptance'] = 'declined'
    as_user(MGR)
    r = client.patch('/tasks/t1/assign', json={'assignee': 'Rahul Verma'})
    assert r.status_code == 200
    t = task(fake_db)
    assert (t['owner_uid'], t['acceptance'], t['needs_review']) == ('rahul', 'pending', False)
    assert 'rahul' in fake_db.data['meetings/m1']['memberUids']
    as_user(ANIKA)
    assert client.patch('/tasks/t1/assign', json={'assignee': 'anika'}).status_code == 403


def test_approval_records_who_approved(fake_db):
    as_user(MGR)
    client.post('/tasks/t1/validate', json={'validated': 'approved'})
    assert task(fake_db)['validatedBy'] == 'Alan Alpha'


# ── Progress ──────────────────────────────────────────────────────────────────

def test_progress_updates_status_and_history(fake_db):
    as_user(ANIKA)
    assert client.patch('/tasks/t1/progress', json={'progress': 40, 'note': 'Design done'}).json()['status'] == 'in_progress'
    t = task(fake_db)
    assert t['progress'] == 40 and t['updates'][-1]['note'] == 'Design done' and t['acceptance'] == 'accepted'
    client.patch('/tasks/t1/progress', json={'progress': 100})
    assert task(fake_db)['status'] == 'done' and task(fake_db)['completedAt']
    as_user(RAHUL)
    assert client.patch('/tasks/t1/progress', json={'progress': 10}).status_code == 403
    assert client.patch('/tasks/t1/progress', json={'progress': 140}).status_code == 422


# ── Notifications, export, analytics ─────────────────────────────────────────

def test_notifications_for_employee_and_manager():
    as_user(ANIKA)
    assert [i['kind'] for i in client.get('/notifications').json()['items']] == ['accept']
    as_user(MGR)
    kinds = {i['kind'] for i in client.get('/notifications').json()['items']}
    assert {'review', 'meeting'} <= kinds


def test_an_escalated_task_and_a_finished_task_notify_the_manager(fake_db):
    as_user(ANIKA)
    assert client.patch('/tasks/t1/status', json={'status': 'escalated'}).status_code == 200
    as_user(MGR)
    item = next(i for i in client.get('/notifications').json()['items'] if i['kind'] == 'escalated')
    assert item['id'] == 'escalated:t1' and item['severity'] == 'critical' and 'escalated' in item['body'] and item['link'].startswith('/meeting/')
    as_user(ANIKA)   # the assignee does not get told about her own escalation
    assert not any(i['kind'] == 'escalated' for i in client.get('/notifications').json()['items'])
    assert client.patch('/tasks/t1/status', json={'status': 'done'}).status_code == 200
    as_user(MGR)
    kinds = [i['kind'] for i in client.get('/notifications').json()['items']]
    assert 'done' in kinds and 'escalated' not in kinds   # once finished it is no longer an escalation


def test_a_risk_is_an_alert_until_the_manager_acts_on_it(fake_db):
    fake_db.data['meetings/m1']['risks'] = [{'title': 'Sensor noise', 'description': 'No owner', 'severity': 'high'},
                                            {'title': 'Vendor slip', 'description': 'x', 'severity': 'low'}]
    as_user(MGR)
    items = {i['id']: i for i in client.get('/notifications').json()['items'] if i['kind'] == 'risk'}
    assert items['risk:m1:0']['severity'] == 'critical' and 'needs an owner' in items['risk:m1:0']['body'] and items['risk:m1:1']['severity'] == 'warning'
    as_user(ANIKA)   # an employee is not told about the manager's risks
    assert not any(i['kind'] == 'risk' for i in client.get('/notifications').json()['items'])
    assert client.patch('/meetings/m1/risks/0', json={'status': 'mitigating'}).status_code == 403

    as_user(MGR)
    r = client.patch('/meetings/m1/risks/0', json={'owner_uid': 'rahul', 'status': 'mitigating', 'note': 'Hardware team is on it'})
    assert r.status_code == 200 and r.json()['risk']['owner_name'] == 'Rahul Verma'
    assert fake_db.data['meetings/m1']['risks'][0]['status'] == 'mitigating' and fake_db.data['meetings/m1']['risks'][1].get('status') is None
    body = next(i['body'] for i in client.get('/notifications').json()['items'] if i['id'] == 'risk:m1:0')
    assert 'being handled' in body
    assert client.patch('/meetings/m1/risks/0', json={'status': 'resolved'}).status_code == 200
    assert 'risk:m1:0' not in [i['id'] for i in client.get('/notifications').json()['items']]   # resolved: off the bell
    assert client.patch('/meetings/m1/risks/5', json={'status': 'resolved'}).status_code == 404
    assert client.patch('/meetings/m1/risks/1', json={'owner_uid': 'stranger'}).status_code == 400
    assert client.get('/meetings/m1').json()['risks'][0]['resolved_by'] == 'Alan Alpha'


def test_finishing_the_task_made_for_a_risk_resolves_the_risk_and_reopening_it_brings_the_risk_back(fake_db):
    fake_db.data['meetings/m1']['risks'] = [{'title': 'Sensor noise', 'description': 'No owner', 'severity': 'medium', 'status': 'mitigating'},
                                            {'title': 'Vendor slip', 'description': 'x', 'status': 'mitigating'}]
    as_user(MGR)
    r = client.post('/meetings/m1/tasks', json={'title': 'Mitigate: Sensor noise', 'assignee': 'Anika Rao', 'deadline': '2026-12-30', 'risk_index': 0})
    assert r.status_code == 200 and fake_db.data[f"tasks/{r.json()['id']}"]['risk_index'] == 0
    tid = r.json()['id']
    as_user(ANIKA)
    assert client.patch(f'/tasks/{tid}/status', json={'status': 'done'}).status_code == 200
    risks = fake_db.data['meetings/m1']['risks']
    assert risks[0]['status'] == 'resolved' and 'Anika Rao' in risks[0]['resolved_by'] and risks[1]['status'] == 'mitigating'
    assert client.patch(f'/tasks/{tid}/status', json={'status': 'in_progress'}).status_code == 200
    assert fake_db.data['meetings/m1']['risks'][0]['status'] == 'mitigating'
    assert client.patch(f'/tasks/{tid}/progress', json={'progress': 100}).status_code == 200   # finishing by progress counts too
    assert fake_db.data['meetings/m1']['risks'][0]['status'] == 'resolved'


def test_a_task_named_after_a_risk_still_resolves_it_without_a_stored_link(fake_db):
    fake_db.data['meetings/m1']['risks'] = [{'title': 'Sensor noise', 'status': 'mitigating'}]
    fake_db.data['tasks/t1']['title'] = 'Mitigate: Sensor noise'
    as_user(ANIKA)
    assert client.patch('/tasks/t1/status', json={'status': 'done'}).status_code == 200
    assert fake_db.data['meetings/m1']['risks'][0]['status'] == 'resolved'


def test_a_plan_waiting_for_approval_notifies_the_uploader_and_the_team_manager(fake_db):
    fake_db.data['meetings/m2'] = {'companyId': CO, 'status': 'awaiting_approval', 'teamManagerId': 'mgrA', 'uploadedBy': 'owner',
                                   'title': 'Roadmap', 'date': NOW - timedelta(days=20), 'transcript': 'x', 'memberUids': ['anika'], 'run': {}}
    for user in (MGR, OWNER):   # the team manager, and the uploader (who is a different person)
        as_user(user)
        item = next(i for i in client.get('/notifications').json()['items'] if i['kind'] == 'approval')
        assert item['id'] == 'approval:m2' and item['link'] == '/meeting/m2' and 'Roadmap' in item['body'] and item['severity'] == 'warning'
    other_manager = {'uid': 'mgrB', 'name': 'Bea Beta', 'role': 'manager', 'companyId': CO}
    for user in (ANIKA, other_manager):
        as_user(user)
        assert not any(i['kind'] == 'approval' for i in client.get('/notifications').json()['items'])
    fake_db.data['meetings/m2']['status'] = 'completed'   # once approved it is gone
    as_user(MGR)
    assert not any(i['kind'] == 'approval' for i in client.get('/notifications').json()['items'])


def test_export_csv_lists_visible_tasks():
    as_user(MGR)
    r = client.get('/analytics/export')
    assert r.status_code == 200 and r.headers['content-type'].startswith('text/csv')
    lines = r.text.strip().splitlines()
    assert lines[0].startswith('meeting,meeting_date,task,assignee') and 'Ship page' in lines[1]
    as_user(ANIKA)
    assert client.get('/analytics/export').status_code == 403


def test_weekly_series_and_oldest_overdue():
    today = date(2026, 10, 7)   # a Wednesday
    monday = datetime(2026, 10, 5, 12, tzinfo=timezone.utc)
    ts = [{'createdAt': monday, 'completedAt': monday + timedelta(days=1)},
          {'createdAt': monday - timedelta(days=7)},
          {'createdAt': monday - timedelta(days=60)}]
    weeks = an.weekly_series(ts, today)
    assert len(weeks) == 6 and weeks[-1] == {'week': '2026-10-05', 'created': 1, 'completed': 1}
    assert weeks[-2]['created'] == 1
    late = an.oldest_overdue([{'title': 'A', 'deadline_date': '2026-10-01', 'status': 'pending'},
                              {'title': 'B', 'deadline_date': '2026-09-20', 'status': 'pending'}], today)
    assert late == {'title': 'B', 'daysLate': 17, 'meetingId': None}


def test_upload_stores_people_and_estimates_duration(fake_db, monkeypatch):
    monkeypatch.setattr(runner, 'start_run', lambda *a, **k: None)   # no agent in this test
    as_user(MGR)
    body = {'title': 'Plan', 'participants': [{'name': 'Anika Rao'}, {'name': 'Guest Person'}], 'transcript': 'word ' * 700}
    mid = client.post('/meetings/upload-transcript', json=body).json()['meeting_id']
    m = fake_db.data[f'meetings/{mid}']
    assert m['participantNames'] == ['Anika Rao', 'Guest Person'] and m['durationMinutes'] == 5 and m['durationEstimated']
    mid = client.post('/meetings/upload-transcript', json={**body, 'duration_minutes': 42}).json()['meeting_id']
    assert fake_db.data[f'meetings/{mid}']['durationMinutes'] == 42
    listed = next(x for x in client.get('/meetings/').json() if x['id'] == mid)
    assert listed['duration_minutes'] == 42 and listed['participant_names'] == ['Anika Rao', 'Guest Person']


# ── CSV export safety, done means 100% ───────────────────────────────────────

def test_export_cells_cannot_start_a_formula(fake_db):
    fake_db.data['tasks/t1'].update(title='=HYPERLINK("http://x","y")', assigned_to='@anika', evidence_quote='-2+3', progress=40)
    fake_db.data['meetings/m1']['title'] = '+Sync'
    fake_db.data['tasks/t1']['validatedBy'] = '\tTabbed'
    as_user(MGR)
    row = next(csv.DictReader(io.StringIO(client.get('/analytics/export').text)))
    assert row['task'] == '\'=HYPERLINK("http://x","y")'
    assert (row['assignee'], row['evidence_quote'], row['meeting'], row['approved_by']) == ("'@anika", "'-2+3", "'+Sync", "'\tTabbed")
    assert row['progress'] == '40' and row['status'] == 'pending'


def test_marking_a_task_done_sets_full_progress_and_reopening_clears_it(fake_db):
    task(fake_db)['progress'] = 50
    as_user(ANIKA)
    assert client.patch('/tasks/t1/status', json={'status': 'done'}).status_code == 200
    assert task(fake_db)['progress'] == 100
    assert client.patch('/tasks/t1/status', json={'status': 'pending'}).status_code == 200   # the Reopen button
    assert task(fake_db)['progress'] == 0 and 'completedAt' not in task(fake_db)


def test_reporting_less_than_full_progress_reopens_a_done_task(fake_db):
    as_user(ANIKA)
    client.patch('/tasks/t1/progress', json={'progress': 100})
    assert task(fake_db)['status'] == 'done'
    assert client.patch('/tasks/t1/progress', json={'progress': 50}).json()['status'] == 'in_progress'
    assert task(fake_db)['status'] == 'in_progress' and task(fake_db)['progress'] == 50 and 'completedAt' not in task(fake_db)
