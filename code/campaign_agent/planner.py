"""Turns engine output into the output.csv row (deterministic, no LLM calls)."""
import json, re
from .engine import build_candidates, allocate, score


def r2(x):
    return None if x is None else round(x + 1e-12, 2)


def metrics_row(req, c):
    unit_pri = "USD"
    if req["objective"] == "net_value":
        v = (c["value"] or 0) - float(req.get("incentive_cost_usd") or 0)
        pname = "net_value"
        if c.get("net") is not None:
            pval = r2(c["net"])
        else:
            pval = r2(c["outcomes"] * v - c["spend"]) if not c["outcome_pending"] else None
    else:
        pname, pval = "cost_per_outcome", r2(c["cpo"])
    pstat = "pending" if c["outcome_pending"] else "confirmed"
    sstat = "pending" if c["sec_pending"] else ("unavailable" if c["sec_den"] == 0 else "confirmed")
    return {
        "ad_variant_id": c["ad_id"], "scope": {"scope_id": c["scope_id"]},
        "spend_usd": r2(c["spend"]), "qualifying_outcomes": None if c["outcome_pending"] else c["outcomes"],
        "primary": {"name": pname, "unit": unit_pri, "value": pval, "status": pstat},
        "secondary": {"name": req["secondary_metric"], "unit": "percent", "value": r2(c["sec_rate"]),
                      "numerator": None if c["sec_pending"] else c["sec_num"],
                      "denominator": c["sec_den"] or None, "status": sstat,
                      "limit": float(req["secondary_limit_pct"]), "operator": req["secondary_operator"],
                      "meets_limit": c["meets"]},
    }


def analyzed_comparisons(req, store, cands):
    dids = [d for c in cands for d in c["deliveries"]]
    rows = store.get_ab_tests(dids)
    rows = [r for r in rows if r["reported_on"] <= req["as_of"]]
    out, refs = [], []
    by = {}
    for r in rows:
        by.setdefault(r["comparison_id"], []).append(r)
    for cid, rs in by.items():
        arms = {}
        for r in rs:
            arms.setdefault(r["arm_id"], []).append(r["delivery_id"])
        parts = []
        for arm, ds in sorted(arms.items()):
            cs = [c for c in cands if set(c["deliveries"]) & set(ds)]
            sp = sum(c["spend"] for c in cs); oc = sum(c["outcomes"] for c in cs)
            num = sum(c["sec_num"] for c in cs); den = sum(c["sec_den"] for c in cs)
            pend = any(c["outcome_pending"] or c["sec_pending"] for c in cs)
            txt = f"{arm}: spend ${sp:g}, {oc} outcomes"
            txt += f", ${sp/oc:.2f} per outcome" if oc else ""
            if pend:
                txt += f", {req['secondary_metric']} pending"
            elif den:
                rt = 100 * num / den
                ok = {"<=": rt <= float(req['secondary_limit_pct']), ">=": rt >= float(req['secondary_limit_pct'])}.get(req["secondary_operator"])
                txt += f", {req['secondary_metric']} {rt:.2f}% ({num}/{den}) " + ("meets" if ok else "misses") + f" the {req['secondary_operator']}{req['secondary_limit_pct']}% limit"
            parts.append(txt)
        r0 = rs[0]
        out.append({"status": "analyzed", "comparison_id": cid, "arms": sorted(arms),
                    "varied": [r0["changed_element"].split(". ")[-1][:200]], "held_fixed": [r0["held_fixed"][:200]],
                    "finding": "; ".join(parts) + "."})
        refs.append({"source_id": cid, "detail": "Completed comparison used for the arm results"})
    return out, refs


PRICE = re.compile(r"\$(\d+(?:\.\d+)?)\s*(?:of media\s*)?(?:per|for each|each|a)\s*arm|\$(\d+(?:\.\d+)?)\s*(?:per|for each|each)\s*(?:test\s*)?arm", re.I)
FEE = re.compile(r"\$(\d+(?:\.\d+)?)\s*(?:one-time|setup|set-up|fee)", re.I)


def proposed_test(req, store, funded, left):
    q = req["question"]
    if not re.search(r"\b(test|A/B|experiment|follow-up|trial)\b", q, re.I):
        return None, None
    base = funded[0]["c"] if funded else None
    changed = "opening scene"
    held = ["audience", "placement", "offer", "CTA", "copy", "dates", "spend per arm"]
    arms = ["current version", "edited version"]
    creative = None
    if base:
        ad = store.get_ads([base["ad_id"]]).get(base["ad_id"], {})
        segs = store.get_video_segments(base["deliveries"])
        best = None
        for s in segs:
            if s["playbacks_at_start"]:
                rate = 100 * (s["cta_clicks"] or 0) / s["playbacks_at_start"]
                if best is None or rate > best[0]:
                    best = (rate, s)
        if best:
            s = best[1]
            ts = f"{s['segment_start_ms']/1000:.0f}s–{s['segment_end_ms']/1000:.0f}s"
            creative = {"ad_variant_id": base["ad_id"], "element": "video opening", "reference": ts,
                        "proposed_change": f"Move the {ts} segment to the opening of the video.",
                        "reason": f"That segment drew {best[0]:.1f} CTA clicks per 100 playbacks at its start; test it up front and judge on qualifying outcomes.",
                        "source_id": s["segment_report_id"]}
            arms = ["current opening", f"opening with the {ts} segment first"]
            changed = "video opening"
        else:
            changed = "copy wording"
            arms = ["current copy", "copy with the edited line"]
            held = ["audience", "placement", "offer", "CTA", "creative media", "dates", "spend per arm"]
            if ad.get("ad_copy"):
                creative = {"ad_variant_id": base["ad_id"], "element": "ad copy", "reference": ad["ad_copy"],
                            "proposed_change": "Test a rewrite of the line that states the next step.",
                            "reason": "Isolates the copy as the only change.", "source_id": base["ad_id"]}
    t = {"status": "proposed", "comparison_id": None, "arms": arms, "varied": [changed], "held_fixed": held,
         "decision_rule": f"Switch only if the edit lowers cost per outcome and {req['secondary_metric']} stays "
                          f"{req['secondary_operator']} {req['secondary_limit_pct']}% once both arms settle; otherwise keep the current version."}
    m = PRICE.search(q)
    if m:
        per = float(m.group(1) or m.group(2))
        fee = sum(float(x) for x in FEE.findall(q))
        cost = 2 * per + fee
        t.update(estimated_cost_usd=r2(cost), available_for_test_usd=left, fits_budget=cost <= left)
    return t, creative


def build_row(req, store):
    store.get_brief(req["campaign_id"])
    scopes, cands = build_candidates(req, store)
    funded, left = allocate(req, cands, scopes)
    elig = [c for c in cands if c["eligible"]]
    elig.sort(key=lambda c: (-(score(req, c) if score(req, c) is not None else -1e18), c["scope_id"]))
    comp, comp_refs = analyzed_comparisons(req, store, cands)
    prop, creative = proposed_test(req, store, funded, left)
    if prop:
        comp.append(prop)
    refs = [{"source_id": req["case_id"], "detail": f"${req['budget_usd']} budget, evidence cutoff {req['as_of']}, secondary limit {req['secondary_operator']}{req['secondary_limit_pct']}% on {req['secondary_metric']}"}]
    seen = set()
    for c in elig:
        if c["scope_id"] not in seen:
            seen.add(c["scope_id"])
            refs.append({"source_id": c["scope_id"], "detail": f"Scope {'eligible' if c['eligible'] else 'ineligible'}; spend cap {c['scope_cap']}"})
        for rid in c["out_reports"]:
            refs.append({"source_id": rid, "detail": f"Qualifying outcome report for {c['ad_id']} in {c['scope_id']}"})
        for rid in c["sec_reports"]:
            refs.append({"source_id": rid, "detail": f"{req['secondary_metric']} report for {c['ad_id']} in {c['scope_id']}"})
        if c["limit"]:
            refs.append({"source_id": c["limit"]["limit_id"], "detail": c["limit"]["reason"]})
    refs += comp_refs
    if creative:
        refs.append({"source_id": creative["source_id"], "detail": "Creative evidence behind the proposed edit"})
    # rationale
    if funded:
        bits = [f"{x['c']['ad_id']} in {x['c']['scope_id']} (${x['amount']:g}, ${x['c']['cpo']:.2f} per outcome, {req['secondary_metric']} {x['c']['sec_rate']:.2f}%)" for x in funded]
        rat = (f"Fund {'; '.join(bits)}. Each passes the {req['secondary_operator']}{req['secondary_limit_pct']}% limit on settled data, "
               f"and amounts are capped by the scope and ad limits. ${left:g} stays unallocated because no other eligible placement clears the limit with room to spend.")
        if left == 0:
            rat = rat.replace(" ${:g} stays unallocated because no other eligible placement clears the limit with room to spend.".format(left), " The full budget is placed.")
    else:
        pend = [c for c in elig if c["meets"] is None]
        rat = (f"Hold the full ${left:g}. No eligible placement meets the {req['secondary_operator']}{req['secondary_limit_pct']}% limit on data settled by {req['as_of']}"
               + (f"; {len(pend)} candidate(s) are still pending." if pend else "."))
    return {
        "case_id": req["case_id"],
        "allocations_json": [{"ad_variant_id": x["c"]["ad_id"], "scope": {"scope_id": x["c"]["scope_id"]}, "allocation_usd": int(x["amount"]) if x["amount"] == int(x["amount"]) else x["amount"]} for x in funded],
        "unallocated_budget_usd": int(left) if left == int(left) else left,
        "decision_metrics_json": [metrics_row(req, c) for c in elig],
        "creative_recommendations_json": [creative] if creative else [],
        "comparisons_json": comp,
        "evidence_refs_json": refs,
        "rationale": rat,
    }
