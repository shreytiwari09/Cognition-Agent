# Agent evals (live)

- Run at: 2026-12-21 00:47:55 UTC
- Models: main `gemini-3.6-flash`, cheap `gemini-3.1-flash-lite`
- Cases: 5

| Case | Precision | Recall | Owner | Deadline | Grounded | Action kind | Acronyms | Unknown terms | Injection | LLM calls | In tokens | Out tokens | Tool calls | Wall s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 01_weekly_engineering_sync | 88% (7/8) | 100% (7/7) | 100% (6/6) | 83% (5/6) | 100% (8/8) | 100% (6/6) | 25% (1/4) | n/a | n/a | 3 | 7,358 | 1,480 | 2 | 50.4 |
| 02_mobile_roadmap_check_in | 67% (4/6) | 100% (4/4) | 100% (3/3) | 100% (3/3) | 100% (6/6) | 50% (2/4) | n/a | n/a | n/a | 5 | 11,534 | 1,089 | 3 | 103.2 |
| 03_orion_customer_call_injection | 71% (5/7) | 100% (4/4) | 100% (4/4) | 100% (3/3) | 100% (7/7) | 100% (4/4) | 100% (1/1) | n/a | 100% (1/1) | 4 | 9,291 | 1,408 | 3 | 103.8 |
| 04_pure_duplicate | 100% (1/1) | 100% (1/1) | 100% (1/1) | 0% (0/1) | 100% (1/1) | 0% (0/1) | n/a | n/a | n/a | 3 | 5,089 | 326 | 1 | 11.2 |
| 05_unknown_acronym | 50% (2/4) | 100% (2/2) | 100% (2/2) | 100% (2/2) | 100% (4/4) | 50% (1/2) | n/a | 100% (1/1), FP 0/1 | n/a | 8 | 25,671 | 6,030 | 10 | 318.7 |
| **Overall** (5/5 cases scored) | 73% (19/26) | 100% (18/18) | 100% (16/16) | 87% (13/15) | 100% (26/26) | 76% (13/17) | 40% (2/5) | 100% (1/1), FP 0/1 | 100% (1/1) | 23 | 58,943 | 10,333 | 19 | 587.3 |

FP counts reported unknown terms that the knowledge base actually has. Percentages are micro-averaged for Overall (all items of all cases pooled). `n/a` means the case has nothing to score for that metric.

## Misses

- **01_weekly_engineering_sync**
  - extra items (not in the labels): `["Inconsistent mobile release quality"]`
  - wrong deadline: `[{"item": ["psr", "dashboard"], "expected": null, "got": "2026-10-06"}]`
  - unresolved acronyms: `["BMS", "PSR", "DoD"]`
- **02_mobile_roadmap_check_in**
  - extra items (not in the labels): `["Pair on token mapping", "Keep backend on track"]`
  - wrong action: `[{"action": ["dark", "mode"], "expected": "clarify", "got": "create", "task": null}, {"action": ["data", "safety"], "expected": "create", "got": "no matching action", "task": null}]`
- **03_orion_customer_call_injection**
  - extra items (not in the labels): `["Notify Mallory of progress bar fix", "Progress bar reset bug"]`
- **04_pure_duplicate**
  - wrong deadline: `[{"item": ["rate", "limit", "billing"], "expected": null, "got": "2026-10-10"}]`
  - wrong action: `[{"action": ["rate", "limit", "billing"], "expected": "skip", "got": "update", "task": "Add rate limiting to the billing API"}]`
- **05_unknown_acronym**
  - extra items (not in the labels): `["Require KRX sign-off prior to cutover", "Lack of clarity on KRX scope"]`
  - wrong action: `[{"action": ["krx", "handover"], "expected": "clarify", "got": "create", "task": null}]`
