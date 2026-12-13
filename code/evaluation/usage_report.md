# Token usage and cost report

Run: 500 requests, `python3 code/main.py` with model mode `cache` (the run that produced this `output.csv`).

| Provider | Model | API calls | Cached answers reused | Input tokens | Output tokens | Est. cost |
|---|---|---|---|---|---|---|
| Anthropic | orvix/claude-haiku-5.5 | 0 | 739 | 0 | 0 | $0.00 |

- Total API calls: 0. Total tokens: 0.
- Estimated cost of this run: $0.00 (list prices; cached answers cost nothing).

- No price is known for orvix/claude-haiku-5.5, so its cost shows as $0.00. The real charge is in the provider's dashboard; set CAMPAIGN_PRICE_IN and CAMPAIGN_PRICE_OUT ($ per million tokens) to estimate it here.

Model answers are saved in `code/cache/llm/`. Rerunning with `--llm cache` reuses them and makes no calls, so the same `output.csv` comes back without an API key.

The coding assistant used to develop the solution is separate and is not part of this run; its work is recorded in `log.txt` and the agent traces in the transcript upload.
