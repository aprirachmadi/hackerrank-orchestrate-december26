#!/usr/bin/env python3
"""Independent evaluator: re-derives facts from raw SQLite and checks every case in output.csv.
   python code/evaluation/main.py --requests dataset/marketing_requests.csv --output output.csv"""
import argparse, csv, json, math, os, re, sqlite3, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(HERE, ".."))
from campaign_agent.router import family  # question-type regexes only; no planner code is used
OPS = {"<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, ">": lambda a, b: a > b}
COLS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
        "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def q(ds, db, sql, *a):
    c = sqlite3.connect(os.path.join(ds, db + ".sqlite"))
    try:
        return c.execute(sql, a).fetchall()
    finally:
        c.close()


def check_case(req, row, trace, ds):
    """Returns list of (stage, ok, note)."""
    res = []
    as_of, case = req["as_of"], req["case_id"]
    calls = {c["tool"] for c in trace}
    need = {"get_brief", "get_scopes", "get_deliveries", "get_outcomes", "get_secondary", "get_ad_limits"}
    res.append(("evidence/retrieval", need <= calls, f"missing tools: {sorted(need - calls)}" if need - calls else "brief, scopes, deliveries, outcomes, secondary and limits retrieved"))
    scopes = {r[0]: r for r in q(ds, "case_scopes", "select scope_id,eligible,max_spend_usd from case_scopes where case_id=?", case)}
    allocs = json.loads(row["allocations_json"])
    metrics = json.loads(row["decision_metrics_json"])
    # --- decision checks
    tot = sum(a["allocation_usd"] for a in allocs)
    budget = float(req["budget_usd"])
    ok_sum = tot <= budget + 1e-6 and abs(budget - tot - float(row["unallocated_budget_usd"])) < 0.01
    res.append(("decision/budget", ok_sum, f"allocated {tot:g} of {budget:g}, unallocated {row['unallocated_budget_usd']}"))
    bad_scope = [a for a in allocs if a["scope"]["scope_id"] not in scopes or not scopes[a["scope"]["scope_id"]][1]]
    res.append(("decision/eligibility", not bad_scope, "all funded scopes belong to the case and are eligible" if not bad_scope else f"ineligible: {bad_scope}"))
    per = {}
    for a in allocs:
        per[a["scope"]["scope_id"]] = per.get(a["scope"]["scope_id"], 0) + a["allocation_usd"]
    over = [s for s, v in per.items() if scopes[s][2] is not None and v > scopes[s][2] + 1e-6]
    res.append(("decision/scope_caps", not over, "scope spend caps respected" if not over else f"over cap: {over}"))
    mm = {(m["ad_variant_id"], m["scope"]["scope_id"]): m for m in metrics}
    fails = [k for k in ((a["ad_variant_id"], a["scope"]["scope_id"]) for a in allocs)
             if k not in mm or mm[k]["secondary"]["meets_limit"] is not True
             or mm[k]["secondary"]["status"] not in ("confirmed", "projected")]
    res.append(("decision/secondary_limit", not fails, "every funded placement meets the secondary limit on settled data" if not fails else f"funded without passing limit: {fails}"))
    # --- reasoning: recompute metrics from raw tables independently
    wrong = []
    for (ad, sc), m in mm.items():
        dl = [r[0] for r in q(ds, "delivery_report", "select delivery_id from delivery_report where ad_id=? and scope_id=? and delivery_date<=?", ad, sc, as_of)]
        spend = sum(r[0] for r in q(ds, "delivery_report", "select spend_usd from delivery_report where ad_id=? and scope_id=? and delivery_date<=?", ad, sc, as_of))
        if abs(spend - (m["spend_usd"] or 0)) > 0.011:
            wrong.append((ad, sc, "spend"))
        num = den = 0
        for d in dl:
            rows = q(ds, "secondary_reports", "select numerator,denominator,reported_on from secondary_reports where delivery_id=? and metric=? and reported_on<=? order by reported_on desc limit 1", d, req["secondary_metric"], as_of)
            if rows and rows[0][0] is not None:
                num += rows[0][0]; den += rows[0][1]
        if m["secondary"]["status"] == "confirmed":
            rate = 100 * num / den if den else None
            if rate is None or abs(rate - m["secondary"]["value"]) > 0.011:
                wrong.append((ad, sc, "secondary rate"))
            if rate is not None and OPS[req["secondary_operator"]](rate, float(req["secondary_limit_pct"])) != m["secondary"]["meets_limit"]:
                wrong.append((ad, sc, "limit verdict"))
    res.append(("reasoning/metrics", not wrong, "spend, secondary rate and limit verdict re-derived from raw tables match" if not wrong else f"mismatch: {wrong[:3]}"))
    # --- evidence cutoff
    late = []
    for r in json.loads(row["evidence_refs_json"]):
        sid = r["source_id"]
        if sid.startswith("outcome-report"):
            rr = q(ds, "outcome_reports", "select reported_on from outcome_reports where report_id=?", sid)
        elif sid.startswith("secondary-report"):
            rr = q(ds, "secondary_reports", "select reported_on from secondary_reports where report_id=?", sid)
        else:
            rr = []
        if rr and rr[0][0] > as_of:
            late.append(sid)
        if sid.startswith(("outcome-report", "secondary-report")) and not rr:
            late.append(sid + "(unknown)")
    res.append(("evidence/cutoff", not late, "all cited reports exist and were published by as_of" if not late else f"cited after cutoff/unknown: {late[:3]}"))
    # --- comparisons
    comps = json.loads(row["comparisons_json"])
    cerr = []
    for c in comps:
        if c["status"] == "analyzed":
            if not q(ds, "ab_tests", "select 1 from ab_tests where comparison_id=? limit 1", c["comparison_id"]):
                cerr.append("unknown comparison " + str(c["comparison_id"]))
        elif c["status"] == "proposed":
            for k in ("arms", "varied", "held_fixed", "decision_rule"):
                if not c.get(k):
                    cerr.append("proposed test missing " + k)
            if "fits_budget" in c and c["fits_budget"] != (c["estimated_cost_usd"] <= c["available_for_test_usd"]):
                cerr.append("fits_budget inconsistent")
    res.append(("reasoning/comparisons", not cerr, f"{len(comps)} comparison(s) well-formed" if not cerr else "; ".join(cerr)))
    # --- ad caps: the latest effective, approved ad limit at as_of
    over_ad = []
    for a in allocs:
        rows = q(ds, "ad_limits", "select max_spend_usd,remaining_capacity,reason,effective_on,reported_on,limit_id from ad_limits "
                 "where scope_id=? and ad_id=? and reported_on<=? and effective_on<=?", a["scope"]["scope_id"], a["ad_variant_id"], as_of, as_of)
        rows = [r for r in rows if "Not approved" not in r[2]]
        if rows:
            r = max(rows, key=lambda r: (r[3], r[4], r[5]))
            if r[0] is not None and a["allocation_usd"] > r[0] + 1e-6:
                over_ad.append(a["ad_variant_id"])
    res.append(("decision/ad_caps", not over_ad, "funded amounts respect the latest effective ad limits" if not over_ad else f"over ad cap: {over_ad}"))
    # --- named deliveries are cited
    cited = {r["source_id"] for r in json.loads(row["evidence_refs_json"])}
    miss = sorted(set(re.findall(r"delivery_\d+", req["question"])) - cited)
    res.append(("evidence/named", not miss, "every delivery named in the question is cited" if not miss else f"not cited: {miss}"))
    # --- question-family checks, derived from the request text and raw tables
    res += family_checks(req, row, allocs, metrics, comps, ds)
    # --- rationale is readable
    rat = row["rationale"]
    raw = re.search(r"\b[a-z]+_[a-z_]+\b", re.sub(r"\b(?:ad|scope|delivery|ab-test|arm)_\d+\b", "", rat))
    named = all(a["ad_variant_id"] in rat for a in allocs)
    ok_rat = 40 <= len(rat) <= 800 and not raw and named
    res.append(("output/rationale", ok_rat, f"{len(rat)} chars, names every funded ad, no raw field names" if ok_rat else
                f"len {len(rat)}, raw name {raw.group(0) if raw else None}, names funded ads {named}"))
    # --- format
    fmt = all(isinstance(json.loads(row[c]), list) for c in COLS if c.endswith("_json")) and row["rationale"].strip() != ""
    res.append(("format", fmt, "JSON cells are arrays; rationale present"))
    return res


def family_checks(req, row, allocs, metrics, comps, ds):
    fam, qtext, out = family(req["question"]), req["question"], []
    props = [c for c in comps if c["status"] == "proposed"]
    lim = float(req["secondary_limit_pct"])
    if fam == "F_disappointing_launch":
        m = re.search(r"for (ad_\d+) only if the current cohort has a settled count of zero", qtext)
        if m:
            ad = m.group(1)
            scs = [r[0] for r in q(ds, "case_scopes", "select scope_id from case_scopes where case_id=? and eligible=1", req["case_id"])]
            dl = [r[0] for sc in scs for r in q(ds, "delivery_report", "select delivery_id from delivery_report where ad_id=? and scope_id=? and delivery_date<=?", ad, sc, req["as_of"])]
            settled, total = True, 0
            for d in dl:
                rr = q(ds, "outcome_reports", "select count,reported_on from outcome_reports where delivery_id=? and stage='outcome' and event=? and reported_on<=? order by reported_on desc limit 1", d, req["success_event"], req["as_of"])
                if not rr or rr[0][0] is None:
                    settled = False
                else:
                    total += rr[0][0]
            want = bool(dl) and settled and total == 0
            ok = want == bool(props) and (not props or any(ad in " ".join(p["arms"]) for p in props))
            out.append(("family/zero_rule", ok, f"{ad} settled zero = {want}; proposed test present = {bool(props)}"))
    if fam == "F_test_quote_deadline":
        p = props[0] if props else {}
        ok = bool(p) and all(k in p for k in ("estimated_cost_usd", "available_for_test_usd", "fits_budget", "fits_deadline", "result_date"))
        out.append(("family/test_quote", ok, f"test priced at {p.get('estimated_cost_usd')}, result {p.get('result_date')}, fits_deadline {p.get('fits_deadline')}" if ok else "test not priced or no deadline verdict"))
    if fam == "F_worst_case_audit":
        m = re.search(r"fixed (\d+)-checkout cohort: (\d+) have been adjudicated and (\w+) .*?records (\d+) misroutes", qtext, re.S)
        if m:
            n, adj, k = int(m.group(1)), int(m.group(2)), int(m.group(4))
            worst = 100 * (k + n - adj) / n
            rows = [x for x in metrics if x["secondary"].get("worst_case_value") is not None]
            ok = bool(rows) and abs(rows[0]["secondary"]["worst_case_value"] - worst) < 0.011
            funded = {a["ad_variant_id"] for a in allocs}
            if rows and worst > lim:
                ok = ok and rows[0]["ad_variant_id"] not in funded
            out.append(("family/worst_case", ok, f"worst case {worst:g}% vs {lim:g}% limit; audited ad funded = {bool(rows) and rows[0]['ad_variant_id'] in funded}"))
    if fam == "F_fixed_booking_options":
        amts = sorted(a["allocation_usd"] for a in allocs)
        singles = re.findall(r"spend \$(\d+) on (ad_\d+) in [A-Z]\w+ for (\d+) qualifying \w+ from (\d+) installs with (\d+)", qtext)
        bundle = re.search(r"spend \$(\d+) on \w+ (ad_\d+) for (\d+) qualifying \w+ and \$(\d+) on \w+ (ad_\d+) for (\d+)", qtext)
        combos = [sorted([float(singles[0][0]), float(singles[1][0])]), [float(singles[0][0])], [float(singles[1][0])]] if len(singles) == 2 else []
        if bundle:
            combos.append(sorted([float(bundle.group(1)), float(bundle.group(4))]))
        ok = amts in combos or not amts
        out.append(("family/fixed_options", ok, f"booked amounts {amts} match one whole option set" if ok else f"booked {amts} is not an offered option"))
    if fam in ("F_single_edit_claim", "F_ab_apply_edit", "F_ab_reconstruct", "F_language_credit"):
        multi = [c for c in comps if c["status"] == "analyzed" and len(c["varied"]) > 1]
        ok = not multi or any(len(p["varied"]) == 1 for p in props)
        out.append(("family/single_edit", ok, "multi-change tests come with a one-change follow-up" if ok else "a multi-change test was credited without an isolating follow-up"))
    if fam in ("F_block_maxout", "F_reservation_netvalue"):
        ok = len(allocs) <= 1
        out.append(("family/one_booking", ok, f"{len(allocs)} booking(s)"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--requests", default=os.path.join(ROOT, "dataset", "marketing_requests.csv"))
    ap.add_argument("--output", default=os.path.join(ROOT, "output.csv"))
    ap.add_argument("--dataset", default=os.path.join(ROOT, "dataset"))
    ap.add_argument("--traces", default=os.path.join(HERE, "traces.jsonl"))
    ap.add_argument("--report", default=os.path.join(HERE, "evaluation.md"))
    ap.add_argument("--test", action="store_true",
                    help="check output_test.csv from a test run (code/main.py --cases/--limit) and only its cases")
    a = ap.parse_args()
    if a.test:
        a.output = os.path.join(ROOT, "output_test.csv")
        a.traces = os.path.join(HERE, "traces_test.jsonl")
        a.report = os.path.join(ROOT, "evaluation_test.md")
    reqs = list(csv.DictReader(open(a.requests, newline="", encoding="utf-8")))
    rows = {r["case_id"]: r for r in csv.DictReader(open(a.output, newline="", encoding="utf-8"))}
    if a.test:
        reqs = [r for r in reqs if r["case_id"] in rows]
    traces = {}
    for l in open(a.traces):
        t = json.loads(l); traces[t["case_id"]] = t["tool_calls"]
    header = open(a.output, encoding="utf-8").readline().strip().split(",")
    lines = ["# Evaluation report", "", f"Cases: {len(reqs)}. Header matches contract: {header == COLS}. Rows present: {len(rows)}.", "",
             "Checks per case: evidence retrieval, cutoff, named deliveries cited, budget, eligibility, scope caps, ad caps, secondary limit, metric re-derivation, comparison well-formedness, question-family rules, readable rationale, format.", "",
             "| case_id | verdict | reason (failed checks or key facts checked) and steps |", "|---|---|---|"]
    npass = 0
    for r in reqs:
        cid = r["case_id"]
        if cid not in rows:
            lines.append(f"| {cid} | FAIL | no output row |"); continue
        res = check_case(r, rows[cid], traces.get(cid, []), a.dataset)
        failed = [f"{s}: {n}" for s, ok, n in res if not ok]
        npass += not failed
        tr = traces.get(cid, [])
        steps = f"family {family(r['question'])}; {len(tr)} traced tool calls"
        note = '; '.join(failed) if failed else 'all ' + str(len(res)) + ' checks passed: ' + '; '.join(n for s, ok, n in res if s.startswith(('family', 'decision/budget')))
        lines.append(f"| {cid} | {'PASS' if not failed else 'FAIL'} | {note} ({steps}) |")
    lines.insert(2, f"**{npass}/{len(reqs)} cases pass all checks.**")
    open(a.report, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print(f"{npass}/{len(reqs)} pass; report -> {a.report}")
    return 0 if npass == len(reqs) else 1


if __name__ == "__main__":
    sys.exit(main())
