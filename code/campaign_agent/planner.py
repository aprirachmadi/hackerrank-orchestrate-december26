"""Turns engine facts into one output.csv row.

All numbers come from engine.py. Text fields follow the templates reverse-engineered from
dataset/sample_output.csv (see docs/research/sample_rules.md). An optional LLM writer may later
replace the prose fields, never the numbers.
"""
import datetime as dt
import math
import re

from .engine import build_candidates, allocate, score, min_outcomes
from .families import (apply_worst_case, plan_fixed_booking, zero_rule, contamination, placement_match, signed_note)
from .router import family
from .prose import rationale
from . import llm, media, writer

MEDIA_FAMS = ("F_live_today_ab", "F_signoff_creative_fit", "F_placement_review_visible")
DESCRIBE_FAMS = MEDIA_FAMS + ("F_peer_engagement_target", "F_new_creative_brief")

THE_REGIONS = {"Northeast", "West Coast", "Midwest", "United States"}
EVENT_FIX = {"in store": "in-store", "test mode": "test-mode", "two channel": "two-channel",
             "fold8": "Fold8", "ai factory": "AI factory", "creme bar": "Creme Bar"}
METRIC_FIX = {"Seven day": "Seven-day", "no show": "no-show", "Two channel": "Two-channel",
              "First order": "First-order", "test mode": "test-mode", "in store": "in-store"}
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
FULL_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
               "september", "october", "november", "december"]
WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}


# ---------------------------------------------------------------- formatting helpers
def r2(x):
    return None if x is None else round(x, 2)


def num(x):
    """int when whole, else float (matches sample JSON)."""
    if x is None:
        return None
    return int(x) if float(x) == int(x) else round(x, 2)


def mon_d(d):
    y, m, dd = d.split("-")
    return f"{MONTHS[int(m) - 1]} {int(dd)}"


def place(region):
    return f"the {region}" if region in THE_REGIONS else region


def event_phrase(e):
    s = e.replace("_", " ")
    for a, b in EVENT_FIX.items():
        s = s.replace(a, b)
    return s


def metric_phrase(m):
    s = m.replace("_", " ").capitalize()
    for a, b in METRIC_FIX.items():
        s = s.replace(a, b)
    return s


def ts(ms):
    s = ms / 1000
    whole = int(s)
    frac = "" if ms % 1000 == 0 else ("%.1f" % (s - whole))[1:]
    return f"{whole // 60:02d}:{whole % 60:02d}{frac}"


def money(x):
    """$67, $292.90, $1,387.82 (whole dollars drop the cents)."""
    return f"${x:,.0f}" if float(x) == int(x) else f"${x:,.2f}"


# ---------------------------------------------------------------- decision metrics
def metrics_row(req, c):
    obj = req["objective"]
    if c["outcome_pending"]:
        pval, pstat = None, "pending"
    elif c["outcomes"] == 0 and obj != "max_confirmed_outcomes":
        pval, pstat = None, "unavailable"
    elif obj == "net_value":
        pstat = "projected" if c.get("net") is not None else "confirmed"
        if c.get("net") is not None:
            pval = r2(c["net"])
        else:
            v = (c["value"] or 0) - float(req.get("incentive_cost_usd") or 0)
            pval = r2(c["outcomes"] * v - c["spend"])
    elif obj == "max_confirmed_outcomes":
        pval, pstat = c["outcomes"], "confirmed"
    else:
        pval, pstat = r2(c["spend"] / c["outcomes"]), "confirmed"
    unit = "count" if obj == "max_confirmed_outcomes" else "USD"
    pname = {"net_value": "net_value", "max_confirmed_outcomes": "max_confirmed_outcomes"}.get(obj, "cost_per_outcome")
    if c["sec_pending"]:
        sval, sstat = None, "pending"
    elif not c["sec_den"]:
        sval, sstat = None, "unavailable"
    elif c.get("sec_projected"):
        sval, sstat = r2(c["sec_rate"]), "projected"
    else:
        sval, sstat = r2(c["sec_rate"]), "confirmed"
    row = {
        "ad_variant_id": c["ad_id"], "scope": {"scope_id": c["scope_id"]},
        "spend_usd": float(c["spend"]),
        "qualifying_outcomes": None if c["outcome_pending"] else c["outcomes"],
        "primary": {"name": pname, "unit": unit, "value": pval, "status": pstat},
        "secondary": {"name": req["secondary_metric"], "unit": "percent", "value": sval, "status": sstat,
                      "limit": float(req["secondary_limit_pct"]), "operator": req["secondary_operator"],
                      "meets_limit": c["meets"]},
    }
    if c.get("proj") is not None:
        row["projected_outcomes"] = c["proj"]
    if c.get("bounds"):
        b = c["bounds"]
        row["secondary"]["best_case_value"] = r2(b["best"])
        row["secondary"]["worst_case_value"] = r2(b["worst"])
        row["secondary"]["additional_events_tolerated"] = b["tolerable"]
        row["secondary"]["basis"] = (f"{b['misroutes']} of {b['adjudicated']} adjudicated, {b['unresolved']} unresolved, "
                                     f"fixed cohort of {b['cohort']}")
    return row


# ---------------------------------------------------------------- comparisons
HELD_MAP = {"CTA label": "CTA", "total arm spend": "spend", "arm spend": "spend"}


def held_tokens(text):
    pats = [r"Both arms shared (.+?)\.", r"Design controls and observed settings: (.+?)\.$",
            r"matched conditions were (.+?)\.", r"the test kept (.+?) fixed",
            r"^(Same .+?)\.(?:\s|$)"]
    m = next((re.search(p, text) for p in pats if re.search(p, text)), None)
    if not m:
        return [text.split(".")[0][:120]]
    body = m.group(1)
    if "Offer and destination held fixed" in text:
        body += ", offer, destination"
    parts = re.split(r",\s*(?:and\s+)?|\s+and\s+", body)
    out = []
    for p in parts:
        p = re.sub(r"^(?:same|Same)\s+", "", p.strip())
        p = HELD_MAP.get(p, p)
        if p and p != "delivery dates" and p not in out:
            out.append(p)
    return out


def varied_tokens(text):
    """Every change an A/B record admits to, in plain words. Quoted copy is masked so a full stop
    inside a caption does not split sentences."""
    quotes = re.findall(r"“[^”]*”", text)
    masked = re.sub(r"“[^”]*”", "\x00", text)
    unq = iter(quotes)
    sents = [x.strip() for x in re.split(r"(?<=\.)\s+|(?<=\x00)\s+(?=[A-Z])", masked) if x.strip()]
    out = []
    for sn in sents:
        q = [next(unq) for _ in range(sn.count("\x00"))]
        sn = sn.rstrip(".")
        if re.match(r"(This is the|The caption opens|The button reads|The ad has no CTA|Use the|Arm B contains)", sn):
            continue
        m = re.search(r"(?:The )?(CTA|attachment|button)\s+changed from (.+?) to (.+)$", sn)
        if m:
            qi = iter(q)
            a, b = [re.sub("\x00", lambda _: next(qi, ""), g) for g in (m.group(2), m.group(3))]
            out.append(f"{a} attached versus {b}" if m.group(1) == "attachment" else f"{m.group(1)} {a} versus {b}")
            continue
        m = re.search(r"language from (\w+) to (\w+)", sn)
        if m:
            out.append(f"copy language {m.group(1)} versus {m.group(2)}")
            continue
        if re.search(r"Added an opening line|caption adds", sn):
            out.append("opening line of copy")
            continue
        m = re.search(r"changed in both (.+?) and (.+)$", sn)
        if m:
            out += [m.group(1), m.group(2)]
            continue
        m = re.search(r"changed from (.+?) to (.+)$", sn)
        if m:
            out.append(f"{m.group(1)} versus {m.group(2)}")
            continue
        if re.search(r"changed the presentation", sn):
            out.append("presentation (check the ad catalog)")
        elif re.search(r"CTA difference", sn):
            out.append("CTA")
        elif re.search(r"different advertised PDF edition", sn):
            out.append("advertised edition and destination")
        elif re.search(r"different languages", sn):
            out.append("caption language")
    seen = []
    for o in out:
        if o not in seen:
            seen.append(o)
    return seen or [sents[-1].rstrip(".") if sents else text]


def played_window(store, dids, as_of):
    segs = [x for x in store.get_video_segments(dids) if x["reported_on"] <= as_of]
    if not segs:
        return None
    return (min(x["segment_start_ms"] for x in segs), max(x["segment_end_ms"] for x in segs))


def catalog_diffs(store, arm_ads, arm_dels, as_of):
    """What actually differs between two arms, read from the ad catalog and the played video window."""
    arms = sorted(arm_ads)
    if len(arms) != 2:
        return []
    a_ids = [sorted(arm_ads[a])[0] for a in arms]
    ads = store.get_ads(a_ids)
    if len(ads) < 2:
        return []
    x, y = ads[a_ids[0]], ads[a_ids[1]]
    out = []
    if (x["ad_copy"] or "").strip() != (y["ad_copy"] or "").strip():
        out.append("ad copy")
    if (x["cta"] or "") != (y["cta"] or ""):
        out.append(f"CTA “{x['cta'] or 'no label'}” versus “{y['cta'] or 'no label'}”")
    if x["media_path"] != y["media_path"]:
        out.append("media asset")
    else:
        w = [played_window(store, arm_dels[a], as_of) for a in arms]
        if all(w) and w[0] != w[1]:
            out.append(f"played video window {ts(w[0][0])}–{ts(w[0][1])} versus {ts(w[1][0])}–{ts(w[1][1])}")
    return out


def analyzed_comparisons(req, store, cands, all_cands):
    dids = [d for c in all_cands for d in c["deliveries"]]
    rows = [r for r in store.get_ab_tests(dids) if r["reported_on"] <= req["as_of"]]
    by = {}
    for r in rows:
        by.setdefault(r["comparison_id"], []).append(r)
    comps, refs = [], []
    limit = float(req["secondary_limit_pct"])
    for cid, rs in sorted(by.items()):
        arms = {}
        for r in rs:
            arms.setdefault(r["arm_id"], []).append(r["delivery_id"])
        parts = []
        for arm, ds in sorted(arms.items()):
            cs = [c for c in all_cands if set(c["deliveries"]) & set(ds) and c["eligible"]]
            kept = {d for c in cs for d in c["deliveries"]}
            dropped = sorted(set(ds) - kept)
            if not cs:
                parts.append(f"{arm} ran outside an eligible scope and is excluded")
                continue
            sp = sum(c["spend"] for c in cs)
            oc = sum(c["outcomes"] for c in cs)
            pend_o = any(c["outcome_pending"] for c in cs)
            txt = f"{arm} ({', '.join(sorted({c['ad_id'] for c in cs}))}) spent {money(sp)}"
            if pend_o:
                txt += " and its qualifying outcomes are still pending"
            elif oc:
                txt += f" for {oc} qualifying outcomes ({money(round(sp / oc, 2))} each)"
            else:
                txt += " with zero qualifying outcomes"
            if any(c["sec_pending"] for c in cs):
                txt += f"; {metric_phrase(req['secondary_metric']).lower()} is pending"
            else:
                n = sum(c["sec_num"] for c in cs); d = sum(c["sec_den"] for c in cs)
                if d:
                    rt = 100 * n / d
                    ok = {"<=": rt <= limit, ">=": rt >= limit, "<": rt < limit, ">": rt > limit}[req["secondary_operator"]]
                    txt += f"; {n} of {d} = {round(rt, 2)}%, which {'meets' if ok else 'misses'} the {limit:g}% limit"
            if dropped:
                txt += f" ({', '.join(dropped)} ran outside the eligible scope and is not pooled)"
            parts.append(txt)
        r0 = sorted(rs, key=lambda r: r["arm_id"])[-1]
        varied = varied_tokens(r0["changed_element"])
        if any(v.startswith("presentation") for v in varied):
            arm_ads = {}
            for d in store.get_deliveries_by_id([r["delivery_id"] for r in rs]):
                arm = next(r["arm_id"] for r in rs if r["delivery_id"] == d["delivery_id"])
                arm_ads.setdefault(arm, set()).add(d["ad_id"])
            found = catalog_diffs(store, arm_ads, arms, req["as_of"])
            if found:
                varied = found + [v for v in varied if not v.startswith("presentation") and not
                                  (v == "CTA" and any(f.startswith("CTA") for f in found))]
        if "caption language" in varied and "ad copy" in varied:
            varied.remove("ad copy")
        held = [h for h in held_tokens(r0["held_fixed"])
                if not any(h.split()[0].lower() in v.lower() for v in varied)]
        finding = ". ".join(p[0].upper() + p[1:] for p in parts) + "."
        dirty = contamination(rs)
        if dirty:
            finding += " The arms are not a clean comparison: " + "; ".join(dirty) + "."
        comps.append({"status": "analyzed", "comparison_id": cid, "arms": sorted(arms),
                      "varied": varied, "held_fixed": held, "finding": finding, "_dirty": dirty,
                      "_arm_cands": {a: [c for c in all_cands if set(c["deliveries"]) & set(ds) and c["eligible"]]
                                     for a, ds in arms.items()}})
        refs.append({"source_id": cid, "detail": f"Completed comparison. What differed: {'; '.join(varied)}."})
    return comps, refs


TEST_ASK = re.compile(
    r"(propos\w*|draft\w*|sketch\w*|recommend\w*|specify|write|design|suggest\w*|plan)\b[^.]{0,80}?"
    r"\b(test\b|tests\b|follow-up|edit\b|experiment|comparison|A/B)|testable|future test|A/B test", re.I)
NOT_TEST = re.compile(r"stress-test|test-mode|test whether|test drive", re.I)
PER_ARM = re.compile(r"\$(\d+(?:\.\d+)?)(?:\s*of media)?(?:-|\s+)(?:per|for each|each)[- ]arm|"
                     r"\$(\d+(?:\.\d+)?)\s+of media per arm|at least \$(\d+(?:\.\d+)?) of media per arm", re.I)
SETUP = re.compile(r"(?:one-time|setup|readout)[^$.]{0,30}\$(\d+(?:\.\d+)?)|\$(\d+(?:\.\d+)?)\s*(?:one-time|setup)", re.I)


def wants_test(q):
    return bool(TEST_ASK.search(NOT_TEST.sub("", q)))


def parse_date(text, year):
    m = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if m:
        return m.group(1)
    m = re.search(r"(" + "|".join(FULL_MONTHS) + r")\s+(\d{1,2})", text, re.I)
    if m:
        return f"{year}-{FULL_MONTHS.index(m.group(1).lower()) + 1:02d}-{int(m.group(2)):02d}"
    return None


def slot_terms(reason, year):
    """Parse test-slot terms embedded in a signed ad-limit reason. Returns list of slot dicts."""
    if not re.search(r"per arm", reason):
        return []
    start = None
    m = re.search(r"(?:test slot is|begins|Start)\s+([A-Z][a-z]+ \d{1,2}|\d{4}-\d{2}-\d{2})", reason)
    if m:
        start = parse_date(m.group(1), year)
    m = re.search(r"Allow (\w+) (?:more )?days", reason, re.I)
    review = None
    if m:
        review = WORDNUM.get(m.group(1).lower()) or (int(m.group(1)) if m.group(1).isdigit() else None)
    slots = []
    named = re.findall(r"(Standard|Accelerated) costs \$(\d+(?:\.\d+)?) total, ([^.]*)", reason)
    if named:
        for name, cost, rest in named:
            need = re.search(r"needs (\d+)", rest)
            day = re.search(r"(\d+) per arm per day", rest)
            avail = re.search(r"(?:has )?(\d+) (?:approved unique users |available )per arm", rest)
            slots.append(dict(name=name.lower(), cost=float(cost), need=int(need.group(1)) if need else None,
                              per_day=int(day.group(1)) if day else None,
                              available=int(avail.group(1)) if avail else None))
    else:
        per = re.search(r"\$(\d+(?:\.\d+)?) (?:for each|per) arm", reason)
        fee = re.search(r"\$(\d+(?:\.\d+)?) once", reason)
        need = re.search(r"(?:must book|takes) (\d+)", reason)
        avail = re.search(r"(\d+) available per arm", reason)
        day = re.search(r"(\d+) (?:assigned )?per arm (?:per|each) day|assign (\d+) per arm each day", reason)
        if per:
            slots.append(dict(name="slot", cost=2 * float(per.group(1)) + (float(fee.group(1)) if fee else 0),
                              need=int(need.group(1)) if need else None,
                              per_day=int(day.group(1) or day.group(2)) if day else None,
                              available=int(avail.group(1)) if avail else None))
    for s in slots:
        s["start"], s["review_days"] = start, review
        if s["need"] and s["per_day"] and start and review is not None:
            days = math.ceil(s["need"] / s["per_day"])
            s["delivery_days"] = days
            s["result_date"] = (dt.date.fromisoformat(start) + dt.timedelta(days=days + review)).isoformat()
    return slots


def seg_span_s(s):
    f = lambda ms: f"{ms / 1000:g}"
    return f"{f(s['segment_start_ms'])}–{f(s['segment_end_ms'])}s"


def best_segment(store, deliveries, as_of=None):
    segs = [s for s in store.get_video_segments(deliveries) if as_of is None or s["reported_on"] <= as_of]
    best = None
    for s in segs:
        if s["playbacks_at_start"] and s["segment_start_ms"] > 0:
            rate = 100 * (s["cta_clicks"] or 0) / s["playbacks_at_start"]
            if best is None or rate > best[0]:
                best = (rate, s)
    opening = min(segs, key=lambda s: s["segment_start_ms"]) if segs else None
    return best, opening


def proposed_test(req, store, base, left, limits_for_base):
    q = req["question"]
    ad = store.get_ads([base["ad_id"]]).get(base["ad_id"], {}) if base else {}
    best, opening = best_segment(store, base["deliveries"], req["as_of"]) if base else (None, None)
    if re.search(r"\b(copy|sentence|wording|message|headline)\b", q, re.I) and \
            not re.search(r"timestamp|opening|video|segment|shot|playback|footage|\bcut\b|scene|clip", q, re.I):
        best = None  # the ask is about words, not the cut
    outcome = event_phrase(req["success_event"])
    op_word = {"<=": "at or below", ">=": "at or above", "<": "below", ">": "above"}[req["secondary_operator"]]
    sec = metric_phrase(req["secondary_metric"]).lower()
    creative, refs = None, []
    held = ["audience", "placement", "offer", "CTA", "spend per arm"]
    if best:
        rate, s = best
        span = f"{ts(s['segment_start_ms'])}–{ts(s['segment_end_ms'])}"
        arms = ["current opening", f"{span} moment shown first"]
        varied = ["opening scene"]
        held = ["audience", "copy", "CTA", "offer", "placement"]
        creative = {"ad_variant_id": base["ad_id"], "element": "video opening", "reference": span,
                    "proposed_change": f"Open the video with the {span} moment.",
                    "reason": f"That segment drew {s['cta_clicks']} CTA clicks from {s['playbacks_at_start']} playbacks "
                              f"({rate:.2f} per 100) versus "
                              f"{100 * (opening['cta_clicks'] or 0) / opening['playbacks_at_start']:.2f} in the current opening.",
                    "source_id": s["segment_report_id"]}
        refs.append({"source_id": base["ad_id"], "detail": f"{ad.get('brand', '')} video ad that the edit would change."})
        refs.append({"source_id": s["segment_report_id"],
                     "detail": f"{span} in {s['delivery_id']}: {s['playbacks_at_start']} playbacks at the segment start, "
                               f"{s['cta_clicks']} CTA clicks."})
        # the segments the edit would move it ahead of (the current opening)
        for e in sorted(store.get_video_segments([s["delivery_id"]]), key=lambda e: e["segment_start_ms"]):
            if e["segment_start_ms"] < s["segment_start_ms"] and e["reported_on"] <= req["as_of"]:
                refs.append({"source_id": e["segment_report_id"],
                             "detail": f"{seg_span_s(e)} in {e['delivery_id']}: {e['playbacks_at_start']} starts, "
                                       f"{e['playbacks_at_end']} reaching the end, {e['cta_clicks']} CTA clicks."})
    elif base:
        line = (ad.get("ad_copy") or "").split("\n")[-1].strip()
        arms = [f"Current {base['ad_id']} copy", f"{base['ad_id']} with one rewritten line"]
        varied = ["one line of ad copy"]
        held = ["audience", "placement", "offer", "media", "CTA", "spend per arm"]
        creative = {"ad_variant_id": base["ad_id"], "element": "ad copy", "reference": line,
                    "proposed_change": "Rewrite this line to name the qualifying step directly; keep everything else fixed.",
                    "reason": "Isolates the copy as the only change.", "source_id": base["ad_id"]}
        refs.append({"source_id": base["ad_id"], "detail": f"{ad.get('brand', '')} ad copy, CTA, and linked creative."})
    else:
        return None, None, []
    t = {"status": "proposed", "comparison_id": None, "arms": arms, "varied": varied, "held_fixed": held,
         "decision_rule": f"Switch if the edit lowers cost per {outcome} and {sec} stays {op_word} "
                          f"{float(req['secondary_limit_pct']):g}% after both arms settle. Otherwise keep the current version."}
    # pricing: request-level per-arm price
    m = PER_ARM.search(q)
    year = int(req["as_of"][:4])
    if m:
        per = float(next(g for g in m.groups() if g))
        fee = SETUP.search(q)
        fee_v = float(next(g for g in fee.groups() if g)) if fee else 0.0
        cost = 2 * per + fee_v
        t.update(estimated_cost_usd=num(cost), available_for_test_usd=num(left), fits_budget=cost <= left + 1e-9)
    else:
        slots = [s for l in limits_for_base for s in slot_terms(l["reason"], year)]
        if slots:
            deadline = None
            D = r"((?:" + "|".join(FULL_MONTHS) + r") \d{1,2}|\d{4}-\d{2}-\d{2})"
            for pat in (r"\bby (?:the )?" + D, D + r" result deadline", r"review is on " + D, r"deadline (?:of|is) " + D,
                        r"report by " + D, r"results? (?:by|before) " + D):
                dm = re.search(pat, q, re.I)
                if dm:
                    deadline = parse_date(dm.group(1), year)
                    break
            feas = []
            for s in slots:
                ok_size = s["need"] is None or s["available"] is None or s["available"] >= s["need"]
                ok_date = None if not (deadline and s.get("result_date")) else s["result_date"] <= deadline
                feas.append((ok_size and s["cost"] <= left and ok_date is not False, s, ok_size, ok_date))
            notes = []
            for ok_all, sl, ok_size, ok_date in feas:
                nm = f"the {sl['name']} slot" if len(slots) > 1 else "the slot"
                if not ok_size:
                    notes.append(f"{nm} needs {sl['need']} per arm but only {sl['available']} are available")
                elif ok_date is False:
                    rd = sl["result_date"]
                    notes.append(f"{nm} would report on {MONTHS[int(rd[5:7]) - 1]} {int(rd[8:])}, after the deadline")
                elif sl["cost"] > left + 1e-9:
                    notes.append(f"{nm} costs {money(sl['cost'])}, more than the {money(left)} left")
            t["_slot_notes"] = notes
            ok_slots = [f for f in feas if f[0]]
            pick = max(ok_slots, key=lambda f: f[1]["need"] or 0) if ok_slots else feas[0]
            _, s, ok_size, ok_date = pick
            t.update(estimated_cost_usd=num(s["cost"]), available_for_test_usd=num(left),
                     fits_budget=s["cost"] <= left + 1e-9)
            if s["need"] is not None:
                t["sample_size_per_arm"] = s["need"]
                t["available_per_arm"] = s["available"]
            if s.get("result_date"):
                t["result_date"] = s["result_date"]
            if ok_date is not None:
                t["fits_deadline"] = ok_date
            if len(slots) > 1:
                t["slot"] = s["name"]
    return t, creative, refs


# ---------------------------------------------------------------- focus refs
FOCUS_VOLUME = re.compile(r"\b(most|largest|leaders?|apparent winner|stronger|highest|biggest)\b", re.I)
FOCUS_PENDING = re.compile(r"\b(pending|unfinished|blank|(?:arrives?|arriving|due|lands?) tomorrow|tomorrow's|still open|awaiting)\b", re.I)
ARCHIVE = re.compile(r"\b(archive|archived|historic|past campaign)\b", re.I)
PER_MARKET = re.compile(r"\bin each\b|\beach (?:approved )?market\b", re.I)


def region_pos(region, q):
    """Position of the first mention of a region in the question, or None.
    'designated area B' also matches 'area B'; 'US Pacific' also matches 'Pacific'."""
    if not region:
        return None
    words = region.split()
    for i in range(len(words)):
        tail = " ".join(words[i:])
        if i and (len(tail) < 4 or tail[0].islower()):
            continue
        m = re.search(r"\b" + re.escape(tail) + r"\b", q)
        if m:
            return m.start()
    return None


def funnel_counts(store, req, cands):
    """Latest funnel-stage count per delivery for a funnel event the question names (e.g. installs)."""
    q = req["question"].lower()
    ids = [d for c in cands for d in c["deliveries"]]
    rows = [o for o in store.get_outcomes(ids) if o["stage"] == "funnel" and o["reported_on"] <= req["as_of"]
            and o["count"] is not None]
    head = re.split(r"_(?:from|after|with|of|for)_", req["success_event"])[0].split("_")[-1]
    skip = {head.rstrip("s"), "attributed", "eligible", "confirmed"}
    vol = r"\b(?:most|largest|highest|biggest)\b(?:\W+\w+){0,3}?\W+"

    def asked(w):
        return re.search(vol + w + r"s?\b", q) or re.search(r"\b" + w + r"s?\W+leaders?\b", q)
    named = [o for o in rows if any(len(w) > 4 and w.rstrip("s") not in skip and asked(w)
                                    for w in o["event"].split("_"))]
    best = {}
    for o in named:
        if o["delivery_id"] not in best or o["reported_on"] > best[o["delivery_id"]]["reported_on"]:
            best[o["delivery_id"]] = o
    return {d: o["count"] for d, o in best.items()}


def focus_deliveries(req, all_cands, funded_keys, store=None):
    """Deliveries the question singles out but the plan does not fund: an ineligible archive or
    'trap' delivery, the volume leader that fails a check, a pending candidate, or a zero-cap
    placement for an ad that is funded elsewhere."""
    q = req["question"]
    out = []
    unf = [c for c in all_cands if (c["ad_id"], c["scope_id"]) not in funded_keys]
    pos = {c["region"]: region_pos(c["region"], q) for c in all_cands}
    named = sorted({r for r, p in pos.items() if p is not None}, key=lambda r: pos[r])
    in_named = lambda c: not named or c["region"] in named
    open_cap = lambda c: c["eligible"] and c.get("scope_cap") != 0 and not (c.get("limit") and c["limit"].get("max_spend_usd") == 0)
    nums = {int(n) for n in re.findall(r"(?<![$\w])(\d+)\b(?!%)", q)}
    # 1. ineligible delivery whose outcome count the question quotes, or the archive's best delivery
    trap = [c for c in all_cands if not c["eligible"] and not c["outcome_pending"] and c["outcomes"] in nums and in_named(c)]
    archive = bool(ARCHIVE.search(q))
    if archive and not trap and not re.search(r"delivery_\d+", q):
        inel = [c for c in all_cands if not c["eligible"] and not c["outcome_pending"] and in_named(c)] or \
               [c for c in all_cands if not c["eligible"] and not c["outcome_pending"]]
        if inel:
            trap.append(max(inel, key=lambda c: c["outcomes"]))
    out += trap
    # 2. volume leader that is not funded (the volume word belongs to the archive when one is named)
    if FOCUS_VOLUME.search(q) and not archive:
        funnel = funnel_counts(store, req, all_cands) if store else {}
        vol_of = (lambda c: sum(funnel.get(d, 0) for d in c["deliveries"])) if funnel else (lambda c: c["outcomes"])
        pool = [c for c in all_cands if c["eligible"] and not c["outcome_pending"] and open_cap(c)]
        regions = named if PER_MARKET.search(q) else [r for r in named if any(c["region"] == r for c in pool)][:1]
        for r in (regions or [None]):
            vs = [c for c in pool if r is None or c["region"] == r]
            if vs:
                lead = max(vs, key=lambda c: (vol_of(c), c["outcomes"]))
                if (lead["ad_id"], lead["scope_id"]) not in funded_keys:
                    out.append(lead)
    # 3. pending candidate: one in the first-named open market, plus one in every open market with nothing funded
    if FOCUS_PENDING.search(q):
        pend = [c for c in unf if open_cap(c) and (c["sec_pending"] or c["outcome_pending"]) and in_named(c)]
        funded_regions = {c["region"] for c in all_cands if (c["ad_id"], c["scope_id"]) in funded_keys}
        first = next((r for r in named if any(c["region"] == r for c in pend)), None)
        for r in sorted({c["region"] for c in pend}, key=lambda r: (pos.get(r) is None, pos.get(r) or 0)):
            if r == first or r not in funded_regions:
                cs = [c for c in pend if c["region"] == r]
                out.append(min(cs, key=lambda c: (c["cpo"] is None, c["cpo"] or 0, c["deliveries"][0])))
    # 4. hard stop: a zero-cap placement for an ad that is funded in another market
    if re.search(r"hard stop|cannot travel|can travel", q, re.I):
        funded_ads = {a for a, _ in funded_keys}
        out += [c for c in unf if c["eligible"] and c["ad_id"] in funded_ads
                and c.get("limit") and c["limit"].get("max_spend_usd") == 0]
    for d in re.findall(r"delivery_\d+", q):
        out += [c for c in all_cands if d in c["deliveries"]]
    uniq = []
    for c in out:
        if c not in uniq:
            uniq.append(c)
    return uniq


COMPARE_ASK = re.compile(r"\bcompar\w*|\bboth ads\b|\bcontrast\w*|\bcontrolled test|\btwo-arm|\bisolate|\bfollow-up\b", re.I)


# ---------------------------------------------------------------- row
def visible_slot_limits(req, store, scope_ids):
    """Latest visible ad-limit row that carries test-slot terms, searched across the case's scopes."""
    rows = [l for l in store.get_ad_limits(scope_ids) if l["reported_on"] <= req["as_of"]
            and slot_terms(l["reason"], int(req["as_of"][:4]))]
    return sorted(rows, key=lambda l: (l["reported_on"], l["limit_id"]))[-1:]


def isolation_test(req, comp, store):
    """Proposed test that changes only the first of several things an A/B test changed together."""
    arm_c = comp["_arm_cands"]
    ctrl = sorted({c["ad_id"] for c in arm_c.get(comp["arms"][0], [])})
    ctrl = ctrl[0] if ctrl else "the control ad"
    first, rest = comp["varied"][0], comp["varied"][1:]
    outcome = event_phrase(req["success_event"])
    op_word = {"<=": "at or below", ">=": "at or above", "<": "below", ">": "above"}[req["secondary_operator"]]
    keep = []
    for r in rest:
        m = re.match(r"CTA (“[^”]*”|no label) versus", r)
        keep.append(f"CTA {m.group(1)}" if m else r.split(" versus ")[0])
    return {"status": "proposed", "comparison_id": None,
            "arms": [f"{ctrl} as it ran", f"{ctrl} with only the {first} changed"],
            "varied": [first], "held_fixed": keep + ["audience", "placement", "offer", "spend per arm"] +
                                              (["one assignment roster, eligible scope only"] if comp["_dirty"] else []),
            "decision_rule": f"Credit the {first} only if it lowers cost per {outcome} with "
                             f"{metric_phrase(req['secondary_metric']).lower()} {op_word} {float(req['secondary_limit_pct']):g}% "
                             f"after both arms settle."}


def peer_idea(req, store, base, peer_ad, peer_del):
    """One creative idea borrowed from a peer ad, as a recommendation plus a proposed test."""
    if not peer_ad:
        return None, None
    first = re.split(r"(?<=[.!?])\s", (peer_ad["ad_copy"] or "").strip())[0][:140]
    ctr = f"{100 * peer_del['clicks'] / peer_del['impressions']:.2f}%" if peer_del and peer_del["impressions"] else None
    cr = {"ad_variant_id": base["ad_id"] if base else None,
          "element": "opening line" if base else "new still image and headline",
          "reference": f"{peer_ad['brand']} {peer_ad['ad_id']} opens: “{first}”",
          "proposed_change": ("Test a short, direct opening line in the style of the peer’s first line, "
                              "keeping the offer, CTA and audience fixed.") if base else
                             ("Brief a new still image that shows the product in the buyer’s real working setting, "
                              "with a headline that names the qualifying step."),
          "reason": (f"The peer ad drew a {ctr} click rate in {peer_del['delivery_id']}, " if ctr else "The peer ad ") +
                    "but it ran a different flight and offer, so it is an idea source, not a target.",
          "source_id": peer_ad["ad_id"]}
    if not base:
        return cr, None
    outcome = event_phrase(req["success_event"])
    op_word = {"<=": "at or below", ">=": "at or above", "<": "below", ">": "above"}[req["secondary_operator"]]
    test = {"status": "proposed", "comparison_id": None,
            "arms": [f"Current {base['ad_id']} opening", f"{base['ad_id']} with the peer-inspired opening line"],
            "varied": ["opening line of copy"], "held_fixed": ["media", "offer", "CTA", "audience", "placement", "spend per arm"],
            "decision_rule": f"Switch if the new opening lowers cost per {outcome} and "
                             f"{metric_phrase(req['secondary_metric']).lower()} stays {op_word} "
                             f"{float(req['secondary_limit_pct']):g}% after both arms settle. The peer’s own numbers are not the target."}
    return cr, test


def booked_allocs(booking, cands):
    out = []
    for leg in booking["pick"]["legs"]:
        sid = booking["by_reg"][leg["region"]]
        c = next((c for c in cands if c["ad_id"] == leg["ad"] and c["scope_id"] == sid), None)
        if c is None:
            continue
        c["proj"] = (c.get("proj") or 0) + leg["outcomes"]
        hit = next((x for x in out if x["c"] is c), None)
        if hit:
            hit["amount"] += leg["amount"]
        else:
            out.append(dict(c=c, amount=leg["amount"]))
    return out


def build_row(req, store):
    q = req["question"]
    fam = family(q)
    store.get_brief(req["campaign_id"])
    scopes, cands = build_candidates(req, store)
    for c in cands:
        c["region"] = scopes[c["scope_id"]]["region"] or scopes[c["scope_id"]]["country"]
    ctx = {"fam": fam, "scopes": scopes, "all_cands": cands}
    if fam == "F_worst_case_audit":
        ctx["bounds"] = apply_worst_case(req, store, cands)
    if fam == "F_placement_review_visible":
        ctx["placement"] = placement_match(req, store, cands)
    if fam in MEDIA_FAMS and llm.enabled():  # step 3: what the served creative shows (needs a model)
        need = ctx["placement"][0] if fam == "F_placement_review_visible" and ctx.get("placement") else None
        ctx["media"] = media.gate(req, store, cands, requirement=need)
    booking = plan_fixed_booking(req, cands, scopes) if fam == "F_fixed_booking_options" else None
    if booking:
        ctx["booking"] = booking
        funded = booked_allocs(booking, cands) if booking["pick"] else []
        left = round(float(req["budget_usd"]) - sum(x["amount"] for x in funded), 2)
    else:
        funded, left = allocate(req, cands, scopes)
    elig = sorted([c for c in cands if c["eligible"]], key=lambda c: c["deliveries"][0])
    if fam == "F_signoff_creative_fit" and funded:
        ctx["note"] = signed_note(req, store, funded[0]["c"]["scope_id"], funded[0]["c"]["ad_id"])
    funded_keys = {(x["c"]["ad_id"], x["c"]["scope_id"]) for x in funded}

    comps, comp_refs = analyzed_comparisons(req, store, elig, cands)
    creative_list, extra_refs = [], []

    # ---- which proposed test, if any, the question family calls for
    want = wants_test(q)
    base, lims = None, None
    if fam == "F_disappointing_launch":
        zr = zero_rule(req, cands)
        if zr:
            ctx["zero_rule"] = zr
            want = zr[1]
            base = zr[2]
    elif fam == "F_test_quote_deadline":
        want = True
        lims = visible_slot_limits(req, store, list(scopes))
    elif fam in ("F_single_edit_claim", "F_ab_apply_edit", "F_ab_reconstruct", "F_language_credit"):
        multi = next((c for c in comps if c["status"] == "analyzed" and (len(c["varied"]) > 1 or c["_dirty"])), None)
        if multi:
            ctx["multi"] = multi
            comps.append(isolation_test(req, multi, store))
            want = False
    if want:
        if base is None:
            if funded:
                base = funded[0]["c"]
            else:
                ranked = [c for c in elig if score(req, c) is not None]
                base = max(ranked, key=lambda c: score(req, c)) if ranked else (elig[0] if elig else None)
        if lims is None:
            lims = [l for l in store.get_ad_limits([base["scope_id"]]) if l["ad_id"] == base["ad_id"]
                    and l["reported_on"] <= req["as_of"]] if base else []
            lims = sorted(lims, key=lambda l: l["reported_on"])[-1:]
        prop, creative, prefs = proposed_test(req, store, base, left, lims)
        dq = re.search(r"draft creative question is ‘(.+?)’", q)
        if prop and dq and base:
            ask = dq.group(1).rstrip("?")
            prop.update(arms=[f"Current {base['ad_id']}", f"{base['ad_id']} with only the change the draft question asks about"],
                        varied=[f"the change in the draft question: “{dq.group(1)}”"])
            creative = {"ad_variant_id": base["ad_id"], "element": "draft creative change", "reference": dq.group(1),
                        "proposed_change": f"Make only the change this question describes ({ask[0].lower() + ask[1:]}) and keep "
                                           f"the rest of {base['ad_id']} fixed.",
                        "reason": "It answers the draft question directly and isolates one change.", "source_id": base["ad_id"]}
        if prop:
            comps.append(prop)
            if creative:
                creative_list.append(creative)
            extra_refs += prefs

    # evidence refs (sample template order)
    obj_phrase = {"cost_per_outcome": "Lower cost per", "max_confirmed_outcomes": "Maximize confirmed results for",
                  "net_value": "Maximize net value from"}[req["objective"]]
    refs = [{"source_id": req["case_id"],
             "detail": f"{obj_phrase} {event_phrase(req['success_event'])}. The budget is ${float(req['budget_usd']):g} "
                       f"and the evidence cutoff is {mon_d(req['as_of'])}."}]
    seen = set()
    for c in elig:
        sc = scopes[c["scope_id"]]
        if c["scope_id"] not in seen:
            seen.add(c["scope_id"])
            cap = sc["max_spend_usd"]
            refs.append({"source_id": c["scope_id"],
                         "detail": f"Eligible placement in {place(c['region'])}. " +
                                   (f"Spend cap {money(cap)}." if cap is not None else "No scope spend cap.")})
        for rid in c["out_reports"]:
            refs.append({"source_id": rid, "detail": f"{c['region']} qualifying outcome report for {c['ad_id']}"})
        for srow in c["sec_rows"]:
            if srow["numerator"] is None:
                d = f"{metric_phrase(req['secondary_metric'])} is pending. Expected {mon_d(srow['settles_on'])}."
            else:
                d = f"{metric_phrase(req['secondary_metric'])} was {srow['numerator']} of {srow['denominator']} over {srow['window_days']} days."
            refs.append({"source_id": srow["report_id"], "detail": d})
        if c["limit"]:
            refs.append({"source_id": c["limit"]["limit_id"], "detail": c["limit"]["reason"]})
    dels = {d["delivery_id"]: d for d in store.get_deliveries(list(scopes))}
    for x in funded:
        for did in x["c"]["deliveries"]:
            d = dels[did]
            refs.append({"source_id": did, "detail": f"{d['ad_id']} ran in {place(x['c']['region'])} on {mon_d(d['delivery_date'])} "
                                                     f"and spent {money(d['spend_usd'])}."})
    if re.search(r"\b(copy|wording|message|messages|emphasi[sz]e)\b", req["question"], re.I):
        ads = store.get_ads(sorted({x["c"]["ad_id"] for x in funded}))
        for aid in sorted(ads):
            if not any(r["source_id"] == aid for r in extra_refs):
                extra_refs.insert(0, {"source_id": aid, "detail": f"{ads[aid]['brand']} ad copy, CTA, and linked creative."})
    refs += extra_refs + comp_refs
    focus = focus_deliveries(req, cands, funded_keys, store)
    ad_refs = []  # (ad_id, why)
    # the other arm of a completed comparison
    for comp in comps:
        if comp["status"] != "analyzed":
            continue
        arm_dels = {r["delivery_id"] for r in store.get_ab_test_by_id([comp["comparison_id"]])}
        for c in cands:
            if set(c["deliveries"]) & arm_dels and c["eligible"]:
                ad_refs.append((c["ad_id"], "arm"))
                if (c["ad_id"], c["scope_id"]) not in funded_keys:
                    focus.append(c)
    # the cheaper unfunded rival in a funded market, when the question asks to compare or test
    if funded and COMPARE_ASK.search(req["question"]):
        for x in funded:
            ad_refs.append((x["c"]["ad_id"], "funded"))
            pool = [c for c in elig if c["scope_id"] == x["c"]["scope_id"] and (c["ad_id"], c["scope_id"]) not in funded_keys
                    and c["cpo"] is not None and c["ad_id"] != x["c"]["ad_id"]]
            if pool:
                rival = min(pool, key=lambda c: (c["cpo"], c["deliveries"][0]))
                ad_refs.append((rival["ad_id"], "rival"))
                focus.append(rival)
    # a named peer (competitor) ad: cite the creative and its delivery as context only
    all_peers = {p["ad_id"]: p for p in store.get_peer_ads(req["campaign_id"])}
    named_dels = sorted(set(re.findall(r"delivery_\d+", req["question"])))
    ctx["named"] = [(d, c) for d in named_dels for c in cands if d in c["deliveries"]]
    named_peer = {d["ad_id"] for d in store.get_deliveries_by_id(named_dels) if d["ad_id"] in all_peers}
    if named_peer:
        peers = [all_peers[a] for a in sorted(named_peer)]
    else:
        peers = [p for p in all_peers.values() if p["brand"] and re.search(r"\b" + re.escape(p["brand"]) + r"\b", req["question"])]
        if peers:
            qwords = set(re.findall(r"[a-z]{4,}", req["question"].lower()))
            peers = [max(peers, key=lambda p: (len(qwords & set(re.findall(r"[a-z]{4,}", (p["ad_copy"] or "").lower()))), p["ad_id"]))]
    for p in peers:
        ad_refs.append((p["ad_id"], "peer"))
    ads_all = store.get_ads(sorted({a for a, _ in ad_refs}))
    for aid, why in ad_refs:
        if aid in ads_all and not any(r["source_id"] == aid for r in refs):
            a = ads_all[aid]
            first = re.split(r"(?<=[.!?])\s", (a["ad_copy"] or "").strip())[0][:140]
            who = {"peer": f"Peer {a['brand']} ad", "funded": f"Funded {a['brand']} ad", "rival": f"Compared {a['brand']} ad",
                   "arm": f"{a['brand']} test-arm ad"}[why]
            refs.append({"source_id": aid, "detail": f"{who}. Copy opens: “{first}”"})
    pdels = [d for d in store.get_deliveries_for_ads([p["ad_id"] for p in peers]) if d["delivery_date"] <= req["as_of"]]
    if set(named_dels) & {d["delivery_id"] for d in pdels}:
        pdels = [d for d in pdels if d["delivery_id"] in named_dels]
    psc = store.get_scopes_by_id(sorted({d["scope_id"] for d in pdels}))
    for p in peers:
        ds = [d for d in pdels if d["ad_id"] == p["ad_id"]]
        local = [d for d in ds if region_pos(psc.get(d["scope_id"], {}).get("region"), req["question"]) is not None]
        d = max(local or ds, key=lambda d: (d["delivery_date"], d["delivery_id"]), default=None)
        if d and not any(r["source_id"] == d["delivery_id"] for r in refs):
            reg = psc.get(d["scope_id"], {}).get("region")
            refs.append({"source_id": d["delivery_id"],
                         "detail": f"Peer {d['ad_id']} ran{' in ' + place(reg) if reg else ''} on {mon_d(d['delivery_date'])}: "
                                   f"{money(d['spend_usd'])} spent, {d['impressions']:,} impressions, {d['clicks']} clicks. "
                                   f"A different flight and offer, so it is context, not a benchmark."})
    if fam in ("F_peer_engagement_target", "F_new_creative_brief") and peers:
        p0 = peers[0]
        pd = [d for d in pdels if d["ad_id"] == p0["ad_id"]]
        pd = max(pd, key=lambda d: (d["delivery_date"], d["delivery_id"]), default=None)
        base = funded[0]["c"] if funded and fam == "F_peer_engagement_target" else None
        cr, test = peer_idea(req, store, base, p0, pd)
        if cr and not creative_list:
            creative_list.append(cr)
        if test and not any(c["status"] == "proposed" for c in comps):
            comps.append(test)
        ctx["peer"] = (p0, pd)
    for c in focus:
        for did in c["deliveries"]:
            if any(r["source_id"] == did for r in refs):
                continue
            d = dels.get(did)
            if d:
                tag = "" if c["eligible"] else " This scope is not eligible for this buy."
                refs.append({"source_id": did, "detail": f"{d['ad_id']} ran in {place(c['region'])} on {mon_d(d['delivery_date'])}. "
                                                         f"{money(d['spend_usd'])} spent, {d['impressions']:,} impressions, {d['clicks']} clicks.{tag}"})

    row = {
        "case_id": req["case_id"],
        "allocations_json": [{"ad_variant_id": x["c"]["ad_id"], "scope": {"scope_id": x["c"]["scope_id"]},
                              "allocation_usd": num(x["amount"])} for x in funded],
        "unallocated_budget_usd": num(left),
        "decision_metrics_json": [metrics_row(req, c) for c in elig],
        "creative_recommendations_json": creative_list,
        "comparisons_json": [{k: v for k, v in c.items() if not k.startswith("_")} for c in comps],
        "evidence_refs_json": refs,
        "rationale": rationale(req, ctx, funded, left, elig, comps, scopes),
    }
    if llm.enabled():  # step 4: the writer rewrites the prose from these facts; a verifier guards the numbers
        row["rationale"], row["creative_recommendations_json"] = writer.rewrite(req, row, ctx, media_notes(req, store, ctx, row, fam))
    return row


def media_notes(req, store, ctx, row, fam):
    """What the model saw in the creatives that matter for this case, for the writer."""
    notes = [{"ad_id": aid, "scope_id": sid, "requirement": r["requirement"], "verdict": r["verdict"],
              "evidence": r["evidence"], "timestamp": r["timestamp"]} for (aid, sid), r in sorted((ctx.get("media") or {}).items())]
    if fam in DESCRIBE_FAMS:
        ids = []
        for cr in row["creative_recommendations_json"]:
            for k in ("ad_variant_id", "source_id"):
                v = cr.get(k) or ""
                if re.fullmatch(r"ad_\d+", v) and v not in ids:
                    ids.append(v)
        for a in row["allocations_json"]:
            if a["ad_variant_id"] not in ids:
                ids.append(a["ad_variant_id"])
        ads = store.get_ads(ids[:2])
        for aid in ids[:2]:
            if aid in ads:
                d = media.describe(store, ads[aid])
                if d:
                    notes.append({"ad_id": aid, "on_screen_text": d["on_screen_text"],
                                  "visual_details": d["visual_details"], "summary": d["summary"]})
    return notes
