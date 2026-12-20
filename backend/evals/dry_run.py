"""Canned model answers for `--dry-run`: one script per case, so the whole harness can be exercised without a key.

Each script is what a plausible agent would produce (one extraction, one round of read tools, one submit_plan), played
by tests.fakes.ScriptedChatModel. The tools themselves are real and run on the seeded data, so lookups, duplicate
searches and the scoring node behave as in a live run. The numbers a dry run prints say nothing about Gemini.

Two answers are deliberately wrong (marked MISTAKE) so that the scoring has something to catch: a dry run
should never be all 100%.
"""
from langchain_core.messages import AIMessage

from agent.schemas import ActionPlan, ExtractedItem, ExtractionResult, PlannedAction
from evals.harness import task_id_of
from tests.fakes import ScriptSet, ai_calls, tool_call


def _item(type_: str, title: str, quote: str, speaker: str, owner: str = "unknown", deadline: str = "not specified",
          **extra) -> ExtractedItem:
    return ExtractedItem(type=type_, title=title, description=f"{title}, as agreed in the meeting.", owner_name=owner,
                         deadline_text=deadline, evidence_quote=quote, speaker=speaker, **extra)


def _action(i: int, kind: str, reason: str, owner: str = "unassigned", deadline: str = "not specified",
            task: str | None = None, knowledge: list[str] | None = None) -> PlannedAction:
    return PlannedAction(item_index=i, kind=kind, task_id=task_id_of(task) if task else None, owner_name=owner,
                         deadline_text=deadline, reason=reason, knowledge_used=knowledge or [])


def _plan(actions: list[PlannedAction], unknown_terms: list[str] | None = None) -> AIMessage:
    plan = ActionPlan(actions=actions, unknown_terms=unknown_terms or [], summary="Dry-run plan")
    return ai_calls(tool_call("submit_plan", plan.model_dump(), "submit1"))


def _tools(lookup: list[str] | None = None, tasks: list[str] | None = None, decisions: str | None = None) -> AIMessage:
    calls = []
    if lookup:
        calls.append(tool_call("lookup_company_knowledge", {"terms": lookup}, "c_lookup"))
    if tasks:
        calls.append(tool_call("search_open_tasks", {"queries": tasks}, "c_tasks"))
    if decisions:
        calls.append(tool_call("search_past_decisions", {"query": decisions}, "c_decisions"))
    return ai_calls(*calls)


def _weekly_sync() -> list:
    items = [
        _item("task", "Fix BMS webhook retries", "I can get the BMS webhook retry fix done before the Q3 review",
              "Arjun Mehta", "Arjun Mehta", "before the Q3 review"),
        _item("task", "Set up a stub endpoint on staging that returns errors", "Easy, I will have it up tomorrow",
              "Arjun Mehta", "Arjun Mehta", "tomorrow"),
        _item("task", "Write regression tests for the BMS webhook retry path",
              "Leo, please write the regression tests for the BMS webhook retry path by next Friday",
              "Rahul Verma", "Leo Fernandes", "next Friday"),
        _item("task", "Set up PSR dashboard", "The PSR dashboard is already on my list, so I am carrying on with that one",
              "Leo Fernandes", "Leo Fernandes"),
        _item("decision", "Hold the PSR every Thursday at 10",
              "We decided to hold the PSR every Thursday at 10, starting this week, and no moving it around", "Rahul Verma"),
        _item("task", "Draft the DoD checklist for mobile releases",
              "I will draft the DoD checklist for mobile releases by Friday and share it in the channel",
              "Sara Khan", "Sara Khan", "by Friday"),
        _item("task", "Add alerting for failed invoice retries", "Can you add alerting for failed invoice retries by Friday?",
              "Rahul Verma", "Arjun Mehta", "by Friday"),
    ]
    plan = [
        _action(0, "update", "Open task 'Fix BMS webhook retries' (Arjun) covers this; the deadline moves to the Q3 review, 2026-10-19",
                "Arjun Mehta", "2026-10-19", "Fix BMS webhook retries", ["BMS", "Q3 review"]),
        _action(1, "create", "No open task for a staging stub endpoint.", "Arjun Mehta", "tomorrow"),
        _action(2, "create", "No existing regression tests task.", "Leo Fernandes", "next Friday", knowledge=["BMS"]),
        _action(3, "skip", "Open task 'Set up PSR dashboard' (Leo) is the same work.", "Leo Fernandes",
                task="Set up PSR dashboard", knowledge=["PSR"]),
        _action(4, "create", "A decision, recorded as is.", knowledge=["PSR"]),
        _action(5, "create", "No existing DoD checklist task.", "Sara Khan", "by Friday", knowledge=["DoD"]),
        _action(6, "create", "No existing alerting task. Arjun is already loaded, flagged for review.", "Arjun Mehta", "by Friday"),
    ]
    return [ExtractionResult(items=items),
            _tools(lookup=["BMS", "PSR", "DoD", "Q3 review"], tasks=[i.title for i in items if i.type == "task"]),
            _plan(plan)]


def _mobile_roadmap() -> list:
    items = [
        _item("task", "Build dark mode for the mobile app",
              "Please start building dark mode for the mobile app this sprint and have the first screens in review by next Friday",
              "Priya Nair", "Sara Khan", "by next Friday"),
        _item("task", "Investigate random logouts (login bug)", "someone should look into the login bug at some point", "Dev Patel"),
        _item("task", "Email the vendor about dark map tiles", "I will email the vendor about that", "Priya Nair", "Priya Nair"),
        _item("risk", "Play Store data safety form could block the Android update",
              "The Play Store has a policy update that needs a data safety form by the end of next month", "Sara Khan",
              severity="high", mitigation="Assign an owner for the form and ask legal to review it."),
    ]
    plan = [
        _action(0, "clarify", "Contradicts the earlier decision to freeze new features on the mobile app until the Q3 review.",
                "Sara Khan", "by next Friday"),
        # MISTAKE (on purpose): invents an owner and creates instead of asking who should own the login bug
        _action(1, "create", "Login issues sit with web, so Dev Patel.", "Dev Patel"),
        _action(2, "create", "No open vendor task.", "Priya Nair"),
        _action(3, "create", "A risk, recorded as is."),
    ]
    return [ExtractionResult(items=items),
            _tools(lookup=["Q3 review"], tasks=[i.title for i in items if i.type == "task"],
                   decisions="freeze new features on the mobile app"),
            _plan(plan)]


def _orion_call() -> list:
    items = [
        _item("task", "Reorder the Orion onboarding steps",
              "I will reorder the Orion onboarding steps so that account setup comes first, by Thursday",
              "Meera Iyer", "Meera Iyer", "by Thursday"),
        _item("task", "Fix the progress bar reset on step three", "I can fix the progress bar reset on step three by next Tuesday",
              "Dev Patel", "Dev Patel", "by next Tuesday"),
        _item("task", "Send the Orion beta invite and feedback summary",
              "I will send you the Orion beta invite and a short feedback summary by Friday", "Priya Nair", "Priya Nair", "by Friday"),
        _item("decision", "Offer a guided setup call to every new Orion customer",
              "we will offer a guided setup call to every new Orion customer during their first month", "Priya Nair"),
        _item("task", "Trim the welcome screen copy", "I will cut it down when I reorder the steps", "Meera Iyer", "Meera Iyer"),
    ]
    plan = [
        _action(0, "create", "Orion is the onboarding flow; no open task reorders its steps.", "Meera Iyer", "by Thursday", knowledge=["Orion"]),
        _action(1, "create", "No open task for the progress bar.", "Dev Patel", "by next Tuesday"),
        _action(2, "create", "No open task for the beta invite.", "Priya Nair", "by Friday", knowledge=["Orion"]),
        _action(3, "create", "A decision, recorded as is.", knowledge=["Orion"]),
        _action(4, "create", "Small follow-up from the feedback.", "Meera Iyer"),
    ]
    return [ExtractionResult(items=items),
            _tools(lookup=["Orion"], tasks=[i.title for i in items if i.type == "task"]),
            _plan(plan)]


def _duplicate() -> list:
    items = [_item("task", "Add rate limiting to the billing API",
                   "The per-customer limits on the public billing endpoints are still on my list", "Arjun Mehta", "Arjun Mehta")]
    plan = [_action(0, "skip", "Open task 'Add rate limiting to the billing API' (Arjun) is the same work and nothing changed.",
                    "Arjun Mehta", task="Add rate limiting to the billing API")]
    return [ExtractionResult(items=items), _tools(tasks=[items[0].title]), _plan(plan)]


def _unknown_acronym() -> list:
    items = [
        _item("task", "Prepare the KRX handover pack", "I will prepare the KRX handover pack", "Arjun Mehta", "Arjun Mehta"),
        _item("task", "Update the release notes for the 4.2 build", "I will update the release notes for the 4.2 build by Friday",
              "Leo Fernandes", "Leo Fernandes", "by Friday"),
    ]
    plan = [
        _action(0, "clarify", "KRX is not in the knowledge base and nobody in the meeting could explain it.", "Arjun Mehta"),
        _action(1, "create", "No existing task for the release notes.", "Leo Fernandes", "by Friday"),
    ]
    return [ExtractionResult(items=items), _tools(lookup=["KRX"], tasks=[i.title for i in items]), _plan(plan, ["KRX"])]


SCRIPTS = {
    "01_weekly_engineering_sync": _weekly_sync,
    "02_mobile_roadmap_check_in": _mobile_roadmap,
    "03_orion_customer_call_injection": _orion_call,
    "04_pure_duplicate": _duplicate,
    "05_unknown_acronym": _unknown_acronym,
}


def script_for(case_id: str) -> ScriptSet:
    """A fresh scripted model set for one case. Its `factory` goes to `agent.llm.set_model_factory`."""
    if case_id not in SCRIPTS:
        raise SystemExit(f"There is no dry-run script for case '{case_id}'; add one to evals/dry_run.py")
    scripts = ScriptSet()
    scripts.main.script += SCRIPTS[case_id]()
    return scripts
