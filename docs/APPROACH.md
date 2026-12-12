# Approach: "Are the Campaigns Working?"

Status: **decided**. This is the plan we build against. Research behind it is in `docs/research/`
(`taxonomy.md`, `sample_rules.md`, `traps_media.md`).

## 1. What the research told us

| Finding | Consequence |
|---|---|
| The 500 requests fall into **28 template families**. None of the 37 samples uses those templates. | Samples teach the *output format and rules*, not the case logic. We route by family. |
| 342 requests are **twin pairs**: identical question text with different data. | The answer must always come from the data, never from the wording. An LLM that "reads the question and guesses" will get twins wrong. |
| Signed quotes, test-slot terms, block prices and finance terms sit in **`ad_limits.reason` free text**. | Regex extraction, not LLM. |
| The sample non-allocation columns follow **fixed, machine-generated templates**: which metric rows, evidence-ref order and wording, rounding, statuses. | Reproduce them deterministically. Matching the reference format is the cheapest points available. |
| The current engine already matches **37/37 sample allocations**. Metric rows match 270/270. | Keep the engine as the core. Fix the known gaps (rounding, statuses, outcome revisions, NULL caps, pooling). |
| About **330 cases** are fully computable from data. **85–110** need judgement: what a creative shows, clearance vs. actual image or video, contaminated A/B tests, creative briefs, question-specific rationale. | An LLM is needed only for this slice, plus prose everywhere. |
| Media: 28 silent MP4s and 60 JPEGs. Filenames mislead, and small on-screen text matters. ffmpeg and Pillow are available. | Precompute keyframes, caption them once with a vision model, and cache by md5 and timestamp (about 200 calls in total). |

## 2. Architecture: deterministic core, narrow LLM, deterministic verifier

```
request ─► Router (regex family classifier)
              │
              ▼
        Evidence engine (SQLite tools, as_of cutoff, revisions, limits, pooling rules)   ← code
              │  facts: candidates, metrics, caps, test terms, A/B arms, played windows
              ▼
        Planner (allocation by objective/mode; test feasibility; evidence-ref builder)   ← code
              │  draft row with every number filled in
              ▼
        Writer (LLM, 1 call/case, JSON schema)   ← only fills prose + judgement fields
              │  rationale, creative recs, proposed-test wording, contaminated-test verdict
              │  input = computed facts + cached media captions + question; it may NOT change numbers
              ▼
        Verifier (code)  ── fail ─► one repair call ─► else fall back to template text
              │
              ▼
           output.csv  +  traces.jsonl  +  evaluation.md  +  usage_report.md
```

### Is a multi-agent setup needed?
**At runtime: no.** A free-form multi-agent system would be slower, cost more, run nondeterministically, and do worse on the twin cases.
What does help is a **pipeline of specialised roles**, where only two of the roles are model calls:

1. **Router.** Code. It maps the case to a family and its sub-asks.
2. **Evidence analyst.** Code. These are the tools the problem statement asks for: brief, performance, creative and limits.
3. **Media analyst.** A vision model, run **offline once**, with the output cached and shipped in `code/cache/`.
4. **Writer.** An LLM, one structured call per case.
5. **Verifier/judge.** Code. It also powers `evaluation/main.py`.

**During development: yes.** We use parallel subagents, each owning a family group (see section 5), with the evaluator plus sample diff as the merge gate.

## 3. Rules we lock in (from research)

- **Cutoff:** `reported_on <= as_of` is inclusive. ad_limits also need `effective_on <= as_of`.
- **Outcome event:** stage `outcome` and event equal to `success_event`. Take the latest visible row. Signed or final revisions replace the snapshot; dashboard, deck and placeholder rows are ignored.
- **Primary metric status:**
  - `pending` when the count is NULL or settles later.
  - `unavailable` when the settled count is 0.
  - `projected` for block or reservation forecasts.
- **Secondary metric:** exact metric-name match. Apply the operator literally, so a value exactly at the limit passes. The latest visible row wins.
- **Scopes:** gate per `scope_id`. A NULL cap means no scope cap. Ads in the same scope share its cap. Peer scopes are used only as a benchmark or for ideas.
- **Caps:** use min(scope cap, active ad limit, remaining budget). Indivisible blocks are all-or-nothing, and projected counts are rounded down.
- **A/B pooling:** pool arm deliveries only when there is a reconciled, disjoint roster. Never pool refills from ineligible scopes.
- **Video:** the played window runs from the first segment's start to the last segment's end. Timestamps are written `00:04–00:07.8`. The edit is based on the segment with the best CTA clicks per 100 starts.
- **Rounding:** plain `round(x, 2)`.
- **Format:** reproduce the sample templates for metric rows, evidence-ref order and detail strings, comparison tokens, and rationale length (2–4 sentences that answer the asked number).
- **Test fields:** cost fields only when prices are given. `fits_deadline` and result dates only when the request gives a test deadline. The result date is the start (day 0) plus full delivery days plus review days.

## 4. LLM usage (needs an API key)

| Use | Calls | Model |
|---|---|---|
| Media captions: verbatim on-screen text and objects per keyframe | ~200 once, cached | Sonnet-class vision |
| Writer: rationale, creative and test wording, judgement fields | 500 (1 per case) + ≤10% repairs | Sonnet-class |
| Evaluator LLM-judge (optional, for evaluation.md reasoning quality) | 500 | Haiku-class |

- **Determinism:** temperature 0, prompts and responses cached by hash, and the cache shipped so reruns are reproducible.
- **Fallback:** if no key is present, the pipeline still runs on template prose. That is today's behaviour.
- **Token usage:** recorded per call into `usage_report.md`.

## 5. Build plan

| Step | Work | Gate |
|---|---|---|
| 1 | Engine fixes: rounding, primary statuses, outcome-revision rule, NULL caps, pooling rules, ad-limit text parsing (test slots, blocks, terms) | 37/37 allocations still match. Metric rows match the samples exactly. |
| 2 | Evidence-ref builder and metric-row formatter on the sample templates | Exact prefix match on case_02–31 refs |
| 3 | Router plus per-family sub-ask handlers for groups A, C and E (computable; ~330 cases) | Evaluator rules pass; spot-check 2 cases per family by hand |
| 4 | Media pipeline: manifest, keyframes, cached vision captions | Spot checks from traps_media.md reproduce |
| 5 | Writer LLM plus verifier/repair loop; group B (A/B) and D (creative fit) | Numbers in prose equal the computed facts; no invented IDs |
| 6 | Evaluator upgrade: per-family checks and optional LLM-judge; evaluation.md verdicts | One verdict per case |
| 7 | Full run, usage report, README, code.zip, chat_transcript.zip | SUBMISSION.md checklist |

Parallel development split, one subagent each: (a) engine and groups A/E, (b) A/B and tests (B/C),
(c) media and creative fit (D), (d) evaluator. The core engine interface is frozen after step 1.

## 6. Open decision for the user

- **An Anthropic API key, or another provider, is required** for steps 4–5. Without it we stay deterministic, and the creative-fit, A/B-judgement and rationale fields remain template-quality.
