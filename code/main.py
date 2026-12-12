#!/usr/bin/env python3
"""Generate output.csv.   python code/main.py --requests dataset/marketing_requests.csv --out output.csv"""
import argparse, csv, json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from campaign_agent.data import Store, load_requests
from campaign_agent.planner import build_row

COLS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
        "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def main():
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    ap = argparse.ArgumentParser()
    ap.add_argument("--requests", default=os.path.join(root, "dataset", "marketing_requests.csv"))
    ap.add_argument("--dataset", default=os.path.join(root, "dataset"))
    ap.add_argument("--out", default=os.path.join(root, "output.csv"))
    ap.add_argument("--traces", default=os.path.join(root, "code", "evaluation", "traces.jsonl"))
    a = ap.parse_args()
    reqs = load_requests(a.requests)
    os.makedirs(os.path.dirname(a.traces), exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as f, open(a.traces, "w", encoding="utf-8") as tf:
        w = csv.DictWriter(f, fieldnames=COLS, lineterminator="\n")
        w.writeheader()
        for r in reqs:
            st = Store(a.dataset)
            row = build_row(r, st)
            tf.write(json.dumps({"case_id": r["case_id"], "tool_calls": st.calls}) + "\n")
            for k in COLS:
                if k.endswith("_json"):
                    row[k] = json.dumps(row[k], ensure_ascii=False, separators=(",", ":"))
            w.writerow(row)
    print(f"wrote {len(reqs)} rows to {a.out}")


if __name__ == "__main__":
    main()
