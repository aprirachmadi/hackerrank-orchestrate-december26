"""Turns a test run's results into GitHub annotations, so they can be read from the check run.

Used only by .github/workflows/llm-3case-test.yml. Reads output_test.csv, the run's printed log and the
evaluator's report; prints `::notice` lines. Never reads or prints any key.
"""
import csv, os, re, sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def note(title, text):
    text = text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    print(f"::notice title={title}::{text[:6000]}")


def main():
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
