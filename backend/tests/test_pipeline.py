from datetime import datetime, timezone

from agent.deterministic import confidence_score, quote_in_transcript, resolve_deadline, resolve_owner, task_doc_id

MEETING = datetime(2026, 9, 30, 10, 0, tzinfo=timezone.utc)  # a Wednesday
TEAM = [
    {'uid': 'u1', 'name': 'Priya Sharma', 'role': 'pm'},
    {'uid': 'u2', 'name': 'Rahul Verma', 'role': 'employee'},
    {'uid': 'u3', 'name': 'Rahul Gupta', 'role': 'employee'},
    {'uid': 'u4', 'name': 'Anika Rao', 'role': 'employee'},
]
TRANSCRIPT = """Priya: Anika, can you finish the pricing page redesign by Friday?
Anika: Yes, I'll have the pricing page done by Friday.
Priya: We decided to launch the beta on October 15.
Rahul Verma: One risk is that the payments API might not be ready in time."""


def test_quote_matches_verbatim_and_small_drift():
    assert quote_in_transcript("I'll have the pricing page done by Friday", TRANSCRIPT)
    assert quote_in_transcript("ill have the pricing page done by friday!", TRANSCRIPT)
    assert not quote_in_transcript("We agreed to hire three more engineers", TRANSCRIPT)
    assert not quote_in_transcript("yes", TRANSCRIPT)


def test_resolve_deadline_is_relative_to_meeting_date():
    assert resolve_deadline('by Friday', MEETING) == '2026-10-02'
    assert resolve_deadline('EOD', MEETING) == '2026-09-30'
    assert resolve_deadline('end of week', MEETING) == '2026-10-02'
    assert resolve_deadline('end of the month', MEETING) == '2026-09-30'
    assert resolve_deadline('October 15', MEETING) == '2026-10-15'
    assert resolve_deadline('in 2 weeks', MEETING) == '2026-10-14'
    assert resolve_deadline('not specified', MEETING) is None
    assert resolve_deadline('next sprint', MEETING) is None


def test_resolve_owner_exact_then_unique_first_name():
    assert resolve_owner('Priya Sharma', TEAM)['uid'] == 'u1'
    assert resolve_owner('anika', TEAM)['uid'] == 'u4'
    assert resolve_owner('Rahul', TEAM) is None  # ambiguous
    assert resolve_owner('Rahul Gupta', TEAM)['uid'] == 'u3'
    assert resolve_owner('unassigned', TEAM) is None
    assert resolve_owner('Someone Else', TEAM) is None


def test_confidence_rubric():
    full = confidence_score(title='Ship pricing page redesign', description='Complete and ship the new pricing page',
                            owner_resolved=True, owner_named=True, deadline_resolved=True, grounded=True)
    assert full == 100
    vague = confidence_score(title='Stuff', description='', owner_resolved=False, owner_named=False,
                             deadline_resolved=False, grounded=True)
    assert vague == 25


def test_task_ids_are_stable():
    assert task_doc_id('m1', 'Ship it') == task_doc_id('m1', '  ship it ')
    assert task_doc_id('m1', 'Ship it') != task_doc_id('m2', 'Ship it')
