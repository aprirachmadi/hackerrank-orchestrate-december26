# Are the Campaigns Working? — solution

## Setup and the one command
Python 3.9 or newer, standard library only (see `requirements.txt`). No API keys, no network.
Put the supplied `dataset/` folder at the repository root next to `code/`, then run from the repository root:

```bash
python3 code/main.py && python3 code/evaluation/main.py
```

`code/main.py` reads `dataset/marketing_requests.csv` and the SQLite files and writes `output.csv` at the root
(about one second for 500 requests) plus the per-case tool traces in `code/evaluation/traces.jsonl`.
`code/evaluation/main.py` checks every row and writes `code/evaluation/evaluation.md`.
Other paths: `python3 code/main.py --requests <csv> --dataset <dir> --out <csv>`.

## How it works
1. **Retrieval tools** (`campaign_agent/data.py`): brief, case scopes, deliveries, outcome reports, secondary
   reports, ad limits, the ad catalog (campaign and peer ads), A/B arms and video segments. Every call is traced.
2. **Question type** (`campaign_agent/router.py`): 28 regex families (for example "fixed booking options",
   "worst-case audit", "test quote with a deadline"). Twin requests share wording but differ in data, so the
   family only decides *which question is asked*; the answer always comes from the data.
3. **Engine** (`campaign_agent/engine.py`): uses only reports published by `as_of`; a NULL count is *pending*.
   Aggregates per ad and scope, checks the secondary limit with the request's own operator, applies scope caps,
   the latest effective approved ad limit, shared caps, indivisible blocks, the minimum-outcomes rule, block and
   reservation modes, then fills the budget by the objective.
4. **Family rules** (`campaign_agent/families.py`): worst-case audit bounds (best = k/n, worst = (k+u)/n,
   tolerable = floor(limit·n) − k); fixed booking options (every allowed combination, budget, scope and ad caps,
   combined and per-market uninstall caps, most projected outcomes wins); the "test only if the settled count is
   zero" rule; the placement-approval creative match (requirement words against each ad's media file name and
   copy); contaminated A/B assignments; the latest signed placement note.
5. **Planner** (`campaign_agent/planner.py`) builds the eight columns; **prose** (`campaign_agent/prose.py`)
   writes a 2–4 sentence rationale: the decision, why money is left over, then the question's specific ask.

## How comparison results are used
- Completed A/B tests (`ab_tests`) are reported per arm with spend, outcomes, cost per outcome and the
  secondary result. Only deliveries in eligible scopes are pooled; a refill delivery in an ineligible scope is
  named and left out.
- What changed is read from the record and checked against the ad catalog: copy, CTA label, media file, and the
  video window each arm actually played (from `video_segment_metrics`). If more than one thing changed, or the
  assignment notes show contamination (expansion refills, off-roster deliveries, unmatched receipts), the lift is
  not credited and a one-change follow-up test is proposed.
- Proposed tests list arms, the one varied element, what is held fixed and a decision rule. When the request or a
  signed limit gives prices, the test is priced (two arms plus setup), compared with the money left after the
  rollout, and, when there is a deadline, given a result date (start + delivery days + review days) and a
  `fits_deadline` verdict. With several slots, the largest feasible one is chosen.

## How the evaluator reviews decisions
`code/evaluation/main.py` re-derives facts from the raw SQLite tables, not from the agent's code: retrieval trace,
evidence cutoff, every delivery named in the question is cited, budget arithmetic, eligibility, scope caps,
latest effective ad caps, the secondary limit on funded lines, spend and secondary rates recomputed, comparison
well-formedness, family rules (zero-count test rule, priced test with deadline verdict, worst-case bound, booked
amounts equal an offered option set, one-change follow-up for multi-change tests, one booking for block and
reservation modes), a readable rationale (no raw field names, names every funded ad) and output format.
`code/evaluation/sample_check.py` compares the agent with the 37 published sample answers.

## Model use, cost and reproducibility
No language model is called in the scored run (0 calls, 0 tokens, $0; see `evaluation/usage_report.md`).
The run is deterministic: the same inputs give a byte-identical `output.csv`.

## Known limits
- Media files are not viewed (no vision model in this run). Where a decision depends on what an image or video
  shows, the agent uses the ad catalog, file names and the played video window instead, and says so.
- Creative suggestions are templates built from the data (segment CTA rates, peer ad opening lines, draft test
  questions); they are not written by a copywriter model.
