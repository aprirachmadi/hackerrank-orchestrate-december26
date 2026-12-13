#!/usr/bin/env python3
"""Compare the agent's answers on the 37 sample requests with dataset/sample_output.csv.

   python3 code/evaluation/sample_check.py [-v] [case_id ...]

Runs the agent on dataset/sample_marketing_requests.csv in memory (nothing is written) and
reports, per field, how many sample cases match. -v prints the differences.
"""
import csv, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(HERE, ".."))
from campaign_agent.data import Store, load_requests  # noqa: E402
from campaign_agent.planner import build_row  # noqa: E402

DS = os.path.join(ROOT, "dataset")


def alloc_key(a):
    return sorted((x["ad_variant_id"], x["scope"]["scope_id"], x["allocation_usd"]) for x in a)


def metric_key(m):
    return sorted((x["ad_variant_id"], x["scope"]["scope_id"], x["primary"]["value"], x["primary"]["status"],
                   x["secondary"]["value"], x["secondary"]["status"], x["secondary"]["meets_limit"]) for x in m)


def main():
    verbose = "-v" in sys.argv
    only = {a for a in sys.argv[1:] if a.startswith("case_")}
    reqs = load_requests(os.path.join(DS, "sample_marketing_requests.csv"))
    gold = {r["case_id"]: r for r in csv.DictReader(open(os.path.join(DS, "sample_output.csv"), encoding="utf-8"))}
    checks = {
        "allocations": lambda o, g: alloc_key(o["allocations_json"]) == alloc_key(g["allocations_json"]),
        "unallocated": lambda o, g: float(o["unallocated_budget_usd"]) == float(g["unallocated_budget_usd"]),
        "metric rows": lambda o, g: metric_key(o["decision_metrics_json"]) == metric_key(g["decision_metrics_json"]),
        "comparison types": lambda o, g: sorted(c["status"] for c in o["comparisons_json"]) == sorted(c["status"] for c in g["comparisons_json"]),
        "creative count": lambda o, g: len(o["creative_recommendations_json"]) == len(g["creative_recommendations_json"]),
        "evidence id sets": lambda o, g: {r["source_id"] for r in o["evidence_refs_json"]} == {r["source_id"] for r in g["evidence_refs_json"]},
    }
    score = {k: 0 for k in checks}
    n = 0
    for r in reqs:
        cid = r["case_id"]
        if only and cid not in only:
            continue
        n += 1
        o = build_row(r, Store(DS))
        g = {k: (json.loads(v) if k.endswith("_json") else v) for k, v in gold[cid].items()}
        for k, f in checks.items():
            ok = f(o, g)
            score[k] += ok
            if not ok and verbose:
                print(f"--- {cid} {k}")
                if k.startswith("evidence"):
                    oi = [x["source_id"] for x in o["evidence_refs_json"]]
                    gi = [x["source_id"] for x in g["evidence_refs_json"]]
                    print("  missing:", [x for x in gi if x not in oi])
                    print("  extra:  ", [x for x in oi if x not in gi])
                    if k.endswith("order"):
                        print("  ours: ", oi)
                        print("  gold: ", gi)
                elif k == "allocations":
                    print("  ours:", alloc_key(o["allocations_json"]))
                    print("  gold:", alloc_key(g["allocations_json"]))
                elif k == "metric rows":
                    a, b = metric_key(o["decision_metrics_json"]), metric_key(g["decision_metrics_json"])
                    print("  only ours:", [x for x in a if x not in b])
                    print("  only gold:", [x for x in b if x not in a])
    for k, v in score.items():
        print(f"{k:18s} {v}/{n}")


if __name__ == "__main__":
    main()
