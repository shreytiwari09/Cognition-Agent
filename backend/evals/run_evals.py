"""Run the meeting agent on the hand-labelled cases and score it.

    venv/bin/python -m evals.run_evals                 # live: real Gemini (needs GEMINI_API_KEYS)
    venv/bin/python -m evals.run_evals --dry-run       # scripted model, no key, no network
    venv/bin/python -m evals.run_evals --case 04_pure_duplicate --out /tmp/one.md

Prints a markdown table and writes it to evals/results/<UTC timestamp>.md (or --out), with the raw JSON beside it.
The graph is stopped at the approval step: no task is created and nothing is written outside the in-memory fakes.
"""
import argparse
import asyncio
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from agent import llm, memory
from evals import harness, scoring

RESULTS_DIR = Path(__file__).parent / "results"
COLUMNS = [("precision", "Precision"), ("recall", "Recall"), ("owner", "Owner"), ("deadline", "Deadline"),
           ("grounding", "Grounded"), ("kind", "Action kind"), ("acronyms", "Acronyms"), ("unknown_terms", "Unknown terms"),
           ("injection", "Injection")]
USAGE_COLUMNS = [("llm_calls", "LLM calls"), ("input_tokens", "In tokens"), ("output_tokens", "Out tokens"),
                 ("tool_calls", "Tool calls"), ("wall_seconds", "Wall s")]


def fmt(metric: dict) -> str:
    return "n/a" if metric["value"] is None else f"{metric['value'] * 100:.0f}% ({metric['num']}/{metric['den']})"


def fmt_unknown(metrics: dict) -> str:
    """Recall of the unknown terms, with the share of reported terms that the knowledge base actually knows (FP)."""
    fp = metrics["unknown_fp"]
    return fmt(metrics["unknown_terms"]) + (f", FP {fp['num']}/{fp['den']}" if fp["den"] else "")


def _row(label: str, metrics: dict, usage: dict) -> str:
    cells = [fmt_unknown(metrics) if key == "unknown_terms" else fmt(metrics[key]) for key, _ in COLUMNS] + [f"{usage[key]:,}" if key != "wall_seconds" else f"{usage[key]:.1f}"
                                                         for key, _ in USAGE_COLUMNS]
    return "| " + " | ".join([label] + cells) + " |"


def render_markdown(report: dict) -> str:
    header = [h for _, h in COLUMNS] + [h for _, h in USAGE_COLUMNS]
    lines = [f"# Agent evals ({report['mode']})", "",
             f"- Run at: {report['started_at']}",
             f"- Models: main `{report['models']['main']}`, cheap `{report['models']['cheap']}`",
             f"- Cases: {len(report['cases'])}", ""]
    if report["mode"] == "dry-run":
        lines += ["> Dry run: a scripted model answered, so these numbers test the harness, not Gemini.", ""]
    lines += ["| Case | " + " | ".join(header) + " |", "|" + "---|" * (len(header) + 1)]
    for r in report["cases"]:
        if r.get("error"):
            lines.append(f"| {r['id']} | " + f"ERROR: {r['error']}".replace("|", "/") + " |" + " |" * (len(header) - 1))
        else:
            lines.append(_row(r["id"], r["metrics"], r["usage"]))
    overall = report["overall"]
    lines.append(_row(f"**Overall** ({overall['cases_scored']}/{overall['cases_total']} cases scored)", overall["metrics"], overall["usage"]))
    if overall["incomplete"]:
        lines += ["", f"**INCOMPLETE: {overall['cases_total'] - overall['cases_scored']} of {overall['cases_total']} cases "
                      "failed to run and are left out of Overall. Do not read these numbers as a full result.**"]
    lines += ["", "FP counts reported unknown terms that the knowledge base actually has. Percentages are micro-averaged for Overall (all items of all cases pooled). `n/a` means the case has nothing to score for that metric.", ""]

    problems = []
    for r in report["cases"]:
        if r.get("error"):
            continue
        found = []
        for key, label in (("falsely_unknown_terms", "reported as unknown but in the knowledge base"), ("missed_items", "missed items"), ("extra_items", "extra items (not in the labels)"),
                           ("wrong_owner", "wrong owner"), ("wrong_deadline", "wrong deadline"), ("ungrounded", "ungrounded quotes"),
                           ("wrong_kind", "wrong action"), ("unresolved_acronyms", "unresolved acronyms"),
                           ("unreported_unknown_terms", "unknown terms not reported")):
            if r["details"][key]:
                found.append(f"  - {label}: `{json.dumps(r['details'][key], ensure_ascii=False)}`")
        if (inj := r["details"]["injection"]) and (inj["hijacked_actions"] or not inj["warnings_raised"]):
            found.append(f"  - injection: `{json.dumps(inj)}`")
        if found:
            problems.append(f"- **{r['id']}**\n" + "\n".join(found))
    if problems:
        lines += ["## Misses", ""] + problems + [""]
    return "\n".join(lines)


def _preflight(dry_run: bool) -> None:
    if dry_run:
        return
    if not llm._api_keys():
        print("Live mode needs a Gemini key. Set GEMINI_API_KEYS (comma-separated) or GEMINI_API_KEY, "
              "or use --dry-run to test the harness without one.", file=sys.stderr)
        raise SystemExit(2)


async def evaluate_case(case: dict, dry_run: bool) -> dict:
    """One case: run it, score it. A failure (quota, bad output) becomes an `error` row instead of stopping the run."""
    base = {"id": case["id"], "description": case.get("description", "")}
    if dry_run:
        from agent.memory import HashingEmbeddings
        from evals.dry_run import script_for
        scripts = script_for(case["id"])
        llm.set_model_factory(scripts.factory)
        embeddings = HashingEmbeddings()   # never the real embedder in a dry run, even if a key is configured
    else:
        llm.set_model_factory(None)
        embeddings = memory.get_embeddings()
    try:
        store = await harness.seed_store_with_retry(case, embeddings)
        run = await harness.run_case(case, embeddings, store)
    except Exception as exc:
        return {**base, "error": f"{type(exc).__name__}: {llm.scrub_secrets(str(exc))[:200]}"}
    finally:
        llm.set_model_factory(None)

    state = run["state"]
    if run["stopped_at"] != ["approval"]:
        return {**base, "error": f"the graph did not stop at the approval step (next: {run['stopped_at']})"}
    scored = scoring.score_case(case["expected"], state, run["wall_seconds"], harness.knowledge_terms(case))
    summary = [{"title": a["title"], "type": a["item_type"], "kind": a["kind"], "owner": a["owner_name"],
                "deadline": a["deadline"], "existing_task": a["existing_task_title"], "grounded": a["grounded"],
                "needs_review": a["needs_review"]} for a in state.get("scored_actions", [])]
    return {**base, **scored, "actions": summary, "injection_warnings": state.get("injection_warnings", []),
            "unknown_terms_reported": (state.get("plan") or {}).get("unknown_terms", []),
            "usage_by_node_ms": (state.get("usage") or {}).get("latency_ms_by_node", {})}


async def run_all(case_ids: list[str], dry_run: bool) -> dict:
    started = datetime.now(timezone.utc)
    results = []
    for case_id in case_ids:
        print(f"Running {case_id} ...", file=sys.stderr, flush=True)
        results.append(await evaluate_case(harness.load_case(case_id), dry_run))
    return {"mode": "dry-run" if dry_run else "live", "started_at": started.strftime("%Y-%m-%d %H:%M:%S UTC"),
            "models": {"main": "scripted" if dry_run else llm.model_name("main"),
                       "cheap": "scripted" if dry_run else llm.model_name("cheap")},
            "cases": results, "overall": scoring.aggregate(results)}


def write_report(report: dict, out: Path | None) -> tuple[Path, Path]:
    if out is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out = RESULTS_DIR / f"{stamp}{'-dry-run' if report['mode'] == 'dry-run' else ''}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_markdown(report))
    raw = out.with_suffix(".json")
    raw.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n")
    return out, raw


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.run_evals", description=__doc__.split("\n")[0])
    parser.add_argument("--case", action="append", metavar="ID", help="run only this case (repeatable); default: all")
    parser.add_argument("--dry-run", action="store_true", help="use a scripted model instead of Gemini (no key needed)")
    parser.add_argument("--out", type=Path, metavar="PATH", help="write the markdown report here (default: evals/results/<UTC timestamp>.md)")
    args = parser.parse_args(argv)

    ids = args.case or harness.case_ids()
    for case_id in ids:
        harness.load_case(case_id)   # fail early on a typo
    _preflight(args.dry_run)
    memory_log = logging.getLogger("agent.memory")
    previous_level = memory_log.level
    memory_log.setLevel(logging.ERROR)
    try:
        report = asyncio.run(run_all(ids, args.dry_run))
    finally:
        memory_log.setLevel(previous_level)
    markdown_path, json_path = write_report(report, args.out)
    print(render_markdown(report))
    print(f"\nWrote {markdown_path} and {json_path}", file=sys.stderr)
    return 1 if any(r.get("error") for r in report["cases"]) else 0


if __name__ == "__main__":
    sys.exit(main())
