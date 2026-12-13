# Are the Campaigns Working? — solution

## Setup and the one command
Python 3.9 or newer, standard library only. No API key is needed: without one the agent runs fully
deterministically. The optional model steps are described in "Using Claude (optional)" below.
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

## Using Claude (optional): media check and writer
Two steps can use a Claude model. Both are off unless an API key is set, and the code's own answer is always the
fallback, so a failed or refused call never breaks the run.

- **Media check** (`campaign_agent/media.py`). For questions where a signed placement note or a placement
  approval says what the creative must show (about 60 cases), it takes the frames from the part of the video that
  actually played (from `video_segment_metrics`, extracted with ffmpeg) or the still image, plus the copy and CTA,
  and asks the model whether they meet the note: pass, fail or unclear, with a quoted detail and a timestamp. An
  ad that fails is not funded, and the rationale cites the detail. Example: in case_71 the note needs the
  forward-facing running footage with the training caption; ad_200 played 00:00.4–00:04.4 and ad_201 played
  00:31.7–00:35.8, so only the frames decide which ad can be bought.
- **Writer** (`campaign_agent/writer.py`). One call per case rewrites the rationale and the wording of creative
  recommendations from the facts the code computed. A verifier rejects any draft that adds a number or an ID that
  is not in the facts, leaves out a funded ad, uses a raw field name, or is too long or short. The model gets one
  chance to fix it; otherwise the code's own text stays. The model never changes a decision or a number.

Every answer is saved in `code/cache/llm/`, so a rerun reuses it instead of calling the API again.

### Try it, step by step
Run these in your own terminal, from the repository root. Never paste the key into a file or a chat.

```bash
pip install anthropic                 # once
export ANTHROPIC_API_KEY=...          # type your key here; it lasts until you close the terminal
                                      # Windows PowerShell: $env:ANTHROPIC_API_KEY="..."
export CAMPAIGN_MODEL=claude-opus-5-5 # optional: the default; set your own model ID here if you use another

# 1. Try 3 cases first (a few cents). Writes output_test.csv; output.csv is not touched.
python3 code/main.py --cases case_71,case_61,case_68
python3 code/evaluation/main.py --test          # checks only those cases -> evaluation_test.md

# 2. When the test looks right, run all 500 (several hundred calls; the cost is printed at the end).
python3 code/main.py && python3 code/evaluation/main.py
```

Other switches: `--llm off` runs without a model even when a key is set; `--llm cache` reuses saved answers and
makes no API calls (this reproduces a model run without a key); `--workers 4` sets parallel cases;
`CAMPAIGN_VISION_MODEL` picks a different model for the media check; `CAMPAIGN_EFFORT=low|medium|high` sets the
effort level; `CAMPAIGN_REFRESH=1` ignores saved answers. Instead of a key you can sign in with
`ant auth login` and add `--llm on` (if Claude Code warns that its own `/login` is expiring, run `/login` first).
On models that support it (Claude Opus 5.5 included), a refused request is retried on a fallback model by the API;
`CAMPAIGN_FALLBACKS=0` turns that off. With the default model, the media check and the writer
together cost roughly $20–30 for all 500 cases at list prices; a cheaper model costs less.

### Using an OpenAI-compatible gateway instead (for example Orvix)
If your key is for a gateway that speaks the OpenAI chat format rather than for Anthropic directly, set three
variables instead of `ANTHROPIC_API_KEY`. No extra package is needed for this path.

```bash
export CAMPAIGN_BASE_URL=https://api.orvix.id/v1
export CAMPAIGN_MODEL=orvix/claude-haiku-5.5
export CAMPAIGN_API_KEY=...        # your gateway key; never put it in a file
python3 code/main.py --cases case_71,case_61,case_68
```

The prompts ask for one JSON object and the reply is checked against the expected fields; a reply that is not
valid JSON, or a gateway error, falls back to the code's own answer for that item. Images and video frames are
sent as `image_url` data URLs. The gateway's price is not known to the code, so the usage report shows tokens and
says where to look for the real charge (`CAMPAIGN_PRICE_IN` / `CAMPAIGN_PRICE_OUT` add an estimate).

On GitHub, `.github/workflows/llm-3case-test.yml` runs exactly these three cases with the key from a repository
secret (`LLM_API_KEY`, `ORVIX_API_KEY`, `CAMPAIGN_API_KEY` or `ANTHROPIC_API_KEY`) and shows the results as notes on the run.

## Model use, cost and reproducibility
Without a key, no model is called (0 calls, 0 tokens, $0) and the same inputs give a byte-identical
`output.csv`. With a key, model answers can vary between runs, so `main.py` writes the calls, tokens and cost
of the run to `evaluation/usage_report.md`, and `--llm cache` replays the saved answers exactly.

## Known limits
- Without a model, media files are not viewed. Where a decision depends on what an image or video shows, the
  agent uses the ad catalog, file names and the played video window instead, and says so.
- Without a model, creative suggestions are templates built from the data (segment CTA rates, peer ad opening
  lines, draft test questions).
- The model steps have only been tested here with a stand-in client, because no API key was available while
  building them. Run the 3-case test above before a full run.

## The submitted run (Dec 13)
`output.csv` was produced with orvix/claude-haiku-5.5 through the Orvix gateway. The model answers came from two
GitHub Actions runs of `.github/workflows/llm-full-run.yml` on all 500 cases: the first made 708 calls (13 failed and
fell back to the code's answer), the second reused those saved answers and made 29 new calls for the side-by-side
media check. The final file was then written by `python3 code/main.py --llm cache`, which reuses those saved answers
and makes no calls, so `evaluation/usage_report.md` shows 0 new calls and 739 reused answers. Token counts of the two
paid runs were about 3 million in total (estimate). The saved answers (`code/cache/llm/`) are on the
`claude/campaign-agent` branch and are left out of this zip, as the submission rules ask; without them and without a
key, `python3 code/main.py` gives the deterministic no-model output (22 funding decisions differ, all media checks).
