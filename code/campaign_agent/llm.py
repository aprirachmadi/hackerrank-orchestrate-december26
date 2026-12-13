"""Optional Claude calls (media check, media description, writer), with an on-disk cache and usage counts.

Modes (set by code/main.py --llm, or the CAMPAIGN_LLM environment variable):
  auto   default. Calls the API only when credentials are present (ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN
         in the environment) and the `anthropic` package is installed. Otherwise behaves exactly like `off`.
  on     same as auto, but also trusts other credential sources the SDK reads (for example `ant auth login`).
  cache  never calls the API; reuses answers already saved in code/cache/llm/. Reproduces an LLM run with no key.
  off    no model at all: the deterministic agent (the original behaviour).

Two providers:
  anthropic          default. Uses the `anthropic` SDK; the SDK reads the key from the environment.
  OpenAI-compatible  used when CAMPAIGN_BASE_URL is set (for example a gateway such as https://api.orvix.id/v1).
                     Sends POST {CAMPAIGN_BASE_URL}/chat/completions with the key from CAMPAIGN_API_KEY as a
                     Bearer token, using only the standard library. CAMPAIGN_MODEL must name the gateway's model.

The key only ever travels in the request header. This module never prints, logs or stores it.
"""
import hashlib, json, os, re, threading, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.environ.get("CAMPAIGN_CACHE_DIR") or os.path.join(HERE, "..", "cache", "llm")
PROMPT_VERSION = "v2"  # bump when a prompt or schema changes, so old cached answers are not reused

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


def base_url():
    return (os.environ.get("CAMPAIGN_BASE_URL") or "").rstrip("/")


def provider():
    return "openai" if base_url() else "anthropic"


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
    if provider() == "openai":
        if not os.environ.get("CAMPAIGN_API_KEY"):
            if not _state["warned"]:
                _state["warned"] = True
                print("note: CAMPAIGN_BASE_URL is set but CAMPAIGN_API_KEY is empty; running without a model")
            return "off"
        return "api"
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
        cap = int(os.environ.get("CAMPAIGN_MAX_FAILURES", "0") or 0)
        if cap and not _state.get("refused") and sum(x["failures"] for x in USAGE.values()) >= cap:
            _state["refused"] = True  # too many failed calls: stop spending, the code's answers fill the rest
            print(f"error: {cap} model calls failed, so no more calls are made in this run (CAMPAIGN_MAX_FAILURES)")


_pace = {"next": 0.0}


def _wait_turn():
    """At most CAMPAIGN_RPM request starts per minute across threads (unset = no limit)."""
    rpm = float(os.environ.get("CAMPAIGN_RPM", "0") or 0)
    if rpm <= 0:
        return
    with _lock:
        now = time.monotonic()
        start = max(now, _pace["next"])
        _pace["next"] = start + 60.0 / rpm
    if start > now:
        time.sleep(start - now)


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
    if _state.get("refused"):
        _count(md, failures=1)
        return None
    if provider() == "openai":
        result, used = _openai_call(kind, md, system, content, schema, max_tokens)
        if result is None:
            return None
        _save(path, kind, used, payload, result)
        return result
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
    _save(path, kind, getattr(resp, "model", md), payload, result)
    return result


def _save(path, kind, used_model, payload, result):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + f".{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"kind": kind, "model": used_model, "payload": payload, "result": result},
                  f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


IMAGE_BUDGET = int(os.environ.get("CAMPAIGN_IMAGE_BUDGET", "600000"))  # base64 chars of images per gateway call


def _thin(content):
    """Drop evenly spaced video frames (with their label line) until the images fit IMAGE_BUDGET. Some gateways
    estimate a prompt's size from its raw characters and refuse large ones before the model sees them."""
    imgs = [i for i, b in enumerate(content) if b.get("type") == "image"]
    total = sum(len(content[i]["source"]["data"]) for i in imgs)
    if total <= IMAGE_BUDGET or len(imgs) < 2:
        return content
    keep_n = max(1, int(len(imgs) * IMAGE_BUDGET / total))
    keep = {imgs[round(k * (len(imgs) - 1) / max(1, keep_n - 1))] for k in range(keep_n)} if keep_n > 1 else {imgs[0]}
    out = []
    for i, b in enumerate(content):
        if b.get("type") == "image" and i not in keep:
            if out and out[-1].get("type") == "text" and out[-1]["text"].startswith("Frame at"):
                out.pop()
            continue
        out.append(b)
    return out


def _to_openai(content):
    """Anthropic-style content blocks -> OpenAI chat content parts (images become data URLs)."""
    parts = []
    for b in _thin(content):
        if b.get("type") == "text":
            parts.append({"type": "text", "text": b["text"]})
        elif b.get("type") == "image":
            src = b["source"]
            parts.append({"type": "image_url",
                          "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}})
    return parts


def parse_json(text, schema):
    """The first JSON object in a reply (tolerates code fences and stray words); None unless it has the
    schema's required keys."""
    if not text:
        return None
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    obj = None
    try:
        obj = json.loads(t)
    except ValueError:
        i, j = t.find("{"), t.rfind("}")
        if i >= 0 and j > i:
            try:
                obj = json.loads(t[i:j + 1])
            except ValueError:
                obj = None
    if not isinstance(obj, dict):
        return None
    if any(k not in obj for k in schema.get("required", [])):
        return None
    return obj


def _openai_call(kind, md, system, content, schema, max_tokens):
    """One call to an OpenAI-compatible /chat/completions endpoint. Returns (result, model) or (None, None)."""
    sys_text = (system + "\n\nReply with one JSON object and nothing else (no code fences). It must match this "
                "JSON schema:\n" + json.dumps(schema))
    body = {"model": md, "max_tokens": max_tokens, "temperature": 0,
            "messages": [{"role": "system", "content": sys_text}, {"role": "user", "content": _to_openai(content)}]}
    data = json.dumps(body).encode("utf-8")
    url = base_url() + "/chat/completions"
    reply = None
    for attempt in range(6):
        _wait_turn()
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "campaign-agent/1.0",
            "Authorization": "Bearer " + os.environ.get("CAMPAIGN_API_KEY", "")})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                reply = json.loads(r.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                err = json.loads(raw)
                msg = (err.get("error") or {}).get("message", "") if isinstance(err.get("error"), dict) else str(err)[:300]
            except ValueError:  # not JSON (for example a firewall page): show a short plain-text excerpt
                msg = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw)).strip()[:200]
            key = os.environ.get("CAMPAIGN_API_KEY", "")
            if key and key in msg:
                msg = msg.replace(key, "[key]")
            if e.code in (429, 500, 502, 503, 504, 529) and attempt < 5:
                time.sleep(min(60, 2 ** attempt * 2))
                continue
            if e.code in (401, 403):
                print(f"error: the gateway refused the request (HTTP {e.code}). Check CAMPAIGN_API_KEY. {msg}")
                _state["refused"] = True  # every later call would be refused too: stop calling
            elif e.code == 404:
                print(f"error: HTTP 404 from the gateway. Check CAMPAIGN_BASE_URL and CAMPAIGN_MODEL ({md!r}). {msg}")
            else:
                print(f"warning: gateway error {e.code} ({kind}): {msg}")
            _count(md, failures=1)
            return None, None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt < 5:
                time.sleep(min(60, 2 ** attempt * 2))
                continue
            print(f"warning: network error ({kind}): {type(e).__name__}; using the code's own answer for this item")
            _count(md, failures=1)
            return None, None
    u = reply.get("usage") or {}
    _count(md, calls=1, input=u.get("prompt_tokens", 0), output=u.get("completion_tokens", 0))
    choice = (reply.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    text = msg.get("content")
    if isinstance(text, list):
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    if choice.get("finish_reason") == "length":
        print(f"warning: the reply was cut off at max_tokens ({kind})")
        _count(md, failures=1)
        return None, None
    result = parse_json(text, schema)
    if result is None:
        print(f"warning: the reply was not the JSON asked for ({kind}); using the code's own answer for this item")
        _count(md, failures=1)
        return None, None
    return result, reply.get("model", md)


def _price(m):
    """$ per million tokens (input, output): CAMPAIGN_PRICE_IN / CAMPAIGN_PRICE_OUT override the table."""
    pin, pout = PRICES.get(m, (None, None))
    try:
        pin = float(os.environ["CAMPAIGN_PRICE_IN"])
        pout = float(os.environ["CAMPAIGN_PRICE_OUT"])
    except (KeyError, ValueError):
        pass
    return (pin or 0.0, pout or 0.0) if pin is not None else (0.0, 0.0)


def priced(m):
    return m in PRICES or ("CAMPAIGN_PRICE_IN" in os.environ and "CAMPAIGN_PRICE_OUT" in os.environ)


def usage_report(run_desc):
    """Markdown for code/evaluation/usage_report.md. Deterministic: no clock times."""
    lines = ["# Token usage and cost report", "", f"Run: {run_desc}", "",
             "| Provider | Model | API calls | Cached answers reused | Input tokens | Output tokens | Est. cost |",
             "|---|---|---|---|---|---|---|"]
    total_cost = total_calls = total_in = total_out = 0
    for m in sorted(USAGE):
        u = USAGE[m]
        pin, pout = _price(m)
        inp = u["input"] + u["cache_write"] * 1.25 + u["cache_read"] * 0.1
        cost = (inp * pin + u["output"] * pout) / 1e6
        total_cost += cost
        total_calls += u["calls"]
        total_in += u["input"] + u["cache_read"] + u["cache_write"]
        total_out += u["output"]
        prov = "Anthropic" if provider() == "anthropic" else "OpenAI-compatible gateway"
        lines.append(f"| {prov} | {m} | {u['calls']} | {u['cache_hits']} | {u['input'] + u['cache_read'] + u['cache_write']} "
                     f"| {u['output']} | ${cost:.2f} |")
    if not USAGE:
        lines.append("| none | none | 0 | 0 | 0 | 0 | $0.00 |")
    lines += ["", f"- Total API calls: {total_calls}. Total tokens: {total_in + total_out}.",
              f"- Estimated cost of this run: ${total_cost:.2f} (list prices; cached answers cost nothing).", ""]
    unpriced = [m for m in USAGE if not priced(m)]
    if unpriced:
        lines += [f"- No price is known for {', '.join(sorted(unpriced))}, so its cost shows as $0.00. The real charge "
                  "is in the provider's dashboard; set CAMPAIGN_PRICE_IN and CAMPAIGN_PRICE_OUT ($ per million tokens) "
                  "to estimate it here.", ""]
    if not USAGE:
        lines += ["This run used no model: retrieval, metrics, allocation, family rules and the written fields are all "
                  "produced by code, so the output is exactly reproducible.", ""]
    else:
        lines += ["Model answers are saved in `code/cache/llm/`. Rerunning with `--llm cache` reuses them and makes "
                  "no calls, so the same `output.csv` comes back without an API key.", ""]
    lines += ["The coding assistant used to develop the solution is separate and is not part of this run; its work is "
              "recorded in `log.txt` and the agent traces in the transcript upload.", ""]
    return "\n".join(lines)
