"""The rationale column: a short, plain answer to the question that was asked.

Every number comes from the engine or the family rules. Sentences are kept short and in the
order a reader needs them: the decision, why money is left over (if any), then what the
question specifically asked about (a test, an audit, a credited edit, a peer ad)."""
import re

from .engine import ad_cap, min_outcomes, shared_cap

NOUNS = [  # success_event suffix -> what one outcome is called
    ("test_drive", "test drive"), ("token_spend_demo", "demo"), ("gift_claim", "gift claim"),
    ("kit_request", "kit request"), ("app_open", "app open"), ("test_mode_checkout", "checkout"),
    ("trade_in_estimate", "trade-in estimate"), ("cross_post", "cross-post"), ("app_order", "order"),
    ("review_of_passing_agent_change", "review"), ("workflow_after_install", "workflow"),
    ("ports_complete", "four-line switch"), ("grocery_order", "order"), ("multipack_order", "order"),
    ("from_new_install", "order"), ("drink_order", "order"), ("apple_unit", "unit"), ("_order", "order"),
    ("guide_download", "download"), ("in_store_purchase", "purchase"), ("working_project", "project"),
    ("campaign_published", "published campaign"), ("creme_bar", "order"),
]
PROPER = {"air monarch iv": "Air Monarch IV", "fold8": "Fold8", "soundgear": "Soundgear", "qr": "QR",
          "ai ": "AI ", "seven day": "seven-day", "two channel": "two-channel", "in store": "in-store",
          "test mode": "test-mode", "live mode": "live-mode", "Soundgear clips": "Soundgear Clips",
          "stock related": "stock-related", "no show": "no-show", "first order": "first-order"}
THE = {"Northeast", "West Coast", "Midwest", "United States"}


def noun(req, n=1):
    e = req["success_event"]
    w = next((v for k, v in NOUNS if e.endswith(k)), "outcome")
    if n == 1:
        return w
    return w[:-1] + "ies" if w.endswith("y") and not w.endswith("ay") else w + "s"


def sec_name(req):
    s = req["secondary_metric"].replace("_", " ")
    s = re.sub(r"^eligible ", "", s)
    for a, b in PROPER.items():
        s = s.replace(a, b)
    return s


MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def opt_names(names):
    names = ["the " + n[0].lower() + n[1:] if n.startswith(("Two", "Three", "Combined")) else "the " + n + " option"
             for n in names]
    return " and ".join(names)


def money(x):
    x = round(float(x), 2)
    return f"${x:,.0f}" if x == int(x) else f"${x:,.2f}"


def pct(x):
    return f"{x:.2f}".rstrip("0").rstrip(".") + "%"


def where(c):
    r = c.get("region") or ""
    return f"the {r}" if r in THE else r


def lim_text(req):
    op = {"<=": "at or below", ">=": "at or above", "<": "below", ">": "above"}[req["secondary_operator"]]
    return f"{op} {float(req['secondary_limit_pct']):g}%"


def value_text(req, c):
    obj = req["objective"]
    if obj == "max_confirmed_outcomes":
        if c.get("proj") is not None:
            return f"{c['proj']} projected {noun(req, c['proj'])}"
        return f"{c['outcomes']} confirmed {noun(req, c['outcomes'])} so far"
    if obj == "net_value":
        if c.get("net") is not None:
            return f"{money(c['net'])} projected net value from {c['proj']} {noun(req, c['proj'])}"
        return "the best net value per dollar"
    return f"{money(c['cpo'])} per {noun(req)}"


def decision(req, funded, left, ctx=None):
    res = (ctx or {}).get("media") or {}
    if not funded and res and all(r["verdict"] == "fail" for r in res.values()):
        return (f"Hold the full {money(req['budget_usd'])} for now: no eligible ad's served creative meets the signed "
                f"creative requirement.")
    if not funded:
        return f"Hold the full {money(req['budget_usd'])} for now: no eligible option clears the {sec_name(req)} limit " \
               f"({lim_text(req)}) with settled results and room to spend."
    parts = []
    for x in funded:
        c = x["c"]
        parts.append(f"{c['ad_id']} in {where(c)} with {money(x['amount'])} ({value_text(req, c)}, "
                     f"{sec_name(req)} {pct(c['sec_rate'])})")
    if len(parts) > 2:
        return "Fund " + "; ".join(parts[:-1]) + "; and " + parts[-1] + "."
    return "Fund " + " and ".join(parts) + "."


def leftover(req, funded, left, elig, scopes):
    if not funded or left <= 0.005:
        return None
    caps = []
    for x in funded:
        c = x["c"]
        acap = ad_cap(c)
        scap = scopes[c["scope_id"]]["max_spend_usd"]
        if acap is not None and abs(x["amount"] - int(acap + 1e-9)) < 1:
            caps.append(f"{c['ad_id']} is capped at {money(int(acap + 1e-9))} by its current ad limit")
        elif scap is not None and x["amount"] >= scap - 1:
            caps.append(f"{where(c)} is capped at {money(scap)}")
    sc = shared_cap(req)
    if sc:
        inside = sum(x["amount"] for x in funded if x["c"]["ad_id"] in sc[0])
        if inside >= sc[1] - 1:
            caps = [f"the shared {money(sc[1])} cap on {' and '.join(sorted(sc[0]))} is used up"]
    keys = {(x["c"]["ad_id"], x["c"]["scope_id"]) for x in funded}
    others = [c for c in elig if (c["ad_id"], c["scope_id"]) not in keys]
    why = (", ".join(caps[:-1]) + " and " + caps[-1] if len(caps) > 1 else caps[0]) if caps else "the funded lines are at their caps"
    if others:
        why += ", and no other eligible option can take the rest"
    return f"The other {money(left)} stays unallocated because {why}."


def rival(req, funded, elig):
    keys = {(x["c"]["ad_id"], x["c"]["scope_id"]) for x in funded}
    rest = [c for c in elig if (c["ad_id"], c["scope_id"]) not in keys]
    best_cpo = min((x["c"]["cpo"] for x in funded if x["c"]["cpo"]), default=None)
    need = min_outcomes(req)
    out = []
    fails = [c for c in rest if c["meets"] is False and c["cpo"] is not None and not c.get("bounds")
             and (best_cpo is None or c["cpo"] < best_cpo)]
    if fails and req["objective"] == "cost_per_outcome":
        f = min(fails, key=lambda c: c["cpo"])
        out.append(f"{f['ad_id']} in {where(f)} is cheaper at {money(f['cpo'])} per {noun(req)}, but its "
                   f"{sec_name(req)} is {pct(f['sec_rate'])}, outside the limit.")
    pend = [c for c in rest if (c["sec_pending"] or c["outcome_pending"]) and not c.get("bounds")]
    if pend:
        p = pend[0]
        what = "results are" if p["outcome_pending"] else sec_name(req) + " is"
        out.append(f"{p['ad_id']} in {where(p)} can’t be funded yet because its {what} still pending at the cutoff.")
    small = [c for c in rest if need and c["meets"] and c["cpo"] is not None and c["outcomes"] < need]
    if small:
        sm = small[0]
        out.append(f"{sm['ad_id']} in {where(sm)} has only {sm['outcomes']} confirmed {noun(req, sm['outcomes'])}, "
                   f"below the {need} the client requires.")
    return out


def test_text(req, comps):
    prop = next((c for c in comps if c["status"] == "proposed"), None)
    if not prop:
        return None
    if "fits_budget" in prop:
        s = (f"The proposed test costs {money(prop['estimated_cost_usd'])} against {money(prop['available_for_test_usd'])} left, "
             f"so it {'fits' if prop['fits_budget'] else 'does not fit'} the budget")
        if "fits_deadline" in prop:
            d = prop.get("result_date")
            d = f"{MONTHS[int(d[5:7]) - 1]} {int(d[8:])}" if d else "the result date"
            s += (f", and results would land on {d}, {'in time' if prop['fits_deadline'] else 'too late'} for the deadline")
        notes = prop.get("_slot_notes") or []
        bad = not prop["fits_budget"] or prop.get("fits_deadline") is False
        if bad and notes and prop.get("slot"):
            s += f". No slot works as quoted: {'; '.join(notes)}"
        elif notes and prop.get("slot"):
            s += f". The {prop['slot']} slot is used because {notes[0]}"
        return s + "."
    if prop["varied"][0].startswith("the change in the draft question"):
        ad = prop["arms"][0].replace("Current ", "")
        return f"Once approved, run it as a two-arm test on {ad} that changes only that one element."
    a0 = prop['arms'][0][0].lower() + prop['arms'][0][1:]
    return f"Next, test {change_phrase(prop['varied'][0])} on its own: {a0} against {prop['arms'][1]}."


def change_phrase(v):
    m = re.match(r"(copy language|played video window|CTA) (.+)", v)
    if m:
        return f"the {m.group(1)} ({m.group(2)})"
    if " versus " in v or v.startswith("one "):
        return v
    return "the " + v


def comparison_text(req, comps):
    a = next((c for c in comps if c["status"] == "analyzed"), None)
    if not a:
        return None
    arms = a.get("_arm_cands") or {}
    rates = []
    for arm in a["arms"]:
        cs = arms.get(arm) or []
        sp = sum(c["spend"] for c in cs)
        oc = sum(c["outcomes"] for c in cs)
        if cs and oc and not any(c["outcome_pending"] for c in cs):
            rates.append(sp / oc)
    gap = f" ({money(rates[0])} versus {money(rates[1])} per {noun(req)})" if len(rates) == 2 else ""
    if a.get("_dirty"):
        return f"The completed test{gap} isn’t a clean comparison because {a['_dirty'][0]}, so its lift can’t be credited; a rerun should assign everyone from one roster in the eligible scope."
    if len(a["varied"]) > 1:
        return (f"The completed test{gap} changed {change_phrase(a['varied'][0])} and also {change_phrase(a['varied'][1])}, "
                f"so the result can’t be credited to one edit.")
    return f"The completed test{gap} changed only {change_phrase(a['varied'][0])}, so the difference can be credited to that change."


def _clip(t, n=150):
    t = (t or "").strip().rstrip(".")
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def media_text(ctx, funded):
    """Sentences from the optional media check (step 3): what the funded creative shows, and which ad failed."""
    res = ctx.get("media") or {}
    out = []
    keys = {(x["c"]["ad_id"], x["c"]["scope_id"]) for x in funded}
    for (aid, sid), r in sorted(res.items()):
        at = f" at {r['timestamp']}" if r.get("timestamp") else ""
        if (aid, sid) in keys and r["verdict"] == "pass":
            out.append(f"The {aid} creative that played meets the signed creative note: {_clip(r['evidence'])}{at}.")
    for (aid, sid), r in sorted(res.items()):
        at = f" at {r['timestamp']}" if r.get("timestamp") else ""
        if (aid, sid) not in keys and r["verdict"] == "fail":
            out.append(f"{aid} is held back because what played does not meet that note: {_clip(r['evidence'])}{at}.")
    return out[:2]


def family_text(req, ctx, funded, elig, comps):
    fam = ctx.get("fam")
    out = media_text(ctx, funded)
    b = next((c.get("bounds") for c in elig if c.get("bounds")), None)
    if fam == "F_worst_case_audit" and b:
        out.append(f"The {b['ad_id']} audit has {b['misroutes']} misroute{'s' if b['misroutes'] != 1 else ''} in {b['adjudicated']} checked checkouts with "
                   f"{b['unresolved']} unresolved, so its rate is {pct(b['best'])} at best and {pct(b['worst'])} at worst.")
        if b["passes"]:
            out.append(f"Even the worst case meets the {float(req['secondary_limit_pct']):g}% limit, and it can take "
                       f"{b['tolerable']} more misroutes; one more beyond that, or a higher count in a new audit, would change the call.")
        else:
            out.append(f"The worst case breaks the {float(req['secondary_limit_pct']):g}% limit, so {b['ad_id']} waits; it can take only "
                       f"{b['tolerable']} more misroute, and clearing both open checkouts would change the call.")
        return out
    bk = ctx.get("booking")
    if bk:
        pk = bk["pick"]
        if pk:
            legs = ", ".join(f"{money(l['amount'])} on {l['ad']} in {l['region']}" for l in pk["legs"])
            out.append(f"Book {opt_names(pk['names'])} ({legs}): {money(pk['spend'])} for {pk['outcomes']} planned "
                       f"{noun(req, pk['outcomes'])}, with {pk['uninstalls']} uninstalls from {pk['installs']} installs "
                       f"({pct(pk['rate'])}).")
        bad = [t for t in bk["tried"] if not t["ok"] and t["outcomes"] > (pk["outcomes"] if pk else 0)]
        if bad:
            t = max(bad, key=lambda t: t["outcomes"])
            out.append(f"Booking {opt_names(t['names'])} would give {t['outcomes']}, but {t['why'][0]}.")
        return out
    zr = ctx.get("zero_rule")
    if zr:
        ad, holds, c = zr
        if holds:
            out.append(f"{ad} has a settled count of zero, so the follow-up creative test on {ad} should go ahead.")
        elif c and c["outcome_pending"]:
            out.append(f"{ad}’s count hasn’t settled yet, so hold the follow-up test until it does.")
        elif c:
            out.append(f"{ad} has {c['outcomes']} settled {noun(req, c['outcomes'])}, not zero, so no follow-up test is needed now.")
        return out
    if fam in ("F_single_edit_claim", "F_ab_apply_edit", "F_ab_reconstruct", "F_language_credit", "F_live_today_ab"):
        t = comparison_text(req, comps)
        if t:
            out.append(t)
        if fam == "F_single_edit_claim":
            ok = sorted({c["region"] for c in elig})
            no = sorted({s["region"] for s in ctx.get("scopes", {}).values() if not s["eligible"]} - set(ok))
            out.append(f"It can be repeated only in eligible markets ({', '.join(ok)})"
                       + (f"; {', '.join(no)} {'is' if len(no) == 1 else 'are'} not eligible." if no else "."))
        return out
    pl = ctx.get("placement")
    decisive = any(r["verdict"] in ("pass", "fail") for r in (ctx.get("media") or {}).values())
    if pl and decisive:  # the media check looked at the creative itself; the file-name guess is not needed
        out.append(f"The placement approval requires the {pl[0]}; keep that creative visible as shipped.")
        return out
    if pl:
        need, best, _ = pl
        if best:
            out.append(f"The placement approval requires the {need}, and only {best} uses it, so that is the ad to fund; "
                       f"keep that creative visible as shipped.")
        else:
            out.append(f"The placement approval requires the {need}; the catalog does not settle which ad uses it, "
                       f"so check the creative before booking.")
        return out
    nt = ctx.get("note")
    if nt:
        l, keep = nt
        out.append(f"The latest signed placement note ({l['limit_id']}) says: {' '.join(keep)} "
                   f"Those details must survive any refresh.")
        return out
    if ctx.get("peer"):
        p, d = ctx["peer"]
        first = re.split(r"(?<=[.!?])\s", (p["ad_copy"] or "").strip())[0]
        first = first if len(first) <= 90 else first[:87].rsplit(" ", 1)[0] + "…"
        out.append(f"The {p['brand']} ad ran a different flight and offer, so it can’t set a target. "
                   f"The detail worth borrowing is its short, direct opening line, “{first}”.")
        return out
    keys = {(x["c"]["ad_id"], x["c"]["scope_id"]) for x in funded}
    for d, c in ctx.get("named", []):
        if (c["ad_id"], c["scope_id"]) in keys:
            continue
        look = f" looks stronger at {money(c['cpo'])} per {noun(req)}" if c["cpo"] else ""
        if not c["eligible"]:
            out.append(f"{d}{look + ', but it' if look else ''} ran in a {c['region']} scope that is not eligible for this buy, "
                       f"so it is context, not a benchmark.")
        elif c["outcome_pending"] or c["sec_pending"]:
            out.append(f"{d} is still pending at the cutoff, so it can’t be used yet.")
        elif c["meets"] is False:
            out.append(f"{d}{look}, but its {sec_name(req)} of {pct(c['sec_rate'])} is outside the limit.")
        break
    dq = re.search(r"draft creative question is ‘(.+?)’", req["question"])
    if dq and fam in ("F_split_draft_question", "F_shared_cap"):
        out.append(f"The draft test (“{dq.group(1)}”) is still awaiting approval, so it doesn’t change today’s spend.")
    m = re.search(r"why (.+?) and the final result disagree", req["question"])
    if fam == "F_funnel_disagree" and m:
        out.append(f"{m.group(1)[0].upper() + m.group(1)[1:]} are earlier steps that include people who never finish, "
                   f"so the budget follows the final {noun(req)} count.")
    return out


def trap(req, ctx, funded):
    """An ineligible delivery that looks better than what was funded: the usual reason a summary misleads."""
    best = min((x["c"]["cpo"] for x in funded if x["c"]["cpo"]), default=None)
    if best is None or req["objective"] != "cost_per_outcome":
        return None
    bad = [c for c in ctx.get("all_cands", []) if not c["eligible"] and c["cpo"] and c["cpo"] < best]
    if not bad:
        return None
    c = min(bad, key=lambda c: c["cpo"])
    return (f"{c['ad_id']} in {where(c)} looks cheaper at {money(c['cpo'])} per {noun(req)}, but that scope isn’t eligible, "
            f"so only the eligible breakdown counts.")


def rationale(req, ctx, funded, left, elig, comps, scopes):
    s = []
    fam_lines = family_text(req, ctx, funded, elig, comps)
    if ctx.get("booking") and ctx["booking"]["pick"]:
        s += fam_lines
        fam_lines = []
        lo = f"The other {money(left)} stays unallocated because the options can’t be split." if left > 0.005 else None
    else:
        s.append(decision(req, funded, left, ctx))
        lo = leftover(req, funded, left, elig, scopes)
    if lo:
        s.append(lo)
    s += fam_lines
    if not fam_lines and len(s) < 3:
        tp = trap(req, ctx, funded)
        if tp:
            s.append(tp)
        elif funded and len(s) == 1:
            need = min_outcomes(req)
            c0 = funded[0]["c"]
            keys = {(x["c"]["ad_id"], x["c"]["scope_id"]) for x in funded}
            nxt = [c for c in elig if (c["ad_id"], c["scope_id"]) not in keys and c["meets"] and c["cpo"]]
            if need:
                s.append(f"{c0['ad_id']} has {c0['outcomes']} confirmed {noun(req, c0['outcomes'])}, above the {need} "
                         f"the client requires before funding.")
            elif nxt and req["objective"] == "cost_per_outcome":
                n = min(nxt, key=lambda c: c["cpo"])
                s.append(f"It beats {n['ad_id']} in {where(n)}, which also meets the limit but costs {money(n['cpo'])} per {noun(req)}.")
    t = test_text(req, comps)
    if t and len(s) < 4 and not ctx.get("no_test_line"):
        s.append(t)
    for r in rival(req, funded, elig):
        if len(s) < 4:
            s.append(r)
    return " ".join(s)
