"""Deterministic evidence aggregation + budget allocation."""
import operator
from collections import defaultdict

OPS = {"<=": operator.le, ">=": operator.ge, "<": operator.lt, ">": operator.gt}


import math, re

RES_MODE = "full-budget alternatives"
BLOCK_MODE = "at most one complete block"
DISQUALIFIED_DEFS = ("Operational dashboard export", "Dashboard placeholder", "planning attribution")
MIN_OUTCOMES = re.compile(r"at least (\d+) confirmed outcomes")
SHARED_CAP_ADS = re.compile(r"shared cap covers (ad_\d+) and (ad_\d+)")
SHARED_CAP_VAL = re.compile(r"shared cap published and effective on (\d{4}-\d{2}-\d{2}) (?:was|is) \$(\d+(?:\.\d+)?)")


def shared_cap(req):
    """(set_of_ads, cap) from 'The shared cap covers ad_X and ad_Y together ...', latest effective <= as_of."""
    q = req["question"]
    m = SHARED_CAP_ADS.search(q)
    if not m:
        return None
    vals = [(d, float(v)) for d, v in SHARED_CAP_VAL.findall(q) if d <= req["as_of"]]
    if not vals:
        return None
    return {m.group(1), m.group(2)}, max(vals)[1]


def min_outcomes(req):
    m = MIN_OUTCOMES.search(req["question"])
    return int(m.group(1)) if m else 0


CONTRIB = re.compile(r"[Cc]ontribution (?:is )?\$(\d+(?:\.\d+)?)")


def question_values(q):
    """Per-ad contribution stated in the request text, e.g. '$22 ... for ad_09 and $25 for ad_11'."""
    out = {}
    for m in re.finditer(r"\$(\d+(?:\.\d+)?)\s*(?:per qualifying unit\s*)?for\s+(ad_\d+)", q):
        out[m.group(2)] = float(m.group(1))
    return out


def latest(rows, key, as_of):
    """Latest report per key visible at as_of (reported_on <= as_of)."""
    best = {}
    for r in rows:
        if r["reported_on"] > as_of:
            continue
        k = key(r)
        if k not in best or r["reported_on"] > best[k]["reported_on"]:
            best[k] = r
    return best


def build_candidates(req, store):
    as_of = req["as_of"]
    case_id = req["case_id"]
    scopes = {s["scope_id"]: s for s in store.get_scopes(case_id)}
    dels = [d for d in store.get_deliveries(list(scopes)) if d["delivery_date"] <= as_of]
    ids = [d["delivery_id"] for d in dels]
    ads = store.get_ads(sorted({d["ad_id"] for d in dels}))
    dels = [d for d in dels if ads.get(d["ad_id"], {}).get("campaign_id") == req["campaign_id"]
            and ads[d["ad_id"]]["ad_source"] == "campaign"]
    ids = [d["delivery_id"] for d in dels]
    outs = latest([o for o in store.get_outcomes(ids) if o["stage"] == "outcome"
                   and o["event"] == req.get("success_event", o["event"])
                   and not any(x in (o["measurement_definition"] or "") for x in DISQUALIFIED_DEFS)],
                  lambda r: (r["delivery_id"], r["event"]), as_of)
    secs = latest([s for s in store.get_secondary(ids) if s["metric"] == req["secondary_metric"]],
                  lambda r: (r["delivery_id"], r["metric"]), as_of)
    limits = {}
    for l in store.get_ad_limits(list(scopes)):
        if l["reported_on"] > as_of or l["effective_on"] > as_of or "Not approved" in l["reason"]:
            continue
        k = (l["scope_id"], l["ad_id"])
        if k not in limits or (l["effective_on"], l["reported_on"], l["limit_id"]) > (limits[k]["effective_on"], limits[k]["reported_on"], limits[k]["limit_id"]):
            limits[k] = l

    groups = defaultdict(list)
    for d in dels:
        groups[(d["ad_id"], d["scope_id"])].append(d)
    qvals = question_values(req["question"])
    base_val = float(req["outcome_value_usd"]) if req.get("outcome_value_usd") else None
    cands = []
    for (ad, sc), ds in groups.items():
        spend = sum(d["spend_usd"] for d in ds)
        oc_rows = [o for o in outs.values() if o["delivery_id"] in {d["delivery_id"] for d in ds}]
        sec_rows = [secs.get((d["delivery_id"], req["secondary_metric"])) for d in ds]
        o_pending = any(
            not any(o["delivery_id"] == d["delivery_id"] for o in oc_rows) or
            any(o["delivery_id"] == d["delivery_id"] and o["count"] is None for o in oc_rows)
            for d in ds)
        outcomes = sum(o["count"] or 0 for o in oc_rows)
        s_pending = any(s is None or s["numerator"] is None for s in sec_rows)
        num = sum(s["numerator"] or 0 for s in sec_rows if s)
        den = sum(s["denominator"] or 0 for s in sec_rows if s)
        rate = None if (s_pending or den == 0) else 100.0 * num / den
        meets = None
        if rate is not None:
            meets = bool(OPS[req["secondary_operator"]](rate, float(req["secondary_limit_pct"])))
        cpo = spend / outcomes if (outcomes and not o_pending) else None
        value = qvals.get(ad, base_val)
        lim = limits.get((sc, ad))
        price = None
        if BLOCK_MODE in req["question"].lower() and lim:
            price = lim["max_spend_usd"]
        if RES_MODE in req["question"]:
            signed = [l for l in store.get_ad_limits([sc]) if l["ad_id"] == ad and l["reported_on"] <= as_of
                      and l["effective_on"] <= as_of and CONTRIB.search(l["reason"]) and "Not approved" not in l["reason"]]
            if signed:
                l = max(signed, key=lambda l: l["reported_on"])
                value = float(CONTRIB.search(l["reason"]).group(1))
                price = l["max_spend_usd"]
        cands.append(dict(ad_id=ad, scope_id=sc, spend=spend, outcomes=outcomes, outcome_pending=o_pending,
                          sec_num=num, sec_den=den, sec_rate=rate, sec_pending=s_pending, meets=meets,
                          cpo=cpo, value=value, price=price, deliveries=[d["delivery_id"] for d in ds],
                          eligible=bool(scopes[sc]["eligible"]), scope_cap=scopes[sc]["max_spend_usd"],
                          limit=limits.get((sc, ad)),
                          sec_reports=[s["report_id"] for s in sec_rows if s],
                          sec_rows=[s for s in sec_rows if s],
                          out_reports=[o["report_id"] for o in oc_rows]))
    return scopes, cands


def score(req, c):
    """Higher is better. None => cannot rank."""
    if c["cpo"] is None:
        return None
    obj = req["objective"]
    if obj == "net_value":
        v = (c["value"] or 0) - float(req.get("incentive_cost_usd") or 0)
        return (c["outcomes"] * v - c["spend"]) / c["spend"] if c["spend"] else None
    if obj == "max_confirmed_outcomes":
        return c["outcomes"] / c["spend"] if c["spend"] else None
    return -c["cpo"]


def ad_cap(c):
    lim = c["limit"]
    if not lim:
        return None
    cap = lim["max_spend_usd"]
    if lim["remaining_capacity"] == 0:
        return 0.0
    if lim["remaining_capacity"] is not None and c["cpo"]:
        cap = min(cap if cap is not None else 1e18, lim["remaining_capacity"] * c["cpo"])
    return cap


def reservation_net(req, c):
    """Full-budget alternative: project outcomes at reservation price, net of incentive and price."""
    if c["price"] is None or not c["spend"] or c["outcome_pending"]:
        return None
    proj = math.floor(c["price"] * c["outcomes"] / c["spend"] + 1e-9)
    return proj, proj * ((c["value"] or 0) - float(req.get("incentive_cost_usd") or 0)) - c["price"]


def allocate(req, cands, scopes):
    if BLOCK_MODE in req["question"].lower():
        best = None
        budget = float(req["budget_usd"])
        for c in cands:
            c["proj"] = None
            if c["price"] and c["spend"] and not c["outcome_pending"]:
                c["proj"] = math.floor(c["price"] * c["outcomes"] / c["spend"] + 1e-9)
            if c["eligible"] and c["meets"] is True and c["proj"] is not None and c["price"] <= budget:
                if best is None or (c["proj"], -c["price"]) > (best["proj"], -best["price"]):
                    best = c
        if best:
            return [dict(c=best, amount=float(best["price"]))], round(budget - best["price"], 2)
        return [], budget
    if RES_MODE in req["question"]:
        best = None
        for c in cands:
            rn = reservation_net(req, c)
            c["proj"], c["net"] = (rn if rn else (None, None))
            if c["eligible"] and c["meets"] is True and rn and rn[1] > 0 and (best is None or rn[1] > best["net"]):
                best = c
        if best:
            amt = min(float(req["budget_usd"]), best["price"])
            return [dict(c=best, amount=float(amt))], round(float(req["budget_usd"]) - amt, 2)
        return [], float(req["budget_usd"])
    budget = float(req["budget_usd"])
    left = budget
    scope_left = {s: (v["max_spend_usd"] if v["max_spend_usd"] is not None else 1e18) for s, v in scopes.items()}
    need = min_outcomes(req)
    ok = [c for c in cands if c["eligible"] and c["meets"] is True and score(req, c) is not None
          and c["outcomes"] >= need and c.get("fund_ok", True)]
    sc_cap = shared_cap(req)
    shared_left = sc_cap[1] if sc_cap else None
    ok.sort(key=lambda c: -score(req, c))
    allocs = []
    for c in ok:
        cap = ad_cap(c)
        amt = min(left, scope_left[c["scope_id"]], cap if cap is not None else 1e18)
        if sc_cap and c["ad_id"] in sc_cap[0]:
            amt = min(amt, shared_left)
        amt = float(int(amt + 1e-9))  # whole dollars
        lim = c["limit"]
        if lim and re.search(r"indivisible|No partial", lim["reason"]) and amt < lim["max_spend_usd"]:
            continue  # all-or-nothing block that does not fit
        if amt <= 0:
            continue
        allocs.append(dict(c=c, amount=amt))
        left -= amt
        scope_left[c["scope_id"]] -= amt
        if sc_cap and c["ad_id"] in sc_cap[0]:
            shared_left -= amt
    return allocs, round(left, 2)
