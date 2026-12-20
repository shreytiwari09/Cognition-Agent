"""The meeting date on upload, the summary and tasks of each meeting row, and GET /analytics/team-work."""
from datetime import datetime, timedelta, timezone

from routes import analytics, extension, meetings
from tests.helpers import CO, MGR, OWNER, PRIYA, UPLOAD, as_user, env, meeting_doc, script_run, upload, wait_for_status  # noqa: F401


def today():
    return datetime.now(timezone.utc).date()


def test_the_meeting_date_is_stored_and_spoken_deadlines_are_resolved_from_it(env):
    script_run(env)
    mid = upload(env, meeting_date="2026-03-02")   # a Monday
    wait_for_status(env, mid, "awaiting_approval")
    assert meeting_doc(env, mid)["date"] == datetime(2026, 3, 2, tzinfo=timezone.utc)
    assert meeting_doc(env, mid)["createdAt"].date() == today()
    assert meeting_doc(env, mid)["plan"]["actions"][0]["deadline"] == "2026-03-06"   # "by Friday"


def test_a_meeting_date_in_the_future_or_malformed_is_refused(env):
    as_user(MGR)
    for bad in ((today() + timedelta(days=2)).isoformat(), "02-03-2026", "2026-02-30", "20260302", "1900-01-01"):
        r = env.client.post("/meetings/upload-transcript", json={**UPLOAD, "meeting_date": bad})
        assert r.status_code == 400, (bad, r.text)
    assert not [p for p in env.db.data if p.startswith("users/") and "runQuota" in env.db.data[p]]   # no run was charged


def test_one_day_ahead_is_allowed_and_no_date_means_now(env):
    script_run(env)
    mid = upload(env, meeting_date=(today() + timedelta(days=1)).isoformat())
    wait_for_status(env, mid, "awaiting_approval")
    script_run(env)
    mid = upload(env)
    wait_for_status(env, mid, "awaiting_approval")
    assert meeting_doc(env, mid)["date"].date() == today()


def test_the_extension_upload_takes_the_meeting_date(env):
    env.monkeypatch.setattr(extension.limiter, "enabled", False)
    script_run(env)
    from main import app
    app.dependency_overrides[extension.get_extension_user] = lambda: MGR
    r = env.client.post("/extension/meetings", json={**UPLOAD, "meeting_date": "2026-03-02"})
    assert r.status_code == 200, r.text
    wait_for_status(env, r.json()["meeting_id"], "awaiting_approval")
    assert meeting_doc(env, r.json()["meeting_id"])["date"].date().isoformat() == "2026-03-02"


def test_a_backdated_upload_is_still_news(env):
    script_run(env)
    mid = upload(env, meeting_date="2026-03-02")
    wait_for_status(env, mid, "awaiting_approval")
    env.db.data[f"meetings/{mid}"]["status"] = "failed"
    as_user(MGR)
    assert f"failed:{mid}" in [i["id"] for i in env.client.get("/notifications").json()["items"]]


def seed_views(env):
    env.monkeypatch.setattr(analytics, "db", env.db)
    mom = ("## Executive Summary\nThe team **agreed** on the `pricing` launch.\n- Priya takes the copy.\n\n"
           "## Key Decisions\n- Launch.")
    base = {"companyId": CO, "status": "completed", "uploadedBy": "mgrA", "teamManagerId": "mgrA", "memberUids": ["priya"]}
    env.db.data["meetings/m1"] = {**base, "title": "Pricing", "mom": mom, "date": datetime(2026, 3, 2, tzinfo=timezone.utc)}
    env.db.data["meetings/m2"] = {**base, "title": "Later", "date": datetime(2026, 3, 9, tzinfo=timezone.utc), "memberUids": []}
    env.db.data.pop("meetings/mDone")
    task = {"companyId": CO, "meeting_id": "m1", "teamManagerId": "mgrA", "validated": "approved", "status": "pending"}
    env.db.data.update({
        "tasks/t1": {**task, "title": "Copy", "owner_uid": "priya", "assigned_to": "priya shah", "acceptance": "accepted",
                     "deadline": "2020-01-01", "deadline_date": "2020-01-01", "progress": 40},
        "tasks/t2": {**task, "title": "API", "owner_uid": "rahul", "assigned_to": "rahul mehta", "acceptance": "declined",
                     "declineReason": "On leave", "deadline": "next sprint"},
        "tasks/t3": {**task, "title": "Old name only", "assigned_to": "priya shah", "status": "done"},
        "tasks/t4": {**task, "title": "Rejected", "owner_uid": "priya", "validated": "rejected"},
        "tasks/t5": {**task, "title": "Other team", "owner_uid": "owner", "assigned_to": "olivia owner", "teamManagerId": "x"},
    })


def test_meeting_rows_carry_a_plain_summary_and_the_tasks_the_caller_may_see(env):
    seed_views(env)
    as_user(MGR)
    rows = {m["id"]: m for m in env.client.get("/meetings/").json()}
    assert list(rows) == ["m2", "m1"]
    assert rows["m2"]["summary"] == "" and rows["m2"]["tasks"] == []
    assert rows["m1"]["summary"] == "The team agreed on the pricing launch. Priya takes the copy."
    tasks = {t["id"]: t for t in rows["m1"]["tasks"]}
    assert sorted(tasks) == ["t1", "t2", "t3"]   # not the rejected one, not another team's
    assert tasks["t1"] == {"id": "t1", "title": "Copy", "owner_name": "Priya Shah", "status": "pending",
                           "acceptance": "accepted", "deadline": "2020-01-01"}
    assert tasks["t2"]["deadline"] is None and tasks["t3"]["owner_name"] == "Priya Shah" and tasks["t3"]["acceptance"] is None

    as_user(PRIYA)
    rows = env.client.get("/meetings/").json()
    assert sorted(t["id"] for t in rows[0]["tasks"]) == ["t1", "t3"]   # an employee sees only their own


def test_the_summary_is_cut_short():
    assert len(meetings._summary("## Executive Summary\n" + "word " * 200)) == meetings.SUMMARY_MAX
    assert meetings._summary("## Summary\nsomething") == "" and meetings._summary(None) == ""


def test_team_work_lists_each_persons_tasks(env):
    seed_views(env)
    as_user(MGR)
    members = env.client.get("/analytics/team-work").json()["members"]
    assert [m["uid"] for m in members] == ["priya", "rahul"]   # the manager's own team, by name
    priya = members[0]
    assert {k: priya[k] for k in ("name", "role", "job_title", "department", "manager_id")} == \
        {"name": "Priya Shah", "role": "employee", "job_title": "Designer", "department": "", "manager_id": "mgrA"}
    assert [t["id"] for t in priya["tasks"]] == ["t1", "t3"]
    assert priya["tasks"][0] == {"id": "t1", "title": "Copy", "meeting_id": "m1", "meeting_title": "Pricing",
                                 "deadline": "2020-01-01", "status": "pending", "progress": 40, "acceptance": "accepted",
                                 "decline_reason": None, "overdue": True}
    declined = members[1]["tasks"][0]
    assert (declined["acceptance"], declined["decline_reason"], declined["deadline"], declined["overdue"]) == \
        ("declined", "On leave", None, False)

    as_user(OWNER)
    members = env.client.get("/analytics/team-work").json()["members"]
    assert sorted(m["uid"] for m in members) == ["mgrA", "owner", "priya", "rahul"]   # everyone in this company only
    assert [t["id"] for t in next(m for m in members if m["uid"] == "owner")["tasks"]] == ["t5"]

    as_user(PRIYA)
    assert env.client.get("/analytics/team-work").status_code == 403
