# Reverse-engineered rules for the non-allocation columns of sample_output.csv

Scripts used (all read-only, in this folder): cmp.py, cmp2.py, order.py, hash.py, ev.py, lim.py,
tmpl.py, evorder.py, focus.py (→ focus.txt), plancmp.py, round.py, full.py, full2.py. samples_dump.txt
is a readable dump of all 37 sample rows.

## 0. The samples come in three groups

| Group | Cases | What it looks like |
|---|---|---|
| A, hand-written | case_01, case_636, case_637 | Free-form evidence details, its own key order, ints (`limit: 10`, `spend_usd: 80`). case_01 has no `spend_usd` or `qualifying_outcomes`. case_636/637 add `numerator`/`denominator`. |
| B, templated bulk | case_02 … case_31 | Machine-generated: fixed detail templates, a shuffled metrics order, no tests (except case_30). |
| C, templated plus a hand-written creative part | case_30, case_32 … case_35 | Bulk template for metrics and per-candidate refs, then hand-written creative, comparison and extra refs. |

So the reliable rules come from groups B and C. The free-text parts (rationale, finding, decision_rule, creative text, focus refs) are written per question.

## 1. decision_metrics_json

### Which (ad, scope) pairs
- **The rows are exactly the engine's eligible candidates**: every `(ad_id, scope_id)` with `eligible==1`, campaign ads only, deliveries on or before `as_of`. All 37 cases agree (270 of 270 pairs). Not missing a single eligible pair, and no extras.
- Eligible scopes with a **$0 cap are included** (case_03 scope_115, case_04 scope_103, case_08 scope_24, case_15 scope_73, case_25).
- **Ineligible scopes are never included.** That holds even when they are the subject of the question (the case_02 30-request delivery, the case_15 archive, case_29 Mexico City). They show up only as a delivery evidence ref.
- **Peer ads are never included** (case_33 ad_91 is cited only in the refs).
- Pending, failing and $0-cap pairs are all included. "Every eligible pair" means every one.
- Every pair in the samples has exactly one delivery. The scored set has 10 pairs with two deliveries (case_58, 107, 161, 355, 412, 449, 457, 565, 638, 639), so pooled numbers there are not checked by any sample.

### Order
- Bulk cases: **the order is random.** It is not by delivery, score, ad or scope. I tested md5/sha1/sha256 sort keys and `random.Random(seed).shuffle` with case-based seeds, and none reproduce it. It cannot be reproduced; presumably ungraded.
- case_01 and groups C and A: ordered by delivery_id ascending (the natural delivery order). **Recommend ordering by first delivery_id**, which matches 7 of 7 non-bulk cases.

### Keys and exact shape (compact JSON, `ensure_ascii=False`)
```
{"ad_variant_id","scope":{"scope_id"},"spend_usd","qualifying_outcomes",
 "primary":{"name","unit","value","status"},
 "secondary":{"name","unit","value","status","limit","operator","meets_limit"}}
```
- `spend_usd` (float, e.g. 64.0) is the sum of the pair's delivery spend. `qualifying_outcomes` (int) is the confirmed outcome count. Both appear in 266 of 270 rows; only case_01 leaves them out.
- `numerator`/`denominator` sit inside `secondary`, after `value`, **only in case_636/637** (4 of 270 rows). The bulk template does not have them. planner.py always emits them (harmless extra keys, but they are not in the template).
- Primary:
  - `cost_per_outcome`: `{"name":"cost_per_outcome","unit":"USD","value":round(spend/outcomes,2)}`
  - `max_confirmed_outcomes`: `{"name":"max_confirmed_outcomes","unit":"count","value":<int outcomes>}` (case_03; the value is an int, not a float)
  - `net_value`: `{"name":"net_value","unit":"USD","value":outcomes*outcome_value_usd - spend}` (case_12, case_27: 19*26-58=436.0). It is total net, not per dollar. The scored set also has `incentive_cost_usd` (10 requests); presumably the value is (value-incentive)*outcomes-spend, but no sample checks this.
- Secondary: `name`=request `secondary_metric`, `unit`="percent", `value`=round(100*num/den,2), `operator`=request operator, `limit`=float(request limit) (8.0; the hand-written cases use int 10 or 6), and `meets_limit`.
- **Rounding: plain Python `round(x, 2)`**, which is half-even on the binary float. 450 of 450 values match. planner.py's `round(x+1e-12,2)` and a Decimal ROUND_HALF_UP **both miss 10 values** (5.125→5.12, 3.625→3.62, 4.625→4.62, 9.125→9.12, 7.625→7.62, 6.625→6.62, 8.125→8.12, and a secondary of 3.125→3.12).
- Percent values like 20.0 and 5.0 stay floats.

### Status values
- In the samples: primary is always `confirmed` (270). Secondary is `confirmed` 206 times (110 pass, 96 fail) and `pending` 64 times.
- `pending` means the latest secondary report visible at as_of has a null numerator (with a `settles_on`). Then `value:null` and `meets_limit:null`. This is exactly the engine's `sec_pending` (64 of 64).
- `unavailable`, `partial_window` and `projected` **never appear** in the samples.
- What the scored set needs (from full.py and full2.py, inferred):
  - 31 eligible pairs have a pending outcome report (count null, `settles_on` after as_of, "Qualification review still open"). These should be primary `status:"pending"`, `value:null`, `qualifying_outcomes:null`.
  - 10 pairs have a settled count of 0 (case_55, 109, 119, 124, 168, 172, 281, 482, 571, 578). These should be `qualifying_outcomes:0` with primary `value:null`, `status:"unavailable"` (zero denominator, per output_json.md).
  - A secondary with denominator 0 should be `unavailable`.
  - `projected` would only fit a forecast field that the question asks for.
- `meets_limit` = op(rate, limit), with `>=` used for success-rate metrics (limits like 89, 90, 92, 94). An exact tie passes (case_25: 47/50 = 94 >= 94).

## 2. evidence_refs_json

### Exact order rule for groups B and C (36 of 37 cases agree; case_01 is hand-written)
1. `{case_id}`
2. Then, for each decision_metrics row **in the same order as the metrics array**:
   - `{scope_id}`, the first time that scope appears
   - the pair's outcome report id(s), meaning the latest `stage='outcome'` report on or before as_of
   - the pair's secondary report id(s), meaning the latest visible one, even when it is pending
   - every `ad_limits` row for that (ad, scope), right after the secondary report. All case-scope limits in the samples are cited (10 of 10, all effective on or before as_of). Groups A and C use the same rule, except 636/637, where the limit comes right after the scope.
3. Then **one delivery ref per allocation, in allocations_json order** (the allocated pair's delivery). This applies to every case with allocations, 33 of 33.
4. Then the question-specific extras, roughly in this order: ad refs, then ab-test, then video-segments, then peer delivery, then focus deliveries.

`evorder.py` confirms that items 1–3 form an exact prefix of the sample list for all of case_02–29 and case_31. case_30 and case_32–35 also match apart from extras inserted before the allocated deliveries.

### Detail templates (bulk; verified by tmpl.py with zero mismatches)
| source | detail template |
|---|---|
| case_id | `"{Objective phrase}. The budget is ${budget:g} and the evidence cutoff is {Mon D}."`<br>cost_per_outcome → `Lower cost per {event}`; max_confirmed_outcomes → `Maximize confirmed results for {event}`; net_value → `Maximize net value from {event}`. Date like `Jan 17`, `Dec 7` (no padding). Budget `$171`, `$0`, `$40`. |
| scope | `"Eligible placement in {the }{region}. Spend cap ${cap:g}."` Uses `the` for Northeast, West Coast, Midwest and United States. No article for others (West Midlands, US Pacific, designated area B, …). 73 scored requests have an eligible scope with a null cap; there is no template for that (suggest "No spend cap."). |
| outcome-report | `"{region} qualifying outcome report for {ad_id}"` (no article, no trailing period) |
| secondary-report, settled | `"{Metric phrase} was {num} of {den} over {window_days} days."` |
| secondary-report, pending | `"{Metric phrase} is pending. Expected {Mon D of settles_on}."` |
| ad-limit | the `reason` text **verbatim** (planner.py already does this) |
| allocated delivery | `"{ad_id} ran in {the }{region} on {Mon D} and spent ${spend:g}."` |
| focus delivery | `"{ad_id} ran in {the }{region} on {Mon D}. ${spend:g} spent, {impressions:,} impressions, {clicks} clicks."` |
| ad (when the question asks about copy/wording: case_09, case_17) | `"{brand} ad copy, CTA, and linked creative."`, for each allocated ad, sorted by ad_id, placed after the allocated deliveries |

Event phrase = success_event with `_`→space, plus a few fixes: `in-store`, `test-mode`, `two-channel`, `Fold8`, `AI`, `Creme Bar`. Metric phrase = `metric.replace('_',' ').capitalize()` (so `Ai factory…` is lowercased by capitalize), plus hyphen fixes: `Seven-day`, `no-show`, `Two-channel`, `First-order`. All 30 success events in the scored set occur in the samples. The full map:

```
confirmed_eligible_kit_request: confirmed eligible kit request
net_fulfilled_featured_apple_unit: net fulfilled featured apple unit
first_fulfilled_attributed_app_order: first fulfilled attributed app order
confirmed_eligible_gift_claim: confirmed eligible gift claim
unique_confirmed_intended_guide_download: unique confirmed intended guide download
four_distinct_lines_active_and_ports_complete: four distinct lines active and ports complete
retained_eligible_stack_case_order: retained eligible stack case order
first_completed_eligible_trade_in_estimate: first completed eligible trade in estimate
retained_eligible_fold8_switcher_order: retained eligible Fold8 switcher order
unique_confirmed_ai_factory_guide_download: unique confirmed AI factory guide download
retained_eligible_playset_order: retained eligible playset order
attended_qualified_token_spend_demo: attended qualified token spend demo
first_confirmed_two_channel_cross_post: first confirmed two-channel cross post
eligible_attributed_first_app_open: eligible attributed first app open
fulfilled_featured_multipack_order: fulfilled featured multipack order
verified_eligible_in_store_purchase: verified eligible in-store purchase
attended_eligible_kangoo_e_tech_test_drive: attended eligible kangoo e tech test drive
fulfilled_eligible_first_grocery_order: fulfilled eligible first grocery order
first_paid_delivered_eligible_app_order: first paid delivered eligible app order
retained_eligible_air_monarch_iv_order: retained eligible air monarch iv order
fulfilled_first_app_order_from_new_install: fulfilled first app order from new install
fulfilled_paid_featured_tiramisu_drink_order: fulfilled paid featured tiramisu drink order
first_completed_assigned_test_mode_checkout: first completed assigned test-mode checkout
verified_first_published_working_project: verified first published working project
retained_eligible_soundgear_clips_order: retained eligible soundgear clips order
retained_eligible_coastal_collection_order: retained eligible coastal collection order
retained_order_with_featured_creme_bar: retained order with featured Creme Bar
verified_first_sandbox_campaign_published: verified first sandbox campaign published
first_submitted_review_of_passing_agent_change: first submitted review of passing agent change
first_verified_assigned_workflow_after_install: first verified assigned workflow after install
```
(The scored set has 23 secondary metrics that are not in the samples; use the generic capitalize-plus-hyphen rule for them.)

### Focus deliveries (written per question; 15 refs in 13 cases)
These are the delivery the question asks about: usually the tempting option that was not funded. Observed types:
- **Ineligible-scope "trap" delivery** with the volume named in the question: case_02 delivery_20 (30 requests, scope_35 ineligible), case_15 delivery_249 ("historic area B delivery"), case_29 delivery_481 (Mexico City archive).
- **Eligible volume leader that fails the secondary**: case_03 delivery_35 ("most eligible fulfilled units"), case_11 delivery_169 ("largest number of confirmed downloads"), case_14 delivery_227, case_23 delivery_379 ("apparent winner on fulfilled volume"), case_22 delivery_364 (install leader ad_98, from the funnel `installs` count, not outcomes).
- **Pending candidate** the question asks about: case_01 delivery_04, case_04 delivery_47, case_13 delivery_203 and delivery_209, case_19 delivery_303, case_22 delivery_355, case_24 delivery_391 ("blank" misroute).
- **Zero-cap ad-limit pair**: case_17 delivery_271.
- Cases whose question names no specific alternative have no focus ref (case_05–10, 12, 16, 18, 20, 21, 25–28, 31).

A workable heuristic: if the question says "most/largest/leader/apparent winner/stronger", cite the max-outcome (or max-funnel) unfunded delivery in the named market, including ineligible scopes. If it says "pending/unfinished/blank/tomorrow", cite the unfunded eligible pending pair(s).

### Other extras (groups A and C)
- `ab-test_XX`: cited whenever a completed comparison is analyzed (case_01, case_32). Detail is a short description ("Randomized test changed both cup composition and flavor").
- `video-segment_XX`: the segment behind the creative edit, plus any segment the question compares. Detail: `"0–3s in delivery_520: 980 starts, 598 reaching the end, 7 CTA clicks."` or `"The pickup-time selector at 00:04–00:07.8 drew 29 CTA clicks from 549 playbacks at the segment start."`
- `ad_XX`: the base ad of the creative edit and the compared ad, with a one-line description of the creative ("Single-cup oolong still", "Two-cup matcha still", "Route-fit ad"), and peer ads (case_33 ad_91).
- Peer delivery (case_33 delivery_736): "The peer ran in a different flight with a different offer."
- In group C, a focus-style delivery for the unfunded compared ad also appears (case_32 delivery_518, case_35 delivery_521, case_636/637 delivery_811/813).
- **No ref type cites a brief or a media path.** `source_id` types seen: case, scope, outcome-report, secondary-report, ad-limit, delivery, ad, ab-test, video-segment.

## 3. comparisons_json and creative_recommendations_json

### When they appear
| Case | Trigger in the question | Output |
|---|---|---|
| case_01 | "using the completed Boston comparison … propose a single opening-shot test with a timestamp" | analyzed + proposed, 1 creative |
| case_30 | "write a testable sentence … specify the qualifying review result that would justify switching the copy" | proposed, 1 creative (copy) |
| case_32 | "from the finished test … specify a follow-up that can isolate the framing claim" | analyzed + proposed, 1 creative (image) |
| case_33 | "Propose an approved delivery-message test" | proposed, 1 creative (copy) |
| case_34 | "Recommend a single opening edit for a future test, give its timestamp" | proposed, 1 creative (video) |
| case_636/637 | "Draft a controlled test" / "sketch the two-arm … test", with a price per arm | proposed with cost fields, 1 creative (copy) |

- **Analyzed** comparisons appear exactly when an `ab_tests` row (reported_on <= as_of; case_32 has a tie on the as_of date) covers a candidate delivery. Only ab-test_01 and ab-test_32 qualify in the samples. That rule (planner's) matches.
- **Proposed** appears only when the question explicitly asks for a test/edit/follow-up. Every other bulk case has `[]` for both columns.
- **False positives of planner's regex**: case_08 "stress-test", case_24 "test-mode", case_28 "test whether" all produce a proposed test and creative, but the samples have `[]`. **False negative**: case_30 ("testable", "tests"). Suggested trigger: match propose/draft/sketch/recommend/specify/write followed by test, follow-up, edit or experiment, or "a future test"; exclude "stress-test", "test-mode", "test whether", "test drive".
- **Creative recommendations: one per proposed test**, on the base ad of that test (7 of 7). The base is the funded ad the test is about (case_01 ad_13 Seattle video, case_30 ad_137, case_32 ad_102, case_33 ad_85, 636/637 ad_139), or the only candidate when nothing is funded (case_34 ad_13). planner.py drops the creative when there is no funded base (case_34).

### Analyzed shape
`{"status":"analyzed","comparison_id":"ab-test_XX","arms":["arm_01","arm_02"],"varied":[...],"held_fixed":[...],"finding":"..."}`
- `held_fixed` = the list after "Both arms shared" in `ab_tests.held_fixed`, normalized: "CTA label"→"CTA", "total arm spend"→"spend", and **"delivery dates" dropped**. ab-test_01 gives [copy, CTA, offer, audience, placement, spend]; ab-test_32 gives [audience, placement, caption, spend]. planner.py emits the raw sentence.
- `varied` = short tokens from the last sentence of `changed_element`: "video attached versus text only"; ["flavor","composition"] for "changed in both cup composition and featured flavor".
- `finding` is prose. It gives per-arm primary (in $ per outcome, rounded naturally: "$6", "$2 each"), per-arm secondary percent, pass/fail against the limit, spend per arm when equal ("At $36 per arm"), the relative lift (18/12 → "50% lift"), and a caveat when more than one element changed ("Both the flavor and cup count changed").

### Proposed shape
`{"status":"proposed","comparison_id":null,"arms":[2 short names],"varied":[1 item],"held_fixed":[3–7 items],"decision_rule":"..."}`
- decision_rule template: `"Switch if {the edit} lowers cost per {outcome phrase} and {secondary phrase} stay(s) at or below {limit}%[ after both arms settle]."` Variants add "Otherwise keep …" or "Split the eligible audience at random. Once results settle, switch to B if … Keep A if the result is unclear."
- Price fields appear only when the question gives a per-arm price (case_636/637): `"estimated_cost_usd": 2*per_arm + fees` (int 50), `"available_for_test_usd": unallocated_budget_usd` after rollout (60 or 30), `"fits_budget": cost <= available`.
  - **`fits_deadline` never appears** in the samples; include it only when the question gives a date for the test result.
  - planner.py's PRICE regex misses "$25-per-arm minimum" (case_637), so it emits no cost fields there. It also emits floats (50.0).
- `arms` naming: "current opening" / "order ahead shown first"; "Current ad_85 copy" / "ad_85 with the approved first-order delivery message"; "A: ad_139 with …" / "B: …".

### Creative shape
Keys: `ad_variant_id`, `element`, `proposed_change` (always), plus:
- `reference` when a timestamp, copy line or image detail matters (5 of 7)
- `reason` and `source_id` when a record backs the edit (a video-segment or the ad itself) (4 of 7)

**Video edits** (case_01, case_34):
- Pick the segment with the **highest cta_clicks / playbacks_at_start** among the base delivery's segments. That gives video-segment_02 at 36/690 = 5.22 and video-segment_473 at 29/549 = 5.28; planner.py's selection is correct.
- Format `reference` as `MM:SS–MM:SS` with an en dash, and fractional seconds when ms%1000≠0: `00:03–00:04`, `00:04–00:07.8`. planner.py prints `3s–4s`.
- `reason` quotes the counts: "29 CTA clicks from 549 starts"; the rationale gives "5.28 per 100" vs "0.71" for the opening.

**Image edit** (case_32): `element:"cup count"`, `reference` = image detail, no source_id. planner.py falls back to a copy edit.

**Copy edit** (636/637): `reference` = the exact sentence being replaced ("Run the assigned steps and check the result in your practice organization."), `source_id` = ad id. Case_30 and case_33 give only element and proposed_change.

## 4. rationale
- 127–256 characters (mean 177), 2–4 sentences (mean 3), 22–43 words. Plain, declarative and present tense, with no "I".
- 25 of 37 mention an ad id (sentence-initial "Ad_08" is capitalized). 14 cite a %, 16 cite a $. They use curly apostrophes (’); no straight ones appear.
- Content: (1) the funded choice, often with its primary metric. (2) Why the obvious alternative was rejected (fails the limit, pending until {date}, ineligible audience, zero cap, report after the deadline). (3) Whatever specific number the question asks for (rate if one more failure: "12.50%"; cushion "4.12 points"; claims per $100 "41.51"; "$3 more" headroom; net per dollar "$5.39 versus $4.70"). (4) If there is a test: what to test and the switch condition.
- The budget is rarely restated, and unallocated money is explained only when the question asks (case_35 "$20 left", case_637 "$20 more than the balance").
- planner.py's templated rationale ("Fund ad_x in scope_y (...). Each passes …") is longer and uses raw metric names and scope ids, and it ignores the question's specific ask.

## 5. Every nonstandard or extra key in the sample JSON
- decision_metrics: `spend_usd`, `qualifying_outcomes` (top level), `secondary.numerator`, `secondary.denominator` (636/637 only).
- creative_recommendations: `reason`, `source_id`.
- comparisons: `finding` (analyzed), `decision_rule` (proposed), `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`.
- No `fits_deadline`, no uncertainty bounds, no forecast/projected fields, no sample sizes, and no `result_date` anywhere.
- allocations_json: only the standard keys. `allocation_usd` is always an int. `unallocated_budget_usd` is written as an int string when whole.
- Formatting: compact separators (`","`, `":"`) and raw UTF-8 (curly quotes, en dashes unescaped).

## 6. Gaps between the current planner.py and the samples (from plancmp.py)
1. **Rounding**: `r2` adds 1e-12, which gives 10 wrong values in 7 cases. Use plain `round(x,2)`.
2. **evidence_refs is missing the allocated-delivery refs in every case** (and the focus, ad, peer and segment refs). Only the IDs in prefix items 1–2 match.
   - All the detail strings differ from the templates: the case detail, "Scope eligible; spend cap 77.0", "Qualifying outcome report for …", and the secondary detail with no counts or pending date.
   - case_01: the planner adds scope_110 and outcome-report_08, which the hand-written sample leaves out.
3. **Test trigger**: false positives on case_08, case_24 and case_28 (extra proposed test, creative and video-segment ref) and a false negative on case_30.
   - case_34: no creative, because nothing is funded.
   - case_32: wrong element (copy instead of image).
   - case_637: no cost fields (regex), and the cost values are floats.
4. **Analyzed comparison**: varied/held_fixed are raw sentences rather than short tokens ("delivery dates" should be dropped), and the finding is machine-style.
5. **Secondary keys**: numerator/denominator are always emitted (the template leaves them out). Pending is handled correctly, but there is no `unavailable` for zero outcomes or a zero denominator (only den==0 is mapped).
6. **Metrics order**: sorted by score. The samples are random (bulk) or in delivery order (others). Recommend delivery order.
7. **Rationale**: templated and too long. It needs to answer the question in 2–4 short sentences of about 180 characters.
