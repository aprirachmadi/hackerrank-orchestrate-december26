"""Optional Claude calls (media check, media description, writer), with an on-disk cache and usage counts.

Modes (set by code/main.py --llm, or the CAMPAIGN_LLM environment variable):
  auto   default. Calls the API only when credentials are present (ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN
         in the environment) and the `anthropic` package is installed. Otherwise behaves exactly like `off`.
  on     same as auto, but also trusts other credential sources the SDK reads (for example `ant auth login`).
  cache  never calls the API; reuses answers already saved in code/cache/llm/. Reproduces an LLM run with no key.
  off    no model at all: the deterministic agent (the original behaviour).

The key is read by the SDK from the environment only. This module never reads, prints or stores it.
"""
import hashlib, json, os, threading

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.environ.get("CAMPAIGN_CACHE_DIR") or os.path.join(HERE, "..", "cache", "llm")
PROMPT_VERSION = "v1"  # bump when a prompt or schema changes, so old cached answers are not reused

# $ per million tokens (input, output). Used only for the usage report.
PRICES = {
    "claude-fable-5-2": (8.0, 40.0), "claude-fable-5-1": (10.0, 50.0), "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0), "claude-opus-4-8": (5.0, 25.0), "claude-opus-4-7": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0), "claude-sonnet-5": (2.0, 10.0), "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-5-5": (0.10, 0.50), "claude-haiku-4-5": (1.0, 5.0),
}
# models that accept the server-side refusal fallback with the "default" routing
FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}

_state = {"mode": None, "client": None, "warned": False}
_lock = threading.Lock()
USAGE = {}  # model -> {"calls", "input", "output", "cache_read", "cache_write", "cache_hits", "failures"}


def model():
    return os.environ.get("CAMPAIGN_MODEL", "claude-opus-5-5")


def vision_model():
    return os.environ.get("CAMPAIGN_VISION_MODEL") or model()


def set_mode(mode):
    _state["mode"] = mode
    _state["client"] = None


def _have_sdk():
    try:
        import anthropic  # noqa: F401
        return True
    except ImportError:
        return False


def mode():
    """The effective mode: 'api', 'cache' or 'off'."""
    m = _state["mode"] or os.environ.get("CAMPAIGN_LLM", "auto")
    if m == "off":
        return "off"
    if m == "cache":
        return "cache"
    has_env_key = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
    if m == "auto" and not has_env_key:
        return "off"
    if not _have_sdk():
        if not _state["warned"]:
            _state["warned"] = True
            print("note: the `anthropic` package is not installed (pip install anthropic); running without a model")
        return "off"
    return "api"


def enabled():
    return mode() != "off"


def _client():
    if _state["client"] is None:
        import anthropic
        _state["client"] = anthropic.Anthropic(max_retries=4, timeout=300)
    return _state["client"]


def _key(kind, payload):
    blob = json.dumps({"v": PROMPT_VERSION, "kind": kind, "payload": payload}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _cache_path(kind, key):
    return os.path.join(CACHE_DIR, kind, key[:2], key + ".json")


def _count(m, **kw):
    with _lock:
        u = USAGE.setdefault(m, {"calls": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0,
                                 "cache_hits": 0, "failures": 0})
        for k, v in kw.items():
            u[k] += v or 0


def call_json(kind, payload, system, content, schema, use_model=None, max_tokens=16000):
    """One structured call. `payload` is the cache identity (plain JSON, no image bytes: pass file hashes).
    Returns the parsed JSON object, or None when the model is off, refuses, or the call fails."""
    md = use_model or model()
    if mode() == "off":
        return None
    key = _key(kind, payload)
    path = _cache_path(kind, key)
    if os.path.exists(path) and os.environ.get("CAMPAIGN_REFRESH") != "1":
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
        _count(rec.get("model", md), cache_hits=1)
        return rec["result"]
    if mode() != "api":
        return None
    import anthropic
    args = dict(model=md, max_tokens=max_tokens, system=system,
                messages=[{"role": "user", "content": content}],
                output_config={"format": {"type": "json_schema", "schema": schema}})
    effort = os.environ.get("CAMPAIGN_EFFORT")
    if effort:
        args["output_config"]["effort"] = effort
    try:
        if md in FALLBACK_MODELS and os.environ.get("CAMPAIGN_FALLBACKS", "1") != "0":
            resp = _client().beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **args)
        else:
            resp = _client().messages.create(**args)
    except anthropic.AuthenticationError:
        print("error: the API key was rejected. Check ANTHROPIC_API_KEY in your terminal.")
        _count(md, failures=1)
        return None
    except anthropic.NotFoundError:
        print(f"error: model {md!r} was not found. Check CAMPAIGN_MODEL.")
        _count(md, failures=1)
        return None
    except anthropic.RateLimitError:
        print(f"warning: still rate limited after retries ({kind}); using the code's own answer for this item")
        _count(md, failures=1)
        return None
    except anthropic.APIStatusError as e:
        print(f"warning: API error {e.status_code} ({kind}): {e.message}")
        _count(md, failures=1)
        return None
    except anthropic.APIConnectionError:
        print(f"warning: network error ({kind}); using the code's own answer for this item")
        _count(md, failures=1)
        return None
    u = resp.usage
    _count(md, calls=1, input=u.input_tokens, output=u.output_tokens,
           cache_read=getattr(u, "cache_read_input_tokens", 0), cache_write=getattr(u, "cache_creation_input_tokens", 0))
    if resp.stop_reason in ("refusal", "max_tokens"):
        _count(md, failures=1)
        return None
    text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), None)
    try:
        result = json.loads(text)
    except (TypeError, ValueError):
        _count(md, failures=1)
        return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + f".{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"kind": kind, "model": getattr(resp, "model", md), "payload": payload, "result": result},
                  f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)
    return result


def usage_report(run_desc):
    """Markdown for code/evaluation/usage_report.md. Deterministic: no clock times."""
    lines = ["# Token usage and cost report", "", f"Run: {run_desc}", "",
             "| Provider | Model | API calls | Cached answers reused | Input tokens | Output tokens | Est. cost |",
             "|---|---|---|---|---|---|---|"]
    total_cost = total_calls = total_in = total_out = 0
    for m in sorted(USAGE):
        u = USAGE[m]
        pin, pout = PRICES.get(m, (0.0, 0.0))
        inp = u["input"] + u["cache_write"] * 1.25 + u["cache_read"] * 0.1
        cost = (inp * pin + u["output"] * pout) / 1e6
        total_cost += cost
        total_calls += u["calls"]
        total_in += u["input"] + u["cache_read"] + u["cache_write"]
        total_out += u["output"]
        lines.append(f"| Anthropic | {m} | {u['calls']} | {u['cache_hits']} | {u['input'] + u['cache_read'] + u['cache_write']} "
                     f"| {u['output']} | ${cost:.2f} |")
    if not USAGE:
        lines.append("| none | none | 0 | 0 | 0 | 0 | $0.00 |")
    lines += ["", f"- Total API calls: {total_calls}. Total tokens: {total_in + total_out}.",
              f"- Estimated cost of this run: ${total_cost:.2f} (list prices; cached answers cost nothing).", ""]
    if not USAGE:
        lines += ["This run used no model: retrieval, metrics, allocation, family rules and the written fields are all "
                  "produced by code, so the output is exactly reproducible.", ""]
    else:
        lines += ["Model answers are saved in `code/cache/llm/`. Rerunning with `--llm cache` reuses them and makes "
                  "no calls, so the same `output.csv` comes back without an API key.", ""]
    lines += ["The coding assistant used to develop the solution is separate and is not part of this run; its work is "
              "recorded in `log.txt` and the agent traces in the transcript upload.", ""]
    return "\n".join(lines)
