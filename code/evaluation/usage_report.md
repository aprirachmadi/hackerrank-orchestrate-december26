# Token usage and cost report

Run: full dataset, 500 requests, `python3 code/main.py` (the run that produced the submitted `output.csv`).

| Provider | Model | Model calls | Input tokens | Output tokens |
|---|---|---|---|---|
| none | none | 0 | 0 | 0 |

- Total tokens: 0. Average tokens per request: 0.
- Estimated total cost: $0.00. Estimated cost per request: $0.00.
- Wall-clock time: about one second for all 500 requests on a laptop-class CPU.

The submitted agent is fully deterministic: retrieval tools, metric calculation, allocation, family rules and the
written fields are all produced by code, so there are no model calls and the run is exactly reproducible. The
coding assistant used to develop the solution is separate and is not part of this run; its work is recorded in
`log.txt` and the agent traces in the transcript upload.
