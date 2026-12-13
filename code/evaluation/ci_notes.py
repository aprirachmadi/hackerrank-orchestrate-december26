"""Turns a test run's results into GitHub annotations, so they can be read from the check run.

Used only by .github/workflows/llm-3case-test.yml. Reads output_test.csv, the run's printed log and the
evaluator's report; prints `::notice` lines. Never reads or prints any key.
"""
import csv, json, os, re, sys
from collections import Counter

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def note(title, text):
    text = text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    print(f"::notice title={title}::{text[:6000]}")


def _ads(js):
    try:
        return ", ".join(f"{a['ad_variant_id']} ${a['allocation_usd']}" for a in json.loads(js)) or "nothing funded"
    except ValueError:
        return js[:200]


def full(run_log_path, base_path):
    """Notes for a full 500-case run: evaluator headline, usage, problems, and what the model changed."""
    run_log = open(run_log_path, encoding="utf-8", errors="replace").read()
    lines = run_log.splitlines()
    usage = [l for l in lines if re.search(r"API calls|model mode|CAMPAIGN_MAX_FAILURES|Total tokens", l)]
    probs = Counter(re.sub(r"\(.*?\)|\d+", "#", l)[:160] for l in lines if re.match(r"(warning|error):", l))
    note("Usage", "\n".join(usage) + "\n\nProblems (count x message):\n" +
         ("\n".join(f"{n} x {m}" for m, n in probs.most_common(12)) or "none"))
    ev = os.path.join(ROOT, "code", "evaluation", "evaluation.md")
    if os.path.exists(ev):
        note("Evaluator", "\n".join(open(ev, encoding="utf-8").read().splitlines()[:6]))
    base = {r["case_id"]: r for r in csv.DictReader(open(base_path, encoding="utf-8"))}
    rows = list(csv.DictReader(open(os.path.join(ROOT, "output.csv"), encoding="utf-8")))
    changed = [r for r in rows if r["case_id"] in base and
               json.loads(r["allocations_json"] or "[]") != json.loads(base[r["case_id"]]["allocations_json"] or "[]")]
    rewritten = sum(1 for r in rows if r["case_id"] in base and r["rationale"] != base[r["case_id"]]["rationale"])
    note("What the model changed", f"{len(rows)} rows. Funding changed in {len(changed)} cases; rationale rewritten in "
         f"{rewritten} cases.\n" + "\n".join(f"{r['case_id']}: {_ads(base[r['case_id']]['allocations_json'])} -> "
                                               f"{_ads(r['allocations_json'])}" for r in changed[:40]))
    for r in changed[:6]:
        note(f"Changed {r['case_id']}", f"before: {_ads(base[r['case_id']]['allocations_json'])}\nafter: "
             f"{_ads(r['allocations_json'])}\n\nrationale: {r['rationale']}")
    for r in [x for x in rows if x not in changed][:3]:
        note(f"Example {r['case_id']}", f"funding: {_ads(r['allocations_json'])}\n\nrationale: {r['rationale']}")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--full":
        return full(sys.argv[2], sys.argv[3])
    run_log = open(sys.argv[1], encoding="utf-8", errors="replace").read() if len(sys.argv) > 1 else ""
    usage = [l for l in run_log.splitlines() if re.search(r"API calls|model mode|warning|error|note:", l)]
    note("Run log (model lines)", "\n".join(usage[-40:]) or "(no model lines)")
    ev = os.path.join(ROOT, "evaluation_test.md")
    if os.path.exists(ev):
        note("Evaluator", open(ev, encoding="utf-8").read()[:3000])
    for r in csv.DictReader(open(os.path.join(ROOT, "output_test.csv"), encoding="utf-8")):
        note(r["case_id"], f"allocations: {r['allocations_json']}\n\nrationale: {r['rationale']}\n\n"
                           f"creative: {r['creative_recommendations_json'][:1500]}")


if __name__ == "__main__":
    main()
