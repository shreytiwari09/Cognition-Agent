"""Pure rules in agent.deterministic: the confidence rubric and the automated audit checks."""
from datetime import datetime, timezone

import pytest

from agent.deterministic import (automated_audit_checks, confidence_breakdown, confidence_score, owner_candidates,
                                 resolve_owner)

GOOD = dict(title="Ship pricing page redesign", description="Complete and ship the new pricing page",
            deadline_resolved=True, grounded=True)


@pytest.mark.parametrize("kwargs, owner_points", [
    (dict(owner_resolved=True, owner_named=True, owner_stated=True), 25),     # the meeting named a real team member
    (dict(owner_resolved=True, owner_named=False, owner_stated=False), 15),   # the agent had to infer one
    (dict(owner_resolved=True, owner_named=True, owner_stated=False), 15),
    (dict(owner_resolved=False, owner_named=True), 10),                       # a name that is not on the team
    (dict(owner_resolved=False, owner_named=False), 0),                       # nobody
])
def test_owner_points_and_the_parts_add_up_to_the_total(kwargs, owner_points):
    parts = confidence_breakdown(**GOOD, **kwargs)
    assert parts == {"clarity": 25, "owner": owner_points, "deadline": 25, "evidence": 25}
    assert confidence_score(**GOOD, **kwargs) == sum(parts.values()) == 75 + owner_points


def test_the_other_parts_of_the_rubric():
    base = dict(owner_resolved=True, owner_named=True)
    vague = confidence_breakdown(title="Stuff", description="", deadline_resolved=False, grounded=False, **base)
    assert vague == {"clarity": 0, "owner": 25, "deadline": 0, "evidence": 0}
    assert confidence_breakdown(title="Fix the login", description="short", deadline_resolved=True, grounded=True, **base)["clarity"] == 15


TITLES = ["Redo the pricing page", "Fix webhook retries", "Book the offsite venue", "Draft the hiring plan",
          "Migrate billing database", "Write onboarding guide"]


def _task(i: int, owner: str = "u1", **kw) -> dict:
    return {"title": TITLES[i], "owner_uid": owner, "assigned_to": "priya shah", "deadline_date": None, **kw}


MEETING = datetime(2026, 9, 28, 10, 0, tzinfo=timezone.utc)


def test_an_overloaded_owner_gets_an_info_finding_on_their_first_task():
    findings = automated_audit_checks([_task(i) for i in range(6)], MEETING)
    assert findings == [{"severity": "info", "category": "ownership", "task_index": 0, "source": "automated",
                         "message": "Priya Shah has been given 6 tasks from this meeting."}]
    assert automated_audit_checks([_task(i) for i in range(5)], MEETING) == []   # five is fine
    assert automated_audit_checks([_task(i, owner=f"u{i}") for i in range(6)], MEETING) == []


def test_deadline_before_the_meeting_and_duplicates_are_warnings():
    tasks = [_task(0, deadline_date="2026-09-01"), _task(1, owner="u2", title="Redo the pricing page ")]
    found = {(f["category"], f["task_index"], f["severity"]) for f in automated_audit_checks(tasks, MEETING)}
    assert found == {("deadline", 0, "warning"), ("duplicate", 1, "warning")}


TEAM = [{"uid": "a", "name": "Arjun Mehta"}, {"uid": "s", "name": "Sara Iyer"}, {"uid": "p", "name": "Priya Shah"},
        {"uid": "m", "name": "Meera Mehta"}]


def test_only_an_exact_name_or_a_first_name_on_its_own_is_matched():
    assert resolve_owner("Arjun Mehta", TEAM)["uid"] == resolve_owner("arjun", TEAM)["uid"] == "a"
    assert resolve_owner("Sara", TEAM)["uid"] == "s"
    for uncertain in ("Arjun Kumar", "Sara from design", "Mehta", "Pri"):
        assert resolve_owner(uncertain, TEAM) is None, uncertain


def test_candidates_are_the_people_a_name_could_mean():
    ids = lambda name: [m["uid"] for m in owner_candidates(name, TEAM)]
    assert ids("Arjun Kumar") == ["a"]
    assert ids("Mehta") == ["a", "m"]
    assert ids("Pri") == ["p"]
    for nobody in ("unknown", "unassigned", "", "me", "the design team", "Zoltan"):
        assert ids(nobody) == [], nobody


# A Monday: the phrases below used to collapse to the meeting date (EOD Friday) or the wrong month end (next month)
@pytest.mark.parametrize("phrase,expected", [
    ("EOD Friday", "2026-12-25"), ("EOD tomorrow", "2026-12-22"), ("end of day tomorrow", "2026-12-22"),
    ("close of business Thursday", "2026-12-24"), ("EOD", "2026-12-21"), ("end of day", "2026-12-21"),
    ("by end of today", "2026-12-21"), ("tonight", "2026-12-21"),
    ("end of the month", "2026-12-31"), ("end of next month", "2027-01-31"),
    ("end of this week", "2026-12-25"), ("end of next week", "2027-01-01"), ("by Friday", "2026-12-25"),
])
def test_spoken_deadlines_resolve_to_the_day_that_was_said(phrase, expected):
    from agent.deterministic import resolve_deadline
    assert resolve_deadline(phrase, datetime(2026, 12, 21, 10, 0)) == expected
