# Are the Campaigns Working? — solution

## Run
```bash
python3 code/main.py --requests dataset/marketing_requests.csv --out output.csv   # ~seconds, stdlib only
python3 code/evaluation/main.py                                                    # writes code/evaluation/evaluation.md
```
`main.py` also writes `code/evaluation/traces.jsonl` (per-case tool-call traces). Python >= 3.9, no dependencies, no keys.

## How it works
- `campaign_agent/data.py` – retrieval tools (brief, scopes, deliveries, outcomes, secondary, limits, ad catalog, A/B arms, video segments). Every call is traced.
- `campaign_agent/engine.py` – joins delivery -> outcome/secondary reports using only records with `reported_on <= as_of`; a report whose count is NULL is *pending*. Aggregates per (ad, scope), checks the secondary limit with the request's own operator (equality passes `<=`/`>=`), applies scope caps and the latest approved ad limit (effective and reported by `as_of`; "not approved" rows ignored; indivisible blocks all-or-nothing), then fills the budget greedily by the objective (lowest cost per outcome, highest net value per $, or most outcomes). Special modes: per-ad contribution stated in the request, full-budget reservation alternatives (projected outcomes = floor(price x outcomes/spend), net of incentive and price), and "at most one complete block".
- `campaign_agent/planner.py` – builds the eight output columns. Completed comparisons (`ab_tests`) are reported with per-arm spend, outcomes and secondary result; a follow-up A/B test (arms, varied, held fixed, decision rule, cost vs. budget when the request gives a per-arm price) is proposed when the request asks for one, using video-segment CTA rates for the opening edit where available.
- `evaluation/main.py` – independent evaluator: re-derives spend and secondary rates from raw tables, checks retrieval trace, cutoff, budget arithmetic, eligibility, caps, secondary limit, comparison validity and output format; one verdict per case in `evaluation/evaluation.md`.

## Limits / honesty notes
- Allocation reproduces all 37 sample plans exactly (amounts and unallocated).
- No LLM is used (0 tokens, see `evaluation/usage_report.md`), so results are deterministic. Rationale, creative suggestions and test designs are template-driven: they do not read the media files, and they do not answer every question-specific side request (stress tests, percentage-point gaps, peer-creative analysis, result dates for tests).
