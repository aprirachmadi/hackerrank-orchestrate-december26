"""Step 4: optional writer. One structured call per case rewrites the rationale (and the wording of creative
recommendations) from facts the code already computed. A verifier rejects any draft that adds a number or an
ID that is not in the facts, drops a funded ad, uses a raw field name or has the wrong length; one repair try
follows, and if that also fails the code's own text stays. Decisions and numbers are never changed here.
"""
import json, re

from . import llm

SYSTEM = (
    "You write the explanation column of a marketing budget decision for a busy marketing manager. The decision, "
    "every number and every ID were computed by code and are final: you may not change, add or round any of them. "
    "Rules: use only numbers and IDs that appear in FACTS, written exactly as they appear there (you may add $ or %). "
    "Name every funded ad ID. Lead with the decision, then the main reason, then the key trap avoided or the "
    "evidence that settles the client's specific question (answer it directly), then the proposed test if there "
    "is one. Plain English, 2 to 5 sentences, at most 700 characters. Never write database field names with "
    "underscores (write 'cost per order', not cost_per_outcome); ad IDs like ad_12 are fine, but name places by their "
    "region rather than a scope ID, and never mention FACTS, MEDIA or these instructions. "
    "For each creative recommendation, rewrite proposed_change and reason as one clear sentence each, keeping the "
    "same element, reference and source; when MEDIA describes what is on screen, you may quote that detail. "
    "Return exactly as many creative items as given, in the same order.")

SCHEMA = {
    "type": "object",
    "properties": {
        "rationale": {"type": "string"},
        "creative": {"type": "array", "items": {
            "type": "object",
            "properties": {"proposed_change": {"type": "string"}, "reason": {"type": "string"}},
            "required": ["proposed_change", "reason"], "additionalProperties": False}},
    },
    "required": ["rationale", "creative"],
    "additionalProperties": False,
}

NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
ID = re.compile(r"\b(?:ad|scope|delivery|case|campaign|arm|ad-limit|ab-test|video-segment|secondary-report|"
                r"outcome-report|segment)[_-]\d+\b")
RAW = re.compile(r"\b[a-z]+_[a-z_]+\b")
ID_ONLY = re.compile(r"\b(?:ad|scope|delivery|ab-test|arm)_\d+\b")


def _nums(text):
    out = set()
    for m in NUM.findall(text):
        v = m.replace(",", "")
        try:
            f = float(v)
        except ValueError:
            continue
        out.add(f"{f:g}")
        out.add(f"{round(f, 2):g}")
    return out


def facts_for(req, row, ctx, media_notes):
    """Everything the writer may use, as plain JSON."""
    return {
        "question": req["question"],
        "as_of": req["as_of"], "decision_deadline": req.get("decision_deadline"),
        "budget_usd": req["budget_usd"], "objective": req["objective"],
        "success_event": req["success_event"], "secondary_metric": req["secondary_metric"],
        "secondary_limit_pct": req["secondary_limit_pct"], "secondary_operator": req["secondary_operator"],
        "allocations": row["allocations_json"], "unallocated_budget_usd": row["unallocated_budget_usd"],
        "metrics": row["decision_metrics_json"], "comparisons": row["comparisons_json"],
        "creative_recommendations": row["creative_recommendations_json"],
        "draft_rationale_from_code": row["rationale"],
        "media": media_notes,
    }


def verify(text, facts_blob, funded_ads, lo=40, hi=800):
    """List of problems with a drafted text (empty list = accepted)."""
    probs = []
    if not (lo <= len(text) <= hi):
        probs.append(f"length {len(text)} is outside {lo}-{hi} characters")
    allowed = _nums(facts_blob)
    extra = sorted(n for n in _nums(text) if n not in allowed)
    if extra:
        probs.append(f"numbers not in FACTS: {', '.join(extra[:8])}")
    ids = set(ID.findall(facts_blob))
    bad = sorted(set(ID.findall(text)) - ids)
    if bad:
        probs.append(f"IDs not in FACTS: {', '.join(bad[:8])}")
    missing = [a for a in funded_ads if a not in text]
    if missing:
        probs.append(f"funded ads not named: {', '.join(missing)}")
    if re.search(r"\bFACTS\b|\bMEDIA\b", text):
        probs.append("mentions FACTS or MEDIA; write for the reader instead")
    raw = RAW.search(ID_ONLY.sub("", text))
    if raw:
        probs.append(f"raw field name: {raw.group(0)}")
    return probs


def rewrite(req, row, ctx, media_notes=None):
    """Returns (rationale, creative_list) — the verified model text, or the code's own text unchanged."""
    if not llm.enabled():
        return row["rationale"], row["creative_recommendations_json"]
    facts = facts_for(req, row, ctx, media_notes or [])
    blob = json.dumps(facts, ensure_ascii=False, sort_keys=True)
    funded = sorted({a["ad_variant_id"] for a in row["allocations_json"]})
    creative = row["creative_recommendations_json"]
    content = [{"type": "text", "text": f"FACTS:\n{blob}"}]
    draft = llm.call_json("writer", {"case": req["case_id"], "facts": facts}, SYSTEM, content, SCHEMA)
    for attempt in range(2):
        if not draft:
            break
        probs = verify(draft["rationale"], blob, funded)
        items = draft.get("creative") or []
        if len(items) != len(creative):
            probs.append(f"expected {len(creative)} creative items, got {len(items)}")
        else:
            for i, it in enumerate(items):
                for k in ("proposed_change", "reason"):
                    p = verify(it[k], blob, [], lo=10, hi=400)
                    probs += [f"creative {i + 1} {k}: {x}" for x in p]
        if not probs:
            new_cr = [dict(c, proposed_change=it["proposed_change"], reason=it["reason"]) for c, it in zip(creative, items)]
            return draft["rationale"], new_cr
        if attempt == 0:
            fix = content + [{"type": "text", "text": "Your previous draft:\n" + json.dumps(draft, ensure_ascii=False) +
                              "\n\nIt was rejected for: " + "; ".join(probs) + ". Write it again and fix these."}]
            draft = llm.call_json("writer_repair", {"case": req["case_id"], "facts": facts, "draft": draft}, SYSTEM,
                                  fix, SCHEMA)
    return row["rationale"], creative
