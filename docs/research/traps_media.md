# Data traps and media plan: "Are the Campaigns Working?"

Scope: everything below was measured directly from `dataset/*.sqlite`, `marketing_requests.csv` (500 scored), `sample_marketing_requests.csv` / `sample_output.csv` (37 samples). Helper scripts: `/tmp/claude-0/s/817726826738/scratchpad/research/scripts/db.py` (attaches all DBs and CSVs into one sqlite connection; `python3 db.py "<sql>"`) and `dump.py <case_id>` (prints scopes, deliveries, outcome/secondary reports, limits, A/B rows and video segments for a case).

Notation: "visible" means `reported_on <= as_of` (inclusive; sample case_01 uses secondary-report_04 reported on as_of=2026-06-05).

---

## PART A: DATA TRAPS

### A0. Join graph (no surprises, but needed to avoid the traps)
- Every request `case_id` has ≥1 scope (1–4 scopes per case, avg 2.2). Scopes are case-private: a scope belongs to one case, deliveries belong to one scope, so a delivery belongs to exactly one case. 1–20 deliveries per case (avg 3.9).
- All 2,155 deliveries join to `ads`; no delivery has an ad whose `campaign_id` differs from the request's campaign (0 rows). There are no deliveries dated after `as_of` (0 rows). These are not traps in this dataset.
- 3 eligible=0 scopes have no deliveries at all.

### A1. Scopes with `case_id IS NULL` (peer/archive)
- 45 scopes, all with `eligible` and `max_spend_usd` NULL, each holding exactly 1 delivery, and **every one is a peer ad** (`ad_source='peer'`). Brands include Best Buy, Dunkin', Lindt, Google Pixel, Ford Pro UK, Meesho, New Balance, Gong cha Vietnam, Square and Anker soundcore. Examples: scope_1091 (New Balance, delivery_1977), scope_1096 (Meesho), scope_259–286.
- Peer deliveries are reachable **only through `ads.campaign_id = request.campaign_id AND ad_source='peer'`** → delivery_report. Filtering ads by campaign_id alone silently mixes 14 peer ads (ad_10, ad_17, ad_20, ad_44, ad_77, ad_78, ad_88, ad_91, ad_95, ad_105, ad_109, ad_110, ad_119, ad_122) into the fundable pool.
- Peer outcome events never equal the client's success_event. Examples: `verified_in_store_footwear_sale`, `fulfilled_garmin_unit`, `retained_aeroclip_order`, `completed_messaging_feature_demo`, `attended_ranger_test_drive`. Peer funnel rows use other windows too: `engagement_interaction` over a 2-week reporting window, and "Tracked starts of the next step in the peer exercise".
- **Rule:** never fund peer ads, and never treat their numbers as a benchmark, because the goal, event and window differ. Use them only as a source of creative ideas, quoting the peer copy or image detail. Sample case_33 does this: Meesho's "free delivery" line is worth testing, "but it also ran with a first-order discount … can't set a fair benchmark".
- "Archive" in questions (case_15, case_29, the "A past campaign report looks stronger" template ×38) refers to **the case's own eligible=0 scopes**, not to NULL-case scopes. Sample case_29: "Mexico City is out of scope even with 27 verified publishes".

### A2. Ineligible scopes and dimension mismatches
- Case scopes: 726 eligible=1 and 468 eligible=0. Ineligibility encodes country (non-target countries such as MX, CA, IE, JP, SG and VN), language (es-US, hi-IN, cy-GB, ko-KR, ja-JP, …), device/OS (desktop/web vs mobile, e.g. case_49 scope_667/669), age band, and audience text such as "Open prospecting outside the assigned eligibility cohort" (5 scopes, all eligible=0).
- Odd formatting appears only in eligible=0 rows: en-dash age bands ("25–44", "18–34", "20–49"). Do **not** string-compare dimensions; trust the `eligible` flag.
- Trap: the same city appears with both eligible and ineligible scopes, which differ by language, device, platform or audience. Sample case_02: "Chicago's 30-request line came from an ineligible audience. Use ad_04 there". Sample case_15: ad_64's 30 first opens came from an es-US scope. Aggregating by region name is wrong. **Rule:** compute metrics and allocate per `scope_id`, and only for eligible=1 scopes. Ineligible deliveries may be cited in evidence_refs to explain why they were excluded; samples list only eligible scopes in decision_metrics.
- **eligible=1 but `max_spend_usd = 0`:** 29 scopes (e.g. case_15 scope_73, case_04, case_08, case_19, case_29, …). The scope is eligible but cannot take money. Samples say "area A has a zero spend cap" and "Delhi NCR has no spend room".
- **eligible=1 but `max_spend_usd IS NULL`:** 80 scopes, all in scored requests, none in samples (e.g. case_38 scope_329, case_60 scope_342, case_63 scope_345, case_370 scope_883/884). There is no scope cap, so the binding cap is the active ad_limit, else the budget. In 62 of these 80 scopes an ad_limit exists. This is an untested edge: decide NULL = "no scope cap" explicitly.
- Language: when language matters, check **both** `case_scopes.language` / audience text and the ad-copy script. Examples:
  - case_640/641: scope_1458 is te-IN, "(Telugu preferred)"; ad_189 has Telugu copy and ad_85 English.
  - case_638/639: mr-IN, "Preferred language: Marathi"; ad_188 has Devanagari copy.
  - case_642/643: es-US Spanish arm.
  - ad-limit_911/921: "A shared image and English button do not establish body-copy language". Judge language from `ad_copy`, not the image or CTA.

### A3. Outcome reports: cutoff, pending, revisions, definitions
Counts below cover the request deliveries (scored + samples):
- **reported_on > as_of:** 54 outcome rows in scored cases and 0 in samples. Examples: case_76 delivery_850, where a signed review (128) arrives 2026-12-12, after as_of 12-11, so the visible count is 288. case_83 delivery_855 settles on 04-30. Ignore these rows.
- **Pending rows** (`count IS NULL`, `settles_on` set, definition "Qualification review still open for this cohort."): 62.
  - 32 still pending at as_of. Report status `pending` and say whether `settles_on` lands before or after `decision_deadline`. Samples case_13 and case_19 say "report arrives Jan 23, a day after the booking deadline" and "due Jul 8".
  - 30 have a later settled row. The settled row is visible when its reported_on ≤ as_of (e.g. case_43: pending 03-21, settled 20 on 03-24 = as_of), so use the settled count. Otherwise stay pending (e.g. case_87: settled 06-07 > as_of 06-02).
- **Multiple reports per (delivery, event):** 167 groups overall, 114 with ≥2 visible rows. Patterns:
  1. 60 groups: plain row, then "Final attributed outcome for the randomized placement pilot. Deduplicated within the assignment roster…". The count is **revised down** (e.g. case_249 delivery_1531: 152 → 28 and delivery_1532: 88 → 38, final reported on as_of). Use the final row.
  2. 42 groups: plain row, then "Signed review replacing the cumulative snapshot. Exclusions include …". Always **down** (case_63 delivery_837: 88 → 48). The signed review wins when visible.
  3. 60 groups: pending, then "Final unique qualifying outcomes after reconciliation". The final row wins when visible.
  4. delivery_649 (case_161): 90, then "Signed return reconciliation. Seven of the 90 originally credited orders were returned" → 83.
  5. **Latest is not always right.** delivery_1061 (case_323) has signed 23 → signed 13 → "Operational dashboard export. Rolling 14-day request submissions … repeated household submissions and pending model checks" = 27, reported 01-29 = as_of. delivery_923 (case_164) is the same with the order shuffled. The question says the latest *signed* reconciliation wins and the operational export only "helps explain demand". **Rule:** discard rows whose definition contains "Operational dashboard export", "Dashboard placeholder" or "planning attribution".
  6. delivery_698/699 (case_58/565): "First verified campaign publication… Migration reconciliation pending" (pending on as_of, settles 09-01 after the 08-31 deadline). The arm is not usable today.
- **Outcome-selection rule:** among rows with `stage='outcome' AND event = success_event AND reported_on <= as_of AND definition not in the disqualified list`, take the row with the max `reported_on`. NULL count means pending. In request scopes every outcome-stage event equals the success_event (0 mismatches), so event mismatches only occur on peer rows.
- **Funnel decoys** (never use as the primary): `planning_deck_credited_outcomes` (34 rows, "Planning deck labels this result as ad_X across two delivery records. This is a planning attribution"; template "The latest performance deck credits one creative…" ×34), `dashboard_display_count` ("Dashboard placeholder. The signed qualifying outcome report controls the decision"), `landing_page_session` / `landing_engaged_session` ("final day is incomplete / partial export"), `outbound_click` ("Paid outbound clicks. Reporting window …", the "past campaign report" archive extracts), `guide_form_submitted`, installs, order starts and carts. The "client asks why X and the final result disagree" templates (case_65, 67, 199, 202, 329, 548, …) explicitly contrast a funnel event with the outcome. Sample case_22 ranks by installs vs first orders, and sample case_06 contrasts form submissions with confirmed downloads.
- One definition carries a denominator hint: delivery_2296 (case_513), "Counts paid orders with a fulfilled pickup record… The cancellation review covers the full paid pickup cohort". The cancellation rate's denominator is orders placed (348), not fulfilled orders (138).
- **Zero outcomes:** 20 outcome rows have count 0 (e.g. case_55 delivery_828, case_83, case_109, case_119, case_124, case_168). Cost per outcome is undefined: use `value:null, status:"unavailable"`. Never divide. The "client asks whether to revise the next creative" template (×20) has the account note "Recommend a follow-up creative test for ad_46 only if the current cohort has a settled count of zero". Here the zero often settles exactly on as_of (case_55: pending 08-16, then 0 on 08-19 = as_of), so the condition is met.

### A4. Secondary reports
- **Similar-but-wrong metric names** inside the same case: 10 cases with 30 rows. Examples: case_76/380 need `approved_poster_share_of_qr_entries` (≥88/85) but also carry `rejected_eligible_area_claim_rate`. Others: case_189/358 `correct_practice_org_share_of_workflow_starts` vs `workflow_verification_failure_rate`, case_382/429 `first_attempt_assigned_test_link_share` vs `live_mode_misrouting_rate`, case_349/431 `intended_audience_share_of_delivered_guides` vs `failed_guide_delivery_rate`, case_209/389 `target_company_share_of_booked_demos` vs `qualified_demo_no_show_rate`. Request metric names also vary by case within one campaign (e.g. case_20 `first_delivery_failure_rate` vs case_33 `first_order_delivery_failure_rate`). **Rule:** exact match on `request.secondary_metric`. Every case has at least one row of its exact metric.
- **Operators:** 48 visible rows are judged with `>=` (success/share floors). Apply the request operator literally. 25 visible rows sit **exactly on the limit** (e.g. case_412 secondary-report_627, case_38 secondary-report_883 (82/1025 = 8.0% vs ≤8), case_116, case_179). Equality passes. Sample case_25: "47 of 50 meet the floor exactly". Sample case_15: 1/20 = 5% passes ≤5. Compare unrounded fractions (no rows fall within 0.05 pp of a limit, so rounding is safe at 2 dp).
- **Pending (numerator NULL, denominator known, settles_on):** 12 in scored rows and 65 in samples. At as_of, every visible pending row settles after as_of (77 rows, 0 settle on or before it). Status is `pending` with `meets_limit:null`. Sample case_01 marks secondary-report_04 pending even though secondary-report_05 (0/28) exists, because that one is reported 06-08, after as_of. Sample case_24 contrasts a **measured zero** (0/30, confirmed, passes) with a **blank** (pending, cannot clear). Use the known denominator for best/worst-case bounds when asked (case_04 "would it beat if cleared"; case_642/643 give the 98/100 adjudicated arithmetic in the question).
- **reported_on > as_of:** 11 scored rows and 60 sample rows (mostly the "settled later" half of a pending pair).
- **Revisions:** 76 (delivery, metric) groups have >1 row and 6 have ≥2 visible. The latest visible row wins, even when it moves the wrong way:
  - case_513 delivery_2296: 18/348 (5.2%) → 31/348 (8.9%) on 07-23 fails ≤8.
  - case_161 delivery_649: two 215-denominator returns reviews.
  - case_189 delivery_947: settled → **pending** (latest is pending). The question says "use its latest published snapshot even if reconciliation is pending… If the latest audit is pending, defer that ad".
- No secondary row has denominator 0 or NULL. Denominators come from funnel cohorts (orders placed, installs, deliveries attempted) and are **not** the outcome count. Use the report's own numerator/denominator. Sample case_07 pools 2/28 across cohorts. 237 rows have denominator <20 (small cohorts), and the sample "stress test" questions compute (n+1)/d with d fixed (case_08: 2/16 = 12.5%; case_28: 2/21 = 9.52%; case_25: 46/50 = 92%; case_27: $42 per reversed order).
- `window_days` varies (2–8). It matters only for test timing, not as a disqualifier.

### A5. ad_limits (792 rows, 424 (case, scope, ad) groups)
- Never orphaned: every limit's (scope, ad) has a delivery, and every limit's scope belongs to a case.
- **Selection rule (holds for all 184 groups with >1 active candidate, no ties):** active limit = the row with the max `reported_on` among rows with `reported_on <= as_of AND effective_on <= as_of`. In all 184 groups the latest active row is never a provisional/preliminary one.
- Trap classes:
  1. **reported_on > as_of** (116 rows; invisible even if effective before the deadline). Examples: "Revised placement clearance after the next inventory check" (case_50 ad-limit_11, effective 01-28 between as_of 01-27 and deadline 01-30), "Next booking proposal. Different slot requirements…" (60), "Next-cycle finance revision … Not approved for the current booking" (12, e.g. case_59 ad-limit_738).
  2. **Visible but not yet effective** (`reported_on <= as_of < effective_on`, 68 rows): "Next allocation window after the current booking closes" (34) and "Next release for …" (34, reported on as_of, effective after the deadline). Example: case_370 ad-limit_310 = $160 effective 03-29 > deadline 03-28, while the active ad-limit_309 = $0.
  3. **Superseded provisional/preliminary** rows (162): "Earlier provisional allocation limit", "Provisional clearance before the placement review", "Earlier provisional booking quote. The signed quote supersedes it", "Preliminary slot spec superseded by the signed handoff", "Provisional accelerated quote … roster had not been deduplicated". These are older and lose.
  4. **Zero caps:** 21 rows with max 0 (17 also have remaining_capacity 0). Examples: "Updated operations approval … Availability is local and cannot be transferred" (do not move that money to another scope), "The creative names the other market's parlour" (ad-limit_02/03/04; sample case_17), "The dealer on this route has no remaining eligible appointments" (ad-limit_07; sample case_35).
  5. **Ad limit vs scope cap:** the effective cap is `min(scope cap, active ad limit, remaining budget)`. In 22 visible rows the ad limit exceeds the scope cap (e.g. ad-limit_137 $125 vs scope $20). Ad limits and other ads in the same scope **share the scope cap**: sample case_16 has ad_69 $30 (ad cap) + ad_70 $45 = scope_93 $75, and sample case_26 has ad_120 $25 + ad_117 $50 in scope_70. Sample case_01: ad-limit_01 $55 binds under the Boston scope cap of $70, leaving $15 unallocated.
  6. `remaining_capacity` is non-NULL in only 18 rows: 17 are 0 and one is ad-limit_01 = 12 (non-binding). Treat 0 as blocked.
  7. **Indivisible blocks** (20 rows, e.g. ad-limit_707 "Signed indivisible booking … $131 total … No partial placement"; cases 54, 63, 197, 247, 307, 308, 440, 477, 520, 586). Book 0 or 1 whole block. Projected outcomes = floor(block / historical spend × historical outcomes) for that delivery. Check the settled secondary.
  8. **Economics in the reason text** (net_value; 20 rows "Signed account finance terms for this full $N booking. Contribution is $N per qualifying order … before the per-order incentive"; cases 59, 145, 245, 282, 291, 343, 346, 470, 518). Net = floor(price × outcomes/spend) × (contribution − request.incentive_cost_usd) − price. Leave the budget unallocated if net ≤ 0.
  9. **Test-slot terms embedded in reason text** (the test is priced from the limit, not the request):
     - ad-limit_10/13 (case_50/88): "New York test slot is January 28. Media floor $22 for each arm and readout setup $6 once. Each arm must book 15 distinct recipients, with 34 available per arm and 18 assigned per arm per day. Allow two days after delivery… The start date is day zero". So cost = 2×22+6 = $50, delivery days = ceil(15/18) = 1, result date = 01-28 + 1 + 2 = 01-31.
     - ad-limit_22/25 (case_138/426): "$23 per arm with no setup charge; 19 per arm, 24 available, 21 per arm per day; two review days". The talent start date differs (12-10 vs 12-11), which flips whether the result lands by 12-13.
     - ad-limit_698/701 (case_433/459): "Standard $28 total, 24 per arm, 30 available, 12/day; Accelerated $22 total, 16 per arm, 16/day, 17 (case_433) vs 13 (case_459) approved unique users per arm; mutually exclusive". Note the "$N total" covers both arms, unlike the per-arm figure in the request-level slots. The provisional quote ad-limit_697 ($19, 28 available, roster not deduplicated) is superseded. ad-limit_699 (adds 8 recipients) is reported after as_of.
     - Request-level test prices: "≥$N media per arm [plus one-time $N setup fee]" (template ×14: case_91, 121, 122, 153, 233, 374, 490, …; samples case_636/637). Cost = 2×arm + fee, compared with the budget left after rollout. `unallocated_budget_usd` excludes the test.
  10. **Shared caps in the question:** "The shared cap covers ad_135 and ad_136 together. The shared cap published and effective on 2026-09-29 was $133 … on 2026-10-05 is $110" (template ×18, case_82, 143, …). Apply the latest effective value ≤ as_of across **both** ads combined. All 42 "published and effective on" dates in questions are before as_of.
  11. **Creative-compliance limits** (signed trafficking handoffs and placement sign-offs, about 150 rows). These gate *which ad may receive money* based on what the media shows. Details are in Part B. Families:
      - Preliminary (superseded) / Signed handoff (active) / Next proposal (reported after as_of). Mirror cases swap which requirement is signed, e.g. case_71 vs case_192, case_78 vs case_588, case_93 vs case_454, case_305 vs case_409, case_241 vs case_579, case_388 vs case_455. The same question text has opposite answers.
      - "Cross-check this unit against the same placement sign-off" means the placement-level requirement is repeated on the other ad's row. Each ad must independently satisfy it (case_236, 570, 75, 103, 101, 513, 188, 303, 237, 614, 162, 625).
      - Caps can differ between the two ads' active rows (case_236: ad_13 $105 vs ad_12 $130).

### A6. A/B tests (210 rows, 98 comparisons)
- No comparison has `reported_on > as_of` (0 rows), so that trap does not occur here, but keep the filter.
- **Arms spanning several deliveries:** 14 comparisons (ab-test_52, 58, 107, 161, 219, 355, 412, 449, 457, 541, 565, 596, 638, 639). Pool only when the assignment text supports it:
  - **Pool:** "independent post-flight roster reconciliation found one eligible assignment per subject … disjoint subjects" (ab-test_107, 355) and "The assigned treatment has multiple deliveries" in the same randomized audience (ab-test_638).
  - **Do not pool:** a "Refill delivery under the treatment label. Scope recorded separately" sitting in an **eligible=0 "Open prospecting outside the assigned eligibility cohort"** scope (ab-test_52 delivery_623, ab-test_219 delivery_541, ab-test_541, ab-test_596; 4 comparisons have an ineligible arm delivery). In case_219, pooling gives treatment $880/192 = $4.58 vs control $8.46, while eligible-only gives $528/48 = $11.00, so the "caption lift" reverses. Also watch "automatic audience expansion replenished the edit … never used the assignment roster" and "Receipt counts reconcile within each delivery only. No cross-list … key".
  - **Not usable yet:** ab-test_58/565, where "publisher check for both treatment batches is still open" and the arm outcomes are pending past the deadline.
  - **Adjust:** ab-test_161/449, where "returns team added seven returns for the second treatment block" (signed reconciliation 90 → 83).
- **changed_element may hide extra differences:** "The planned comparison changed the presentation. The traffic handoff also reports a CTA difference. Use the ad catalog and the delivery playback window to verify the treatment" (e.g. ab-test_249: ad_192 Learn More vs ad_193 Install Now, *and* the played windows differ). Credit a single element only when one thing changed. Sample case_32: "The test also changed flavor, so cup count needs its own test".
- Arm outcomes still follow A3: case_249's arm counts are the "Final attributed outcome" rows, not the earlier plain rows.

### A7. Video segment metrics (594 rows, 270 deliveries, 28 videos, 43 cases: 26 scored and 17 sample)
- No segment row is reported after as_of. Segments are contiguous and chained (`playbacks_at_end` = next segment's `playbacks_at_start`), and the first `playbacks_at_start` equals `delivery.video_starts`.
- **Played window = [min start, max end] of the delivery's segments**, measured on the original video. Only 10 deliveries cover the full file. 236 start at 0 and stop early (e.g. delivery_1531 0–3.9 s of a 10 s file). **24 deliveries start mid-video**, i.e. the served cut is an excerpt of the master: case_71/192 ad_200 0.4–4.4 s vs ad_201 31.7–35.8 s of the same JBL master; case_127/612 AT&T 1.7–5.4 s vs 7.2–11.6 s; case_216/456, 126/228, 268/627, 376/536, 391/435. "Check the portion that actually ran" means: judge the handoff against frames *inside that window only*.
- Example: ad-limit_771/772 (case_249) set "maximum 4-second video slot. The played portion must fit the slot and show the order-ahead message". ad_192 played 0–3.9 s and "Order ahead in the app" appears at about 3–4 s, so it passes. ad_193 played 0–10.005 s, so it fails the slot.
- Segment engagement metrics, as used in the samples: CTA clicks per 100 playbacks at segment start (sample case_34: 29/549 = 5.28 vs 7/980 = 0.71) and drop-off (`playbacks_at_end/start`). Cite the window as mm:ss–mm:ss (e.g. "00:03–00:04", "00:04–00:07.8") together with the segment_report_id.

### A8. Question-level rules that override defaults (grep these phrases)
- "Require at least N confirmed outcomes before funding an unproven option" (×40)
- "Use the settled historical secondary rate" (×20; indivisible blocks / net value)
- "Book at most one complete block … Round the projected count down" (×10)
- "reservations are full-budget alternatives … leave the budget unallocated if neither offers positive net value" (×10)
- "The audited rate must be at least N%" with an explicit numerator/denominator definition (×10)
- "Use delivery_X as the reference extract" (×57). In the 38 past-report cases this is an own-case eligible=0 delivery with only `outbound_click`, so it is not usable. In 17 peer-idea cases it is a NULL-case peer delivery. In case_190/193 the "Gong cha" reference is actually a CHAGEE delivery in an ineligible scope.
- Signed figures embedded in the question (contribution terms, the Stripe 98/100 audit, Starbucks fixed booking options in case_293/442, which differ only by an extra "12% cap in every funded market").
- **Twin cases:** 171 pairs (342 of the 500 scored requests) share word-for-word identical question text but differ in data (mirrored handoffs, different counts, dates or caps). The answer must come from the data, never from question-text caching.

### A9. Allocation conventions confirmed by the 37 samples
- Every sample allocation goes to an eligible=1 scope of the case, to an (ad, scope) pair **with its own delivery in that scope**, at most `min(scope cap, active ad limit)`. Allocations add up to budget − unallocated.
- Per-scope evidence: rank and gate each scope on its own outcome and secondary. Sample case_10 says "Each passes on its own returns data". Pooled multi-market figures are reported only when asked (case_06, case_07).
- Fill caps greedily in order of the objective, using the best passing ad per scope. Leave money unallocated when caps bind (case_01 $15, case_03 $112). Sample case_13 and case_34 allocate $0.
- Secondary at exactly the limit passes. Pending secondary means not fundable today (case_19, case_22, case_24).

---

## PART B: MEDIA / MULTIMODAL

### B1. Inventory (`dataset/media/`, 23 MB, 88 files, 39 brand folders)
- **28 MP4 videos**, about 575 s in total, H.264 without audio (no audio stream in any file, so "works without sound" is purely visual). Sizes run from 360×360 to 640×360, mostly 360×640 or 360×450, at 25–30 fps. Duration and size:

  | File | Duration | Size |
  | --- | --- | --- |
  | starbucks scheduled-pickup / payment-and-rewards | 10.0 s each | 228–259 KB |
  | att bring-your-phone-video | 12.0 s | |
  | amazon grocery ×2 | 15.0 s each | |
  | barnes-and-noble country-home | 30.0 s | |
  | barnes-and-noble cozy-cottage | 15.0 s | |
  | bose coastal-quietcomfort | 13.1 s | |
  | cadbury jeff 15s / jeff 6s / shushing-santa 10s | 15.0 / 6.1 / 10.0 s | |
  | cursor demo-first-review / review-agent | 26.4 / 27.9 s | |
  | dailyobjects camera-control | 49.6 s | 1.7 MB |
  | github automate-release-notes / one-patch | 12.0 / 15.0 s | |
  | hersheys 15s / 6s | 15.0 / 6.1 s | |
  | jbl getaway / training | 43.1 / 53.9 s | 3.0 / 3.8 MB |
  | lovable 15s / 35s | 15.0 / 34.6 s | |
  | red-bull festive 1 / 2 | 6.0 s each | |
  | samsung group-chats / quick-share | 15.0 s each | |
  | stripe get-paid / share-link | 25.9 / 46.3 s | |

- **60 JPEGs** (12–184 KB; 338×600 to 1080×1920). Two carousels: CHAGEE tiramisu-teas-1 has 3 slides (tiramisu-teas-2 is byte-identical) and DailyObjects fit-and-finish has 8 slides.
- `ads.media_path` quirks:
  - 8 ads have `''`: text-only units (e.g. ad_12 Starbucks text and ad_62).
  - 6 ads hold **newline-separated carousel lists** (ad_33/36/153: 8 slides; ad_103/104/106: 3 slides). Others reference one slide (ad_34 = slide 03 in-hand, ad_101 = 02 two-matcha, ad_102 = 01 one-oolong).
  - Many ads share one file (lovable 15s ×7, flipkart apparel ×9, ikea family-context ×5, stripe share-link ×6), so variants differ only in copy/CTA or played window.
  - 11 files are never referenced on their own.
  - `ad_copy` contains embedded newlines (prefix line + original copy), 3 ads have NULL copy and 16 have NULL CTA (e.g. CHAGEE ad_101/102 deliveries).
- **Filenames lie; judge by pixels:**
  - `apple/android-trade-in` shows a *dark iPhone* and `iphone-trade-in` a *silver iPhone*. ad-limit_899/903 talk about light-silver vs dark device hero.
  - `ikea/wall-anchoring-family-safety-…-preview-1642332730796213.jpg` is byte-identical to `wall-anchoring-dresser-1642332730796213.jpg` (the tilted-dresser image). `…general-…-preview-1881889356124209.jpg` is also a dresser-tilt image with the headline "Anchoring furniture keeps homes safer". Limits say "Check the media as served. A preview master is available for production reference".
  - Nike `on-and-off-field` = white upper with dark Swoosh and `work` = all-black. These map to the black/white-SKU handoffs.
  - Postman finserv vs general covers look identical at thumbnail size. Only the cover title differs ("Platform Engineering for Financial Services:" vs "API Platform Engineering:"), so you need a zoomed crop.
  - Renault titles "RENAULT KANGOO VAN" (discover-kangoo) vs "RENAULT KANGOO E-TECH ELECTRIC" (kangoo-electric-test-drive). Trim is in the artwork; "A caption alone does not establish trim".
  - Amul `nashik-scooping-parlour.jpg` prints **another store's address** ("PLOT NO-29 … WALUJ MAHANAGAR, SAMBHAJINAGAR … 431136") in the bottom band, y ≈ 490–520 of 600. The signed **top-76% crop** (456 px) removes it. That is why case_638 (crop allowed) can run the Panchvati copy and case_639 (full image only) cannot (ad-limit_703–706, case_52/457).
  - Ramp: cost-ownership art = "AI costs. Clearer ownership. See spend by team, project or key". Spend-visibility = "AI spend changed. Know why. Trace changes by provider and model".

### B2. Tooling in this container
- Available: `ffmpeg`/`ffprobe` 6.1.1, Pillow 13.0, numpy 2.5.3, and pip with PyPI reachable (`pip download rapidocr-onnxruntime` succeeded).
- Not available: OpenCV, tesseract and the `anthropic` SDK.
- Scene detection (`select='gt(scene,0.25)'`) finds 242 cuts, but **misses overlay-text changes**: the Starbucks pickup video has 2 cuts but 4 text states. Use fixed-interval sampling, not scene cuts alone.
- Frame grabs confirmed legible on-screen text at 180–200 px width for large overlays:
  - Starbucks: "Coffee break? We've got you." (0–2 s), "Order ahead in the app" (~3–4 s), "Pick the time that works for you" plus the pickup-time selector (~4–8 s), "Download the app and join" (~9 s).
  - Cadbury shushing-santa: "Send a free gift secretly to someone special" + "Search Cadbury Secret Santa" in the first second (fading in at 0.3 s).
  - Cadbury jeff: "Postal Service" booth sign + presenter.
  - JBL training: 0.4–4.4 s is forward-facing outdoor running with the caption "Signed up for a 5k with my runner sister… accidentally joined training camp", and 31.7–35.8 s is a side-on view with the blue open-ear clip visible.
  - Samsung quick-share: the "Quick Share" label is visible at ~11 s.
  - Small print (Postman cover titles, addresses) needs full-resolution or tiled crops.

### B3. Which requests need media (scored set)

| Group | Count | Case IDs | Media needed |
| --- | --- | --- | --- |
| "Decide what can go live today and cite the specific timestamp, image detail, or line of copy" (signed trafficking handoff, mirrored pairs) | 30 | 71, 78, 86, 93, 126, 127, 192, 216, 228, 241, 246, 249, 268, 305, 376, 379, 388, 391, 394, 397, 409, 435, 454, 455, 456, 536, 579, 588, 612, 627 | Frames **inside each delivery's played window** (video) or the served image vs the handoff requirement. Cite a timestamp, image detail or copy line. |
| Placement sign-off "Cross-check this unit" families | 12 | 75, 101, 103, 162, 188, 236, 237, 303, 513, 570, 614, 625 | Image/video content: e.g. two-matcha vs one-oolong still, gallery start card, silent graphic cut first second, video vs caption-only, provider/model art, trim title. |
| Amul storefront / address | 6 | 52, 457, 638, 639, 452, 595 | Address in the bottom band; top-76% crop. |
| "Which existing ad can we fund under the placement review, and what exactly should we keep visible?" | 20 | 61, 64, 132, 157, 171, 242, 257, 267, 276, 304, 326, 407, 451, 452, 516, 572, 581, 595, 599, 610 | Requirement named in text (e.g. "Apple Watch close-up", "AirPods Max 2 creative", "festive get-together multipack video", "Coastal Collection open-ear earbuds still", "Country Home play-focused creative"). Match by caption plus copy, not filename. |
| Peer idea ("Suggest one idea from the peer creative and cite the detail") | 19 | 68, 72, 106, 131, 160, 170, 176, 190, 193, 229, 283, 300, 331, 359, 371, 377, 384, 494, 601 | One image detail or copy line from a peer still (all 14 peer ads are JPEGs). |
| New still-image brief (Renault vs Ford Pro UK) | 1 | 275 | Brief built from Renault and Ford Pro UK creatives. |
| Opening/segment test proposals with timestamp | ~15 | e.g. 236, 219/412 (caption), 355/541 (opening line, copy), 86/397, 162, 237, 249/394 | Segment engagement + what is on screen at that time. |
| Text-only creative work (copy lines, CTA, language script; no pixels) | ~100 | "credits a single creative edit" ×30, A/B review ×18, test-slot ×14, shared-cap ×18, Telugu/Spanish/Marathi pairs | Usually none. Read `ad_copy`/`cta` and ab_tests text. |

Net: about 90–110 of 500 requests need pixel-level inspection, and about 60 are hard-gated by it (the allocation changes depending on what the frames or images show). All of them draw on the same ~58 distinct media files referenced by scored deliveries.

### B4. Level of inspection the samples imply
- **Quote on-screen text at a timestamp** tied to a segment ID. Sample case_01: `reference "00:03–00:04"`, "phone shot and the on-screen line 'Order ahead in the app'", source video-segment_02. Sample case_34: "pickup-time selector at 00:04–00:07.8", video-segment_473.
- **Image details:** count of cups, flavor, composition (sample case_32: "The winning still shows one Da Hong Pao oolong cup", matcha two-cup).
- **Peer copy/visual detail** (sample case_33, Meesho free-delivery line bundled with 35% first-order discount).
- **Exact copy lines** (case_636/637 quote the second sentence; case_30 a new sentence).
- Scored-set handoffs additionally need checks like:
  - presence or absence of a UI element (pickup-time selector, payment-method list, Highlights section, weekly shift schedule, Quick Share label, "Samsung presents")
  - framing (side-on vs forward-facing, laptop in or out of frame, green sweater)
  - colors (silver vs dark, white vs black shoe, dark-red case)
  - legibility of price and qualifier, a flavor wrapper "in the opening second"
  - title text (E-Tech vs Van, Financial Services label)
  - address text
  - first-second text for mute autoplay
  - whether the played window fits an N-second slot

### B5. Proposed practical approach (one-time, cached, deterministic lookup at plan time)
1. **Media manifest (no model):** for each file referenced by `ads.media_path`, store:
   - md5 (dedupes the CHAGEE and IKEA duplicates)
   - ffprobe duration, size and fps
   - carousel slide order (split media_path on `\n`)
   - for every delivery with segments, the played window = [min start, max end] plus the segment table

   Cache to JSON.
2. **Keyframes:**
   - Videos: sample every 0.5 s (about 1,150 frames in total) **plus** every distinct segment boundary ±0.1 s and segment midpoint (192 boundaries over 28 files), plus 0.3/0.7/1.0 s for first-second checks. Burn the timestamp into the corner.
   - Pack 8–12 frames per contact-sheet strip at about 240 px width, which keeps large overlay text legible. That is roughly 100–140 vision calls total.
   - Images: one full-resolution call per distinct file (about 50 after dedup), plus 2×2 tile crops for files with small print (Postman covers, Amul address band, Target/Garmin fine print).
3. **Vision captions (cache keyed by md5 + timestamp):** for each frame or image, ask for strict JSON:
   - `verbatim_text` (all on-screen text)
   - `people` (count, pose/orientation, clothing colors)
   - `product` (name, color/finish, count)
   - `ui_elements` (selectors, dialogs, labels)
   - `setting`
   - `logos/brand marks`
   - `framing` (close-up / side-on / front)
   - `addresses/locations`

   The cost is about 200 calls once and is reused across the 500 requests, so the plan-time cost is zero vision tokens.
4. **Window-scoped retrieval at plan time:** for (ad, delivery), select frames with `start <= t <= end` of the played window (whole file if no segments). Run handoff requirement checks against the caption JSON with a small rubric:
   - keyword/regex first, e.g. "Quick Share" in verbatim_text, "pickup time" UI, "E-TECH ELECTRIC" in title, "Financial Services" on cover, address string in the bottom band
   - otherwise an LLM yes/no with the frames' captions as the only evidence

   Emit the citing timestamp (`mm:ss–mm:ss`) and the segment_report_id whose range contains it.
5. **Slot-length checks are arithmetic:** `end − start <= slot_seconds` from the played window. The required message must appear inside the window.
6. **Crop rules are deterministic:** apply the crop (top 76%) with Pillow and re-run text detection on the cropped region only.
7. **Optional:** a local OCR (`pip install rapidocr-onnxruntime` into a venv) as a cross-check for verbatim text. Vision captions alone were sufficient in spot checks.
8. **Store a per-ad "creative card"** (copy, CTA, language script detected from Unicode ranges (Telugu U+0C00–0C7F, Devanagari U+0900–097F, Vietnamese diacritics), media type, slide list, caption digest). Use it for peer-idea and brief requests, so the planner quotes concrete details without re-viewing media.

### B6. Spot-check verdicts (examples of what the pipeline must produce)
- case_249/394: ad_192 played 0–3.9 s and shows "Order ahead in the app" (~3–4 s), so it fits the 4 s slot. ad_193 played 0–10.0 s, which exceeds the slot. Arms also differ in CTA (Learn More vs Install Now), so do not credit a single element.
- case_71: signed = training-story slot, so ad_200 (0.4–4.4 s, forward-facing run, training caption) qualifies. case_192: signed = side-on fit slot, so ad_201 (31.7–35.8 s, blue clip visible) qualifies.
- case_237: silent graphic cut with gift promise + "Search Cadbury Secret Santa" in the first second, so ad_23 (shushing-santa 10s) qualifies. case_614: live postal booth with Postal Service sign, so ad_21 (jeff 6s) qualifies.
- case_236: video must show a working pickup-time choice, so ad_13 qualifies (selector ~4–7.8 s, cap $105) and text-only ad_12 does not. case_570: caption-only, so ad_12 qualifies and ad_13 does not.
- case_513: card must show both matcha cups, so ad_101 (slide 02) matches, but its latest cancellation review is 31/348 = 8.9% > 8%, so the placement is blocked. ad_102 (one-oolong) is excluded.
- case_638: crop to top 76% removes the Sambhajinagar address, so the Panchvati copy can run. case_639: full image only, so it cannot.

---

## Summary
Main traps (all counted above):
1. **Cutoff filtering** on every table, with reported_on ≤ as_of inclusive: 54 outcome, 71 secondary and 116 ad_limit rows are reported after as_of. Ad limits also need effective_on ≤ as_of, because 68 rows are visible but only become effective after as_of.
2. **Revision choice:**
   - Outcomes: take the latest visible qualifying row. Final pilot and signed reviews revise counts down (102 groups). Exclude "Operational dashboard export", planning-deck and dashboard-placeholder rows, even when they are the newest.
   - Secondary: the latest visible row wins even if it turns a pass into a fail or a settled value into pending.
   - Ad limits: the latest reported among active rows wins. This is true in all 184 multi-row groups.
3. **Pending vs measured zero vs zero outcomes:**
   - Pending (NULL plus settles_on) means meets_limit = null. Compare settles_on with the decision deadline.
   - A measured 0 numerator is confirmed.
   - Zero outcomes make cost per outcome unavailable.
4. **Scope gating:** eligible=1 only, per scope_id, with no region-name aggregation.
   - 29 eligible scopes have a cap of 0.
   - 80 eligible scopes have a NULL cap, which never appears in the samples.
   - NULL-case scopes are peers and are only for ideas.
   - Language comes from the ad copy's script plus the audience language.
5. **Exact secondary metric name** (10 cases carry decoys). The operator is literal, and a value exactly at the limit passes (25 rows).
6. **Caps:** min(scope, ad limit, budget). Several ads share one scope cap. Question-level shared caps cover multiple ads. Indivisible blocks and contribution terms sit inside the reason text, and so do test-slot costs, capacities, per-day rates and review days, with day 0 as the start.
7. **A/B pooling:** pool only for roster-reconciled disjoint batches. Never pool a "refill" delivery from an ineligible open-prospecting scope; 4 comparisons have one, and pooling reverses the case_219 lift. Check for hidden CTA or played-window differences.
8. **Played window** = segment span on the original video. 24 deliveries play excerpts that start mid-video.

Media: 28 silent MP4s (about 575 s) and 60 JPEGs, including 2 carousels and duplicate bytes. Filenames are misleading, so judge by pixels. ffmpeg and Pillow are available; OCR and OpenCV are not, and pip works. About 60 to 110 requests need pixel evidence, about 60 of them hard-gated on it (trafficking handoffs, placement sign-offs, Amul crop, placement-review keep-visible, peer ideas). Recommended approach: one-time keyframes every 0.5 s plus segment boundaries, packed into timestamped strips, plus full-resolution or tiled images. Run vision-model JSON captions with verbatim on-screen text once (about 200 calls cached by md5). At plan time, retrieve only the frames inside the played window, check them with rubric or regex, and cite the timestamp with its segment_report_id.
