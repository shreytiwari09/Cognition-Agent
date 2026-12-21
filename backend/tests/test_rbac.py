"""Owner → Manager → Team: who can invite, see and manage what."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import access
import auth_middleware
from agent import runner
from main import app
from routes import analytics as analytics_routes, companies, meetings, tasks
from tests.fake_firestore import FakeDb

NOW = datetime.now(timezone.utc)
CO = 'co_1'

OWNER = {'uid': 'owner', 'name': 'Olivia Owner', 'role': 'pm', 'companyId': CO}
MGR_A = {'uid': 'mgrA', 'name': 'Alan Alpha', 'role': 'manager', 'companyId': CO}
MGR_B = {'uid': 'mgrB', 'name': 'Bea Beta', 'role': 'manager', 'companyId': CO}
EMP_A = {'uid': 'empA', 'name': 'Anika Rao', 'role': 'employee', 'companyId': CO, 'managerId': 'mgrA'}
EMP_B = {'uid': 'empB', 'name': 'Rahul Verma', 'role': 'employee', 'companyId': CO, 'managerId': 'mgrB'}
NEWBIE = {'uid': 'new', 'name': 'Nina New', 'email': 'nina@example.com'}
OUTSIDER = {'uid': 'out', 'name': 'Eve Else', 'role': 'pm', 'companyId': 'co_2'}


def seed():
    data = {f"users/{u['uid']}": {k: v for k, v in u.items() if k != 'uid'}
            for u in (OWNER, MGR_A, MGR_B, EMP_A, EMP_B, NEWBIE, OUTSIDER)}
    data[f'companies/{CO}'] = {'name': 'Acme', 'createdBy': 'owner'}
    base = dict(companyId=CO, status='completed', title='Sync', department='IT', date=NOW, transcript='SECRET TRANSCRIPT',
                mom='## Executive Summary\nHi', decisions=[{'title': 'd'}], risks=[], audit={'summary': 'x', 'findings': []})
    data['meetings/mA'] = {**base, 'teamManagerId': 'mgrA', 'uploadedBy': 'mgrA', 'memberUids': ['empA']}
    data['meetings/mB'] = {**base, 'teamManagerId': 'mgrB', 'uploadedBy': 'mgrB', 'memberUids': ['empB']}
    data['meetings/mAll'] = {**base, 'teamManagerId': None, 'uploadedBy': 'owner', 'memberUids': []}
    data['meetings/mOld'] = {**base, 'uploadedBy': 'owner', 'memberUids': []}  # created before teams existed
    data['meetings/mA/logs/l1'] = {'agent': 'System', 'action': 'secret log', 'timestamp': NOW}
    data['meetings/mA/participants/p1'] = {'name': 'Anika Rao', 'role': 'employee'}
    data['tasks/tA1'] = dict(companyId=CO, meeting_id='mA', title='A task', assigned_to='anika rao', owner_uid='empA',
                             teamManagerId='mgrA', status='pending', validated='pending')
    data['tasks/tA2'] = dict(companyId=CO, meeting_id='mA', title='A other', assigned_to='alan alpha', owner_uid='mgrA',
                             teamManagerId='mgrA', status='pending', validated='pending')
    data['tasks/tB1'] = dict(companyId=CO, meeting_id='mB', title='B task', assigned_to='rahul verma', owner_uid='empB',
                             teamManagerId='mgrB', status='pending', validated='pending')
    return data


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    fake = FakeDb(seed())
    for module in (companies, meetings, tasks, access, auth_middleware, analytics_routes):
        monkeypatch.setattr(module, 'db', fake)
    monkeypatch.setattr(runner, 'start_run', lambda *a, **k: None)   # no agent in these tests
    monkeypatch.setattr(companies.limiter, 'enabled', False)  # the 5/minute join limit would trip across tests
    yield fake
    app.dependency_overrides.clear()


PERSON = {'full_name': 'Nina New', 'job_title': 'Designer'}
COMPANY = {**PERSON, 'name': 'Globex', 'industry': 'Software', 'size': '11-50', 'country': 'India'}

client = TestClient(app)


def as_user(user):
    app.dependency_overrides[auth_middleware.get_current_profile] = lambda: user


def users(db, uid):
    return db.data[f'users/{uid}']


# ── Registration and invites ──────────────────────────────────────────────────

def test_registering_a_company_makes_you_its_owner(fake_db):
    as_user({**NEWBIE})
    r = client.post('/companies', json=COMPANY)
    assert r.status_code == 200 and r.json()['role'] == 'pm'
    assert users(fake_db, 'new')['role'] == 'pm' and users(fake_db, 'new')['companyId'] == r.json()['companyId']
    assert 'inviteCode' not in fake_db.data[f"companies/{r.json()['companyId']}"]


def test_owner_invites_managers_and_managers_invite_their_team(fake_db):
    as_user(OWNER)
    manager_invite = client.post('/companies/invites', json={'role': 'manager'}).json()
    assert manager_invite['role'] == 'manager' and manager_invite['managerId'] is None

    as_user(MGR_A)
    employee_invite = client.post('/companies/invites', json={'role': 'employee'}).json()
    assert employee_invite['managerId'] == 'mgrA'          # always their own team
    assert client.post('/companies/invites', json={'role': 'manager'}).status_code == 403
    assert [i['code'] for i in client.get('/companies/invites').json()] == [employee_invite['code']]  # only their own


def test_joining_with_a_manager_invite_makes_you_a_manager(fake_db):
    as_user(OWNER)
    code = client.post('/companies/invites', json={'role': 'manager'}).json()['code']
    as_user({**NEWBIE})
    r = client.post('/companies/join', json={**PERSON, 'invite_code': code})
    assert r.status_code == 200 and r.json()['role'] == 'manager'
    assert 'managerId' not in users(fake_db, 'new')
    assert fake_db.data[f'invites/{code}']['uses'] == 1


def test_joining_a_team_invite_places_you_in_that_managers_team(fake_db):
    as_user(MGR_A)
    code = client.post('/companies/invites', json={'role': 'employee'}).json()['code']
    as_user({**NEWBIE})
    assert client.post('/companies/join', json={**PERSON, 'invite_code': code.lower()}).json()['role'] == 'employee'
    assert users(fake_db, 'new')['managerId'] == 'mgrA'


def test_team_invite_still_works_if_the_manager_left(fake_db):
    as_user(MGR_A)
    code = client.post('/companies/invites', json={'role': 'employee'}).json()['code']
    users(fake_db, 'mgrA')['role'] = 'employee'
    as_user({**NEWBIE})
    assert client.post('/companies/join', json={**PERSON, 'invite_code': code}).status_code == 200
    assert 'managerId' not in users(fake_db, 'new')


def test_bad_invites_are_rejected(fake_db):
    fake_db.data['invites/OLD1'] = {'companyId': CO, 'role': 'employee', 'managerId': None, 'uses': 0, 'maxUses': 5,
                                   'expiresAt': NOW - timedelta(days=1)}
    fake_db.data['invites/FULL'] = {'companyId': CO, 'role': 'employee', 'managerId': None, 'uses': 5, 'maxUses': 5,
                                    'expiresAt': NOW + timedelta(days=1)}
    as_user({**NEWBIE})
    assert client.post('/companies/join', json={**PERSON, 'invite_code': 'OLD1'}).status_code == 400
    assert client.post('/companies/join', json={**PERSON, 'invite_code': 'FULL'}).status_code == 400
    assert client.post('/companies/join', json={**PERSON, 'invite_code': 'NOPE1234'}).status_code == 404


def test_legacy_company_code_joins_as_unassigned_employee(fake_db):
    fake_db.data[f'companies/{CO}']['inviteCode'] = 'LEGACY'
    as_user({**NEWBIE})
    r = client.post('/companies/join', json={**PERSON, 'invite_code': 'LEGACY'})
    assert r.status_code == 200 and r.json()['role'] == 'employee'


def test_revoking_invites(fake_db):
    as_user(MGR_A)
    code = client.post('/companies/invites', json={'role': 'employee'}).json()['code']
    as_user(MGR_B)
    assert client.delete(f'/companies/invites/{code}').status_code == 403
    as_user(OWNER)
    assert client.delete(f'/companies/invites/{code}').status_code == 200
    assert f'invites/{code}' not in fake_db.data


# ── Team management ───────────────────────────────────────────────────────────

def test_managers_only_see_their_own_team(fake_db):
    as_user(MGR_A)
    assert {m['uid'] for m in client.get('/companies/team').json()} == {'mgrA', 'empA'}
    as_user(OWNER)
    assert {m['uid'] for m in client.get('/companies/team').json()} == {'owner', 'mgrA', 'mgrB', 'empA', 'empB'}


def test_every_member_can_see_who_is_on_the_team_but_not_their_emails_or_other_companies(fake_db):
    as_user(EMP_A)
    people = client.get('/companies/directory').json()
    assert {p['uid'] for p in people} == {'owner', 'mgrA', 'mgrB', 'empA', 'empB'}
    assert all('email' not in p and 'tasks' not in p for p in people)
    assert next(p for p in people if p['uid'] == 'empA')['managerId'] == 'mgrA'
    assert [p['role'] for p in people][:3] == ['pm', 'manager', 'manager']   # owner first, then managers


def test_only_owners_change_roles_and_owners_are_untouchable(fake_db):
    as_user(OWNER)
    assert client.patch('/companies/team/empA/role', json={'role': 'manager'}).status_code == 200
    assert users(fake_db, 'empA')['role'] == 'manager' and 'managerId' not in users(fake_db, 'empA')
    users(fake_db, 'mgrB')['role'] = 'pm'
    assert client.patch('/companies/team/mgrB/role', json={'role': 'employee'}).status_code == 403
    as_user(MGR_A)
    assert client.patch('/companies/team/empB/role', json={'role': 'manager'}).status_code == 403


def test_demoting_a_manager_releases_their_team(fake_db):
    as_user(OWNER)
    client.patch('/companies/team/mgrA/role', json={'role': 'employee'})
    assert 'managerId' not in users(fake_db, 'empA')


def test_owner_moves_employees_between_teams(fake_db):
    as_user(OWNER)
    assert client.patch('/companies/team/empA/manager', json={'manager_id': 'mgrB'}).status_code == 200
    assert users(fake_db, 'empA')['managerId'] == 'mgrB'
    assert client.patch('/companies/team/empA/manager', json={'manager_id': 'empB'}).status_code == 400  # not a manager
    assert client.patch('/companies/team/mgrB/manager', json={'manager_id': 'mgrA'}).status_code == 400  # not an employee
    as_user(MGR_A)
    assert client.patch('/companies/team/empB/manager', json={'manager_id': 'mgrA'}).status_code == 403


def test_removal_rules(fake_db):
    as_user(MGR_A)
    assert client.delete('/companies/team/empB').status_code == 403     # someone else's team
    assert client.delete('/companies/team/mgrB').status_code == 403
    assert client.delete('/companies/team/owner').status_code == 403
    assert client.delete('/companies/team/empA').status_code == 200     # their own report
    assert 'companyId' not in users(fake_db, 'empA')
    as_user(OWNER)
    assert client.delete('/companies/team/mgrB').status_code == 200
    assert 'managerId' not in users(fake_db, 'empB')                    # team released
    users(fake_db, 'mgrA')['role'] = 'pm'
    assert client.delete('/companies/team/mgrA').status_code == 403     # owners cannot be removed


# ── Meetings: who sees what ───────────────────────────────────────────────────

def ids(response):
    return {m['id'] for m in response.json()}


def test_meeting_lists_are_scoped_by_role(fake_db):
    as_user(OWNER)
    assert ids(client.get('/meetings/')) == {'mA', 'mB', 'mAll', 'mOld'}
    as_user(MGR_A)
    assert ids(client.get('/meetings/')) == {'mA', 'mOld'}          # own team + pre-teams meetings
    as_user(EMP_A)
    listed = client.get('/meetings/').json()
    assert {m['id'] for m in listed} == {'mA'}
    assert listed[0]['decision_count'] == 1 and listed[0]['risk_count'] == 0 and listed[0]['highlight'] is None
    as_user(EMP_B)
    assert ids(client.get('/meetings/')) == {'mB'}


def test_employee_gets_a_redacted_view_with_only_their_tasks(fake_db):
    as_user(EMP_A)
    r = client.get('/meetings/mA')
    body = r.json()
    assert r.status_code == 200 and body['view'] == 'member'
    assert body['transcript'] is None and body['logs'] == [] and body['audit'] is None
    assert body['mom'].startswith('## Executive') and body['decisions']
    assert [t['id'] for t in body['tasks']] == ['tA1']             # not their manager's task


def test_employee_cannot_open_other_meetings_logs_or_chat(fake_db):
    as_user(EMP_A)
    assert client.get('/meetings/mB').status_code == 403
    assert client.get('/meetings/mAll').status_code == 403
    assert client.get('/meetings/mA/logs').status_code == 403
    assert client.post('/meetings/mA/chat', json={'message': 'what was said?'}).status_code == 403
    assert client.post('/meetings/mA/regenerate-summary').status_code == 403


def test_manager_has_full_access_to_their_team_only(fake_db):
    as_user(MGR_A)
    body = client.get('/meetings/mA').json()
    assert body['view'] == 'full' and body['transcript'] == 'SECRET TRANSCRIPT' and body['audit']
    assert {t['id'] for t in body['tasks']} == {'tA1', 'tA2'}
    assert client.get('/meetings/mA/logs').status_code == 200
    assert client.get('/meetings/mB').status_code == 403
    assert client.get('/meetings/mAll').status_code == 403


def test_manager_who_attended_another_teams_meeting_is_only_a_participant(fake_db):
    fake_db.data['meetings/mB']['memberUids'].append('mgrA')
    as_user(MGR_A)
    body = client.get('/meetings/mB').json()
    assert body['view'] == 'member' and body['transcript'] is None


def test_owner_sees_everything_and_other_companies_nothing(fake_db):
    as_user(OWNER)
    assert client.get('/meetings/mB').json()['view'] == 'full'
    as_user(OUTSIDER)
    assert client.get('/meetings/mA').status_code == 403


def test_uploads_are_assigned_to_the_right_team(fake_db):
    body = {'title': 'Weekly', 'participants': [{'name': 'Anika Rao'}, {'name': 'Someone Unknown'}], 'transcript': 'x' * 40}
    as_user(MGR_A)
    meeting_id = client.post('/meetings/upload-transcript', json={**body, 'team_manager_id': 'mgrB'}).json()['meeting_id']
    saved = fake_db.data[f'meetings/{meeting_id}']
    assert saved['teamManagerId'] == 'mgrA'                          # a manager cannot upload into another team
    assert saved['memberUids'] == ['empA']                           # participants matched to real members

    as_user(OWNER)
    meeting_id = client.post('/meetings/upload-transcript', json={**body, 'team_manager_id': 'mgrB'}).json()['meeting_id']
    assert fake_db.data[f'meetings/{meeting_id}']['teamManagerId'] == 'mgrB'
    assert client.post('/meetings/upload-transcript', json={**body, 'team_manager_id': 'empA'}).status_code == 400
    as_user(EMP_A)
    assert client.post('/meetings/upload-transcript', json=body).status_code == 403


# ── Tasks ─────────────────────────────────────────────────────────────────────

def test_task_lists_are_scoped(fake_db):
    def task_ids(user):
        as_user(user)
        return {t['id'] for t in client.get('/tasks/').json()}
    assert task_ids(OWNER) == {'tA1', 'tA2', 'tB1'}
    assert task_ids(MGR_A) == {'tA1', 'tA2'}
    assert task_ids(EMP_A) == {'tA1'}
    assert task_ids(EMP_B) == {'tB1'}


def test_managers_approve_only_their_teams_tasks(fake_db):
    as_user(MGR_A)
    assert client.post('/tasks/tA1/validate', json={'validated': 'approved'}).status_code == 200
    assert fake_db.data['tasks/tA1']['validated'] == 'approved'
    assert client.post('/tasks/tB1/validate', json={'validated': 'approved'}).status_code == 403
    as_user(OWNER)
    assert client.post('/tasks/tB1/validate', json={'validated': 'rejected'}).status_code == 200
    as_user(EMP_A)
    assert client.post('/tasks/tA1/validate', json={'validated': 'approved'}).status_code == 403


def test_status_updates_follow_ownership_and_team(fake_db):
    as_user(EMP_A)
    assert client.patch('/tasks/tA1/status', json={'status': 'done'}).status_code == 200
    assert client.patch('/tasks/tA2/status', json={'status': 'done'}).status_code == 403   # manager's task
    assert client.patch('/tasks/tB1/status', json={'status': 'done'}).status_code == 403   # other team
    as_user(MGR_A)
    assert client.patch('/tasks/tA1/status', json={'status': 'escalated'}).status_code == 200
    assert client.patch('/tasks/tB1/status', json={'status': 'done'}).status_code == 403


# ── The access rules on their own ─────────────────────────────────────────────

def test_meeting_view_rules():
    me = {**MGR_A}
    assert access.meeting_view(me, {'companyId': 'other'}) is None
    assert access.meeting_view(me, {'companyId': CO, 'teamManagerId': 'mgrB', 'memberUids': []}) is None
    assert access.meeting_view(me, {'companyId': CO}) == access.FULL                 # legacy
    assert access.meeting_view(me, {'companyId': CO, 'teamManagerId': None, 'memberUids': []}) is None  # owner-only
    assert access.meeting_view(me, {'companyId': CO, 'teamManagerId': None, 'uploadedBy': 'mgrA'}) == access.FULL


# ── Onboarding details and invite preview ─────────────────────────────────────

def test_registration_stores_owner_and_company_details(fake_db):
    as_user({**NEWBIE})
    body = {**COMPANY, 'full_name': 'Nina Newton', 'job_title': 'CEO', 'phone': '+91 98765 43210', 'website': 'globex.io'}
    company_id = client.post('/companies', json=body).json()['companyId']
    user = users(fake_db, 'new')
    assert (user['name'], user['jobTitle'], user['phone'], user['role']) == ('Nina Newton', 'CEO', '+91 98765 43210', 'pm')
    company = fake_db.data[f'companies/{company_id}']
    assert (company['industry'], company['size'], company['country'], company['website']) == ('Software', '11-50', 'India', 'globex.io')


def test_registration_requires_full_details():
    as_user({**NEWBIE})
    assert client.post('/companies', json={'name': 'Globex'}).status_code == 422
    assert client.post('/companies', json={**COMPANY, 'size': 'huge'}).status_code == 422
    assert client.post('/companies/join', json={'invite_code': 'ABCD1234'}).status_code == 422


def test_preview_shows_company_role_and_team_without_joining(fake_db):
    as_user(MGR_A)
    code = client.post('/companies/invites', json={'role': 'employee'}).json()['code']
    as_user({**NEWBIE})
    assert client.get('/companies/invite-preview', params={'code': code.lower()}).json() == \
        {'companyName': 'Acme', 'role': 'employee', 'managerName': 'Alan Alpha'}
    assert 'companyId' not in users(fake_db, 'new')                 # previewing doesn't join
    assert fake_db.data[f'invites/{code}']['uses'] == 0
    assert client.get('/companies/invite-preview', params={'code': 'NOPE1234'}).status_code == 404


def test_joining_stores_the_persons_details(fake_db):
    as_user(OWNER)
    code = client.post('/companies/invites', json={'role': 'manager'}).json()['code']
    as_user({**NEWBIE})
    body = {'invite_code': code, 'full_name': 'Nina Newton', 'job_title': 'Engineering Manager', 'department': 'Platform'}
    assert client.post('/companies/join', json=body).json()['role'] == 'manager'
    user = users(fake_db, 'new')
    assert (user['name'], user['jobTitle'], user['department']) == ('Nina Newton', 'Engineering Manager', 'Platform')
    as_user(OWNER)
    joined = next(m for m in client.get('/companies/team').json() if m['uid'] == 'new')
    assert joined['jobTitle'] == 'Engineering Manager' and joined['department'] == 'Platform'


def test_members_cannot_preview_invites():
    as_user(EMP_A)
    assert client.get('/companies/invite-preview', params={'code': 'ABCD1234'}).status_code == 409


# ── Name-only tasks, removed members, rate limits ────────────────────────────

def test_a_name_only_task_belongs_to_nobody_when_two_people_share_the_name(fake_db):
    old = dict(companyId=CO, meeting_id='mA', title='Old task', assigned_to='anika rao', status='pending', acceptance='pending',
               teamManagerId='mgrA', validated='approved')
    fake_db.data['tasks/legacy'] = old
    fake_db.data['users/elsewhere'] = {'name': 'Anika Rao', 'role': 'employee', 'companyId': 'co_2'}   # another company does not count
    assert access.is_assignee(old, EMP_A)
    as_user(EMP_A)
    assert 'legacy' in [t['id'] for t in client.get('/tasks/mine').json()]

    twin = {'uid': 'twin', 'name': 'anika rao ', 'role': 'employee', 'companyId': CO, 'managerId': 'mgrB'}
    fake_db.data['users/twin'] = {k: v for k, v in twin.items() if k != 'uid'}
    for person in (EMP_A, twin):
        assert not access.is_assignee(old, person)
        as_user(person)
        assert 'legacy' not in [t['id'] for t in client.get('/tasks/mine').json()]
        assert 'legacy' not in [t['id'] for t in client.get('/tasks/').json()]
        assert client.patch('/tasks/legacy/acceptance', json={'accept': True}).status_code == 403
        assert not any(i['id'].endswith(':legacy') for i in client.get('/notifications').json()['items'])
    fake_db.data['tasks/legacy']['meeting_id'] = 'mA'
    as_user(OWNER)
    counted = {m['uid']: m['allTime']['assigned'] for m in client.get('/analytics/team').json()['members']}
    assert counted['empA'] == 1 and counted['twin'] == 0   # only the task that carries empA's id
    assert access.is_assignee({**old, 'owner_uid': 'empA'}, EMP_A)   # an id still decides on its own


def _invite(fake_db, code, created_at):
    fake_db.data[f'invites/{code}'] = {'companyId': CO, 'role': 'employee', 'managerId': None, 'uses': 0, 'maxUses': 5,
                                       'createdAt': created_at, 'expiresAt': NOW + timedelta(days=1)}


def test_a_removed_person_cannot_come_back_with_an_old_invite(fake_db):
    _invite(fake_db, 'OLDCODE1', NOW - timedelta(hours=1))
    fake_db.data[f'companies/{CO}']['inviteCode'] = 'LEGACY99'
    as_user(OWNER)
    assert client.delete('/companies/team/empA').status_code == 200

    removed = {'uid': 'empA', 'name': 'Anika Rao'}
    as_user(removed)
    for code in ('OLDCODE1', 'LEGACY99'):
        assert client.get(f'/companies/invite-preview?code={code}').status_code == 400
        r = client.post('/companies/join', json={**PERSON, 'invite_code': code})
        assert r.status_code == 400 and 'removed' in r.json()['detail']
    assert 'companyId' not in users(fake_db, 'empA')

    as_user({**NEWBIE})   # the old code still works for anyone else
    assert client.get('/companies/invite-preview?code=OLDCODE1').status_code == 200

    as_user(OWNER)
    fresh = client.post('/companies/invites', json={'role': 'employee'}).json()['code']
    as_user(removed)
    assert client.get(f'/companies/invite-preview?code={fresh}').status_code == 200
    assert client.post('/companies/join', json={**PERSON, 'invite_code': fresh}).status_code == 200
    assert users(fake_db, 'empA')['companyId'] == CO


def test_removing_a_manager_revokes_the_invites_they_created(fake_db):
    for code, creator, company in (('MGRCODE1', 'mgrA', CO), ('MGRCODE2', 'mgrA', CO), ('BEACODE1', 'mgrB', CO), ('ELSECODE', 'mgrA', 'co_2')):
        _invite(fake_db, code, NOW)
        fake_db.data[f'invites/{code}'].update(createdBy=creator, companyId=company)
    as_user(OWNER)
    assert client.delete('/companies/team/mgrA').status_code == 200
    assert sorted(k for k in fake_db.data if k.startswith('invites/')) == ['invites/BEACODE1', 'invites/ELSECODE']
    as_user(NEWBIE)
    assert client.get('/companies/invite-preview?code=MGRCODE1').status_code == 404


def test_participants_are_matched_leniently_only_for_who_may_open_the_meeting():
    from agent.deterministic import resolve_owner, resolve_participant
    team = [{'uid': 'p1', 'name': 'Priya Shah'}, {'uid': 'a1', 'name': 'Arjun Mehta'}, {'uid': 'a2', 'name': 'Arjun Kumar'},
            {'uid': 's1', 'name': 'Sam Lee'}, {'uid': 's2', 'name': 'Sam Long'}]
    assert resolve_participant('Priya S.', team)['uid'] == 'p1' and resolve_participant('priya s', team)['uid'] == 'p1'
    assert resolve_participant('Priya', team)['uid'] == 'p1'          # the strict rules still apply
    assert resolve_participant('Arjun M.', team)['uid'] == 'a1'
    for name in ('Priya P.', 'Arjun', 'Sam L.', 'Priya Sharma', 'Arjun Singh', ''):
        assert resolve_participant(name, team) is None, name           # unknown, ambiguous, or a different surname
    assert resolve_owner('Priya S.', team) is None                      # task owners are never guessed


def test_a_participant_typed_with_an_initial_can_open_the_meeting(fake_db, monkeypatch):
    r = None
    as_user(MGR_A)
    r = client.post('/meetings/upload-transcript', json={'title': 'Sync', 'participants': [{'name': 'Anika R.'}, {'name': 'Rahul'}],
                                                         'transcript': 'Alan: hello everyone, this is a meeting.'})
    assert r.status_code == 200, r.text
    assert fake_db.data[f"meetings/{r.json()['meeting_id']}"]['memberUids'] == ['empA', 'empB']


def test_join_limits_are_counted_per_signed_in_user_not_per_proxy(fake_db, monkeypatch):
    monkeypatch.setattr(companies.limiter, 'enabled', True)
    companies.limiter.reset()
    try:
        preview = lambda: client.get('/companies/invite-preview?code=NOPE1234').status_code
        as_user({'uid': 'n1'})
        assert [preview() for _ in range(21)] == [404] * 20 + [429]
        as_user({'uid': 'n2'})   # same address, another person
        assert preview() == 404
    finally:
        companies.limiter.reset()


def test_every_limiter_uses_the_forwarded_address():
    from main import app as the_app
    from rate_limit import client_ip
    from routes import extension
    assert the_app.state.limiter._key_func is client_ip
    assert extension.limiter._key_func is client_ip
