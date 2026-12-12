#!/usr/bin/env python3
"""Independent evaluator: re-derives facts from raw SQLite and checks every case in output.csv.
   python code/evaluation/main.py --requests dataset/marketing_requests.csv --output output.csv"""
import argparse, csv, json, os, sqlite3, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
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
             if k not in mm or mm[k]["secondary"]["meets_limit"] is not True]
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
    # --- format
    fmt = all(isinstance(json.loads(row[c]), list) for c in COLS if c.endswith("_json")) and row["rationale"].strip() != ""
    res.append(("format", fmt, "JSON cells are arrays; rationale present"))
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--requests", default=os.path.join(ROOT, "dataset", "marketing_requests.csv"))
    ap.add_argument("--output", default=os.path.join(ROOT, "output.csv"))
    ap.add_argument("--dataset", default=os.path.join(ROOT, "dataset"))
    ap.add_argument("--traces", default=os.path.join(HERE, "traces.jsonl"))
    ap.add_argument("--report", default=os.path.join(HERE, "evaluation.md"))
    a = ap.parse_args()
    reqs = list(csv.DictReader(open(a.requests, newline="", encoding="utf-8")))
    rows = {r["case_id"]: r for r in csv.DictReader(open(a.output, newline="", encoding="utf-8"))}
    traces = {}
    for l in open(a.traces):
        t = json.loads(l); traces[t["case_id"]] = t["tool_calls"]
    header = open(a.output, encoding="utf-8").readline().strip().split(",")
    lines = ["# Evaluation report", "", f"Cases: {len(reqs)}. Header matches contract: {header == COLS}. Rows present: {len(rows)}.", "",
             "Checks per case: evidence retrieval, cutoff, budget, eligibility, scope caps, secondary limit, metric re-derivation, comparison well-formedness, format.", "",
             "| case_id | verdict | failed checks / notes |", "|---|---|---|"]
    npass = 0
    for r in reqs:
        cid = r["case_id"]
        if cid not in rows:
            lines.append(f"| {cid} | FAIL | no output row |"); continue
        res = check_case(r, rows[cid], traces.get(cid, []), a.dataset)
        failed = [f"{s}: {n}" for s, ok, n in res if not ok]
        npass += not failed
        lines.append(f"| {cid} | {'PASS' if not failed else 'FAIL'} | {'; '.join(failed) if failed else 'all ' + str(len(res)) + ' checks passed (retrieval, cutoff, budget, eligibility, caps, limit, metrics, comparisons, format)'} |")
    lines.insert(2, f"**{npass}/{len(reqs)} cases pass all checks.**")
    open(a.report, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print(f"{npass}/{len(reqs)} pass; report -> {a.report}")
    return 0 if npass == len(reqs) else 1


if __name__ == "__main__":
    sys.exit(main())
