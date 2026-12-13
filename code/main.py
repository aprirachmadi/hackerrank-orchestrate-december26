#!/usr/bin/env python3
"""Generate output.csv.

  python3 code/main.py                       # all 500 requests -> output.csv (no model unless a key is set)
  python3 code/main.py --cases case_71,case_61   # a few cases -> output_test.csv (for trying the model)
  python3 code/main.py --limit 10            # the first 10 cases -> output_test.csv
  python3 code/main.py --llm off             # force the deterministic agent, even with a key
  python3 code/main.py --llm cache           # reuse saved model answers, make no API calls
"""
import argparse, csv, json, os, sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(__file__))
from campaign_agent.data import Store, load_requests
from campaign_agent.planner import build_row
from campaign_agent import llm

COLS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
        "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def run_one(r, dataset):
    st = Store(dataset)
    row = build_row(r, st)
    return row, {"case_id": r["case_id"], "tool_calls": st.calls}


def main():
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    ap = argparse.ArgumentParser()
    ap.add_argument("--requests", default=os.path.join(root, "dataset", "marketing_requests.csv"))
    ap.add_argument("--dataset", default=os.path.join(root, "dataset"))
    ap.add_argument("--out", default=None, help="default output.csv, or output_test.csv with --cases/--limit")
    ap.add_argument("--traces", default=None)
    ap.add_argument("--cases", default="", help="comma-separated case ids to run (a test run)")
    ap.add_argument("--limit", type=int, default=0, help="run only the first N cases (a test run)")
    ap.add_argument("--llm", choices=["auto", "on", "cache", "off"], default=None,
                    help="auto (default): use a model only if ANTHROPIC_API_KEY (or CAMPAIGN_BASE_URL + CAMPAIGN_API_KEY) is set; on: also other SDK "
                         "credentials; cache: saved answers only; off: no model")
    ap.add_argument("--workers", type=int, default=4, help="parallel cases when a model is used")
    a = ap.parse_args()
    if a.llm:
        llm.set_mode(a.llm)
    reqs = load_requests(a.requests)
    test = bool(a.cases or a.limit)
    if a.cases:
        want = {c.strip() for c in a.cases.split(",") if c.strip()}
        reqs = [r for r in reqs if r["case_id"] in want]
        missing = want - {r["case_id"] for r in reqs}
        if missing:
            print(f"not found: {', '.join(sorted(missing))}")
    if a.limit:
        reqs = reqs[:a.limit]
    out = a.out or os.path.join(root, "output_test.csv" if test else "output.csv")
    traces = a.traces or os.path.join(root, "code", "evaluation", "traces_test.jsonl" if test else "traces.jsonl")
    mode = llm.mode()
    print(f"model mode: {mode}" + (f" (model {llm.model()})" if mode == "api" else ""))

    if mode == "off":
        results = [run_one(r, a.dataset) for r in reqs]  # the original sequential deterministic path
    else:
        with ThreadPoolExecutor(max_workers=max(1, a.workers)) as ex:
            results = list(ex.map(lambda r: run_one(r, a.dataset), reqs))

    os.makedirs(os.path.dirname(traces), exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f, open(traces, "w", encoding="utf-8") as tf:
        w = csv.DictWriter(f, fieldnames=COLS, lineterminator="\n")
        w.writeheader()
        for row, trace in results:
            tf.write(json.dumps(trace) + "\n")
            for k in COLS:
                if k.endswith("_json"):
                    row[k] = json.dumps(row[k], ensure_ascii=False, separators=(",", ":"))
            w.writerow(row)
    print(f"wrote {len(reqs)} rows to {out}")

    desc = (f"{len(reqs)} requests, `python3 code/main.py`" + (f" with model mode `{mode}`" if mode != "off" else "")
            + " (the run that produced this `output.csv`).")
    report = llm.usage_report(desc)
    if test:
        print(report)
    else:
        with open(os.path.join(root, "code", "evaluation", "usage_report.md"), "w", encoding="utf-8") as f:
            f.write(report)
    if mode != "off":
        for m, u in sorted(llm.USAGE.items()):
            print(f"{m}: {u['calls']} API calls, {u['cache_hits']} cached answers reused, {u['failures']} failed "
                  f"(those fall back to the code's own answer)")


if __name__ == "__main__":
    main()
