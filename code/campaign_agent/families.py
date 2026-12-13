"""Question-family rules (step 2 of the handover). Each rule reads the request text and the
engine's candidates; nothing here is keyed to a case id."""
import itertools
import math
import re

# ---------------------------------------------------------------- worst-case audit (F_worst_case_audit)
AUDIT = re.compile(r"fixed (\d+)-checkout cohort: (\d+) have been adjudicated and (\w+) (?:is|are) unresolved.*?"
                   r"records (\d+) misroutes? among", re.S)
WORD = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def worst_case_bounds(req):
    m = AUDIT.search(req["question"])
    if not m:
        return None
    n, adj, unres, k = int(m.group(1)), int(m.group(2)), m.group(3), int(m.group(4))
    u = WORD.get(unres.lower(), int(unres) if unres.isdigit() else n - adj)
    lim = float(req["secondary_limit_pct"])
    best, worst = 100 * k / n, 100 * (k + u) / n
    tolerable = math.floor(lim * n / 100 + 1e-9) - k
    return dict(cohort=n, adjudicated=adj, unresolved=u, misroutes=k, best=best, worst=worst,
                passes=worst <= lim + 1e-9, tolerable=max(tolerable, 0))


def apply_worst_case(req, store, cands):
    """Give the pending audited arm its worst-case rate so the allocator can judge it."""
    b = worst_case_bounds(req)
    if not b:
        return None
    lang = re.search(r"(English|Spanish|Telugu|Marathi)\s+(?:delivery|variant|arm)", req["question"])
    target = None
    pending = [c for c in cands if c["eligible"] and c["sec_pending"]]
    if lang and pending:
        for c in pending:
            ad = store.get_ads([c["ad_id"]]).get(c["ad_id"], {})
            copy = ad.get("ad_copy") or ""
            spanish = bool(re.search(r"[áéíóúñ¿¡]|\b(?:tu|enlace|prueba)\b", copy, re.I))
            if (lang.group(1) == "Spanish") == spanish:
                target = c
    target = target or (pending[0] if pending else None)
    if not target:
        return None
    target.update(sec_num=b["misroutes"] + b["unresolved"], sec_den=b["cohort"], sec_rate=b["worst"],
                  sec_pending=False, meets=b["passes"], sec_projected=True, bounds=b)
    b["ad_id"] = target["ad_id"]
    return b


# ---------------------------------------------------------------- fixed booking options (F_fixed_booking_options)
SINGLE_OPT = re.compile(r"(?P<name>[A-Z][\w\- ]+?):\s*spend \$(?P<amt>\d+(?:\.\d+)?) on (?P<ad>ad_\d+) in (?P<reg>[A-Z][\w ]+?) "
                        r"for (?P<out>\d+) qualifying \w+ from (?P<inst>\d+) installs with (?P<un>\d+) expected uninstalls?")
BUNDLE_OPT = re.compile(r"(?P<name>[A-Z][\w\- ]+?bundle):\s*spend \$(?P<a1>\d+(?:\.\d+)?) on (?P<r1>[A-Z][\w ]+?) (?P<ad1>ad_\d+) "
                        r"for (?P<o1>\d+) qualifying \w+ and \$(?P<a2>\d+(?:\.\d+)?) on (?P<r2>[A-Z][\w ]+?) (?P<ad2>ad_\d+) for (?P<o2>\d+)\."
                        r"\s*The bundle projects (?P<u1>\d+) uninstalls? from (?P<i1>\d+) [\w ]+? installs and (?P<u2>\d+) from (?P<i2>\d+)")
MARKET_CAP = re.compile(r"(\d+(?:\.\d+)?)% uninstall cap in every funded market")


def booking_options(q):
    opts = []
    for m in SINGLE_OPT.finditer(q):
        opts.append(dict(name=m["name"].strip(), legs=[dict(ad=m["ad"], region=m["reg"].strip(), amount=float(m["amt"]),
                                                             outcomes=int(m["out"]), installs=int(m["inst"]),
                                                             uninstalls=int(m["un"]))]))
    m = BUNDLE_OPT.search(q)
    if m:
        opts.append(dict(name=m["name"].strip(), bundle=True, legs=[
            dict(ad=m["ad1"], region=m["r1"].strip(), amount=float(m["a1"]), outcomes=int(m["o1"]),
                 installs=int(m["i1"]), uninstalls=int(m["u1"])),
            dict(ad=m["ad2"], region=m["r2"].strip(), amount=float(m["a2"]), outcomes=int(m["o2"]),
                 installs=int(m["i2"]), uninstalls=int(m["u2"]))]))
    return opts


def plan_fixed_booking(req, cands, scopes):
    """Pick the feasible combination of fixed options with the most projected outcomes."""
    q = req["question"]
    opts = booking_options(q)
    if len(opts) < 2:
        return None
    budget = float(req["budget_usd"])
    lim = float(req["secondary_limit_pct"])
    mc = MARKET_CAP.search(q)
    market_cap = float(mc.group(1)) if mc else None
    overlaps = "bundle overlaps both standalone" in q
    by_reg = {}
    for sid, s in scopes.items():
        if s["eligible"]:
            by_reg[s["region"]] = sid
    tried = []
    for r in range(1, len(opts) + 1):
        for combo in itertools.combinations(opts, r):
            if overlaps and any(o.get("bundle") for o in combo) and len(combo) > 1:
                continue
            legs = [l for o in combo for l in o["legs"]]
            why = []
            spend = sum(l["amount"] for l in legs)
            if spend > budget + 1e-9:
                why.append(f"costs ${spend:g}, over the ${budget:g} budget")
            per = {}
            for l in legs:
                sid = by_reg.get(l["region"])
                if not sid:
                    why.append(f"{l['region']} is not an eligible market")
                    continue
                per.setdefault(sid, []).append(l)
            for sid, ls in per.items():
                amt = sum(l["amount"] for l in ls)
                cap = scopes[sid]["max_spend_usd"]
                if cap is not None and amt > cap + 1e-9:
                    why.append(f"{scopes[sid]['region']} spend ${amt:g} is over its ${cap:g} cap")
                for l in ls:
                    c = next((c for c in cands if c["ad_id"] == l["ad"] and c["scope_id"] == sid), None)
                    acap = c["limit"]["max_spend_usd"] if c and c["limit"] else None
                    if acap is not None and l["amount"] > acap + 1e-9:
                        why.append(f"{l['ad']} ${l['amount']:g} is over its ${acap:g} ad cap")
                if market_cap is not None:
                    un, ins = sum(l["uninstalls"] for l in ls), sum(l["installs"] for l in ls)
                    if ins and 100 * un / ins > market_cap + 1e-9:
                        why.append(f"{scopes[sid]['region']} projects {un} of {ins} = {100 * un / ins:.0f}% uninstalls, over the {market_cap:g}% market cap")
            un, ins = sum(l["uninstalls"] for l in legs), sum(l["installs"] for l in legs)
            rate = 100 * un / ins if ins else None
            if rate is not None and rate > lim + 1e-9:
                why.append(f"combined uninstalls {un} of {ins} = {rate:.1f}% are over the {lim:g}% limit")
            tried.append(dict(names=[o["name"] for o in combo], legs=legs, spend=spend,
                              outcomes=sum(l["outcomes"] for l in legs), uninstalls=un, installs=ins, rate=rate,
                              ok=not why, why=why, per=per))
    ok = [t for t in tried if t["ok"]]
    if not ok:
        return dict(pick=None, tried=tried, by_reg=by_reg)
    pick = max(ok, key=lambda t: (t["outcomes"], -t["spend"]))
    return dict(pick=pick, tried=tried, by_reg=by_reg)


# ---------------------------------------------------------------- disappointing launch (F_disappointing_launch)
ZERO_RULE = re.compile(r"follow-up creative test for (ad_\d+) only if the current cohort has a settled count of zero")


def zero_rule(req, cands):
    """(ad_id, holds, candidate) for 'test ad_N only if its settled count is zero'."""
    m = ZERO_RULE.search(req["question"])
    if not m:
        return None
    ad = m.group(1)
    cs = [c for c in cands if c["ad_id"] == ad and c["eligible"]]
    if not cs:
        return ad, False, None
    c = cs[0]
    return ad, (not c["outcome_pending"] and c["outcomes"] == 0), c


# ---------------------------------------------------------------- contaminated A/B (F_ab_reconstruct)
CONTAM = [
    (re.compile(r"never used the [\w\- ]*roster"), "a late delivery never used the assignment roster"),
    (re.compile(r"audience expansion replenished"), "automatic audience expansion refilled the treatment"),
    (re.compile(r"paced to the [\w\- ]+ audience after assignment"), "the treatment was re-paced to a different audience after assignment"),
    (re.compile(r"No cross-list [\w\- ]*key|reconcile within each delivery only"), "receipts cannot be matched across deliveries"),
    (re.compile(r"still open at the booking cutoff"), "the publisher check is still open at the cutoff"),
]


def contamination(rows):
    text = " ".join(r["assignment_method"] or "" for r in rows)
    return [why for rx, why in CONTAM if rx.search(text)]


# ---------------------------------------------------------------- placement requirement (F_placement_review_visible)
PLACEMENT_REQ = re.compile(r"requires the shipped creative to use (.+?)\.(?:\s|$)")
REQ_STOP = {"the", "and", "with", "use", "creative", "copy", "wording", "message", "visual", "still", "video",
            "headphones", "first", "focused"}


def _stems(text):
    return {w[:5] for w in re.findall(r"[a-z0-9]+", (text or "").lower().replace("-", " ")) if len(w) > 2}


def placement_match(req, store, cands):
    """Which eligible ad matches the creative the placement approval requires. Words from the
    requirement are matched against each ad's media file name (double weight) and copy; words
    after 'no' count against an ad that has them. Returns (requirement, ad_id, scores) or None."""
    m = PLACEMENT_REQ.search(req["question"])
    if not m:
        return None
    need = m.group(1)
    neg = _stems(" ".join(re.findall(r"\bno ([\w-]+)", need)))
    want = _stems(re.sub(r"\bno [\w-]+", "", need)) - _stems(" ".join(REQ_STOP))
    ads = store.get_ads(sorted({c["ad_id"] for c in cands if c["eligible"]}))
    scores = {}
    for aid, a in ads.items():
        fn = _stems(a["media_path"].split("/")[-1].rsplit(".", 1)[0])
        cp = _stems(a["ad_copy"])
        scores[aid] = 2 * len(want & fn) + len(want & cp) - 3 * len(neg & (fn | cp))
    if not scores:
        return None
    top = max(scores.values())
    best = [a for a, s in scores.items() if s == top]
    if len(best) != 1 or top <= 0:
        return need, None, scores
    for c in cands:
        if c["eligible"] and c["ad_id"] != best[0]:
            c["fund_ok"] = False
            c["why_not"] = "does not use the creative the placement approval requires"
    return need, best[0], scores


# ---------------------------------------------------------------- signed placement note (F_signoff_creative_fit)
NOTE_KEEP = re.compile(r"((?:Artwork must show|Keep|Require|Show)[^.]*\.)")


def signed_note(req, store, scope_id, ad_id):
    rows = [l for l in store.get_ad_limits([scope_id]) if l["ad_id"] == ad_id and l["reported_on"] <= req["as_of"]
            and l["effective_on"] <= req["as_of"]]
    if not rows:
        return None
    l = max(rows, key=lambda l: (l["effective_on"], l["reported_on"], l["limit_id"]))
    keep = NOTE_KEEP.findall(l["reason"])
    return (l, keep) if keep else None
