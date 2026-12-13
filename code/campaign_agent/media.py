"""Step 3: look at the creative that actually ran (optional; needs a vision-capable Claude model).

- played_window(): the part of a video a delivery played, from video_segment_metrics (no model).
- frames(): JPEG frames inside that window (ffmpeg), or the still image(s) of the ad.
- check(): asks the model whether those frames, the copy and the CTA meet a signed creative requirement.
- describe(): asks the model for the on-screen text and visual details of an ad (used by the writer).
- gate(): runs check() for every eligible candidate whose active limit carries a creative requirement and
  blocks the candidates whose served creative fails it. Without a model it does nothing.
All answers are cached by llm.call_json, keyed by the file hashes, the window and the requirement text.
"""
import base64, hashlib, os, re, shutil, subprocess, tempfile

from . import llm

CREATIVE = re.compile(r"\b(show|shows|visible|footage|image|artwork|art\b|caption|frame|still|video|played|view|"
                      r"title|opening|first second|crop|logo|label|on-screen|hero|close-up|profile|render|cover|"
                      r"address|text-only|carousel|slide|card|screen|wrapper|color|colour|silver|dark|white|black)",
                      re.I)
PLACEMENT_WHY = "does not use the creative the placement approval requires"
MAX_FRAMES = 24
FRAME_WIDTH = 480
MEDIA_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp", "gif": "image/gif"}

SYSTEM_CHECK = (
    "You review served ad creatives for a marketing team. You get frames from the part of a video that actually "
    "played (with their timestamps in the original file), or the still image(s), plus the ad copy and CTA, and a "
    "signed placement note. Decide only whether the served creative meets what the note says the creative must or "
    "must not show. Ignore budget, dates and booking terms in the note. Judge by the pixels, not the file name. "
    "Answer pass only if the required content is clearly visible in what played; fail if it is clearly missing, "
    "outside the played window, or something the note forbids is visible; unclear if you cannot tell. "
    "A 'caption' in the note means text burned into the frames, not the ad copy given below it. When the note asks "
    "for one kind of footage and rules out another (for example front-facing versus side profile), decide which kind "
    "the played frames mainly show, and fail if it is the ruled-out kind or the required caption is not on screen. "
    "Evidence must be one short sentence quoting on-screen text or describing the exact visual detail, and the "
    "timestamp (mm:ss.s) where it shows, or an empty string for a still image.")

SYSTEM_NAMED = (
    "You review served ad creatives for a marketing team. A placement approval names the creative package the "
    "shipped ad must use. You get the still image(s) or video frames, the ad copy, the CTA and the media file name. "
    "Decide whether this served ad is that named creative package. Use the visuals, the ad copy and the file name "
    "together: a creative package is often identified by its theme and file name, and its explanation may live in "
    "the ad copy rather than on the image. Answer pass if this ad is clearly the named package, fail if it is clearly "
    "a different package or theme, unclear if you cannot tell. Evidence is one short sentence naming what decided it.")

SYSTEM_DESCRIBE = (
    "You describe a served ad creative for a marketing team: transcribe the on-screen text exactly (including small "
    "print and prices) and list the concrete visual details (product, colours, people, framing, UI elements). "
    "For video frames, say at which timestamp each item appears. Be factual and brief.")

CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "fail", "unclear"]},
        "evidence": {"type": "string"},
        "timestamp": {"type": "string"},
    },
    "required": ["verdict", "evidence", "timestamp"],
    "additionalProperties": False,
}
DESCRIBE_SCHEMA = {
    "type": "object",
    "properties": {
        "on_screen_text": {"type": "array", "items": {"type": "string"}},
        "visual_details": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": ["on_screen_text", "visual_details", "summary"],
    "additionalProperties": False,
}


def ts(ms):
    s = ms / 1000.0
    return f"{int(s // 60):02d}:{s % 60:04.1f}"


def played_window(store, delivery_ids, as_of):
    """[start_ms, end_ms] that the deliveries played, from their segment rows; None for stills or no rows."""
    segs = [s for s in store.get_video_segments(list(delivery_ids)) if s["reported_on"] <= as_of]
    if not segs:
        return None
    return [min(s["segment_start_ms"] for s in segs), max(s["segment_end_ms"] for s in segs)]


def media_paths(store, ad):
    out = []
    for p in (ad.get("media_path") or "").split("\n"):
        p = p.strip()
        if p:
            full = os.path.join(store.root, p)
            if os.path.exists(full):
                out.append((p, full))
    return out


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def _video_frames(full, window):
    """[(t_seconds, jpeg_bytes)] sampled inside the window (whole file when window is None)."""
    if not shutil.which("ffmpeg"):
        return []
    if window:
        start, end = window[0] / 1000.0, window[1] / 1000.0
    else:
        start, end = 0.0, _duration(full)
    length = max(end - start, 0.1)
    step = max(0.5, length / MAX_FRAMES)
    times, t = [], start + 0.05
    while t < end and len(times) < MAX_FRAMES:
        times.append(round(t, 2))
        t += step
    out = []
    with tempfile.TemporaryDirectory() as d:
        for i, t in enumerate(times):
            fp = os.path.join(d, f"f{i:03d}.jpg")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", full, "-frames:v", "1",
                            "-vf", f"scale={FRAME_WIDTH}:-2", "-q:v", "3", "-y", fp], check=False)
            if os.path.exists(fp):
                with open(fp, "rb") as f:
                    out.append((t, f.read()))
    return out


def _duration(full):
    if not shutil.which("ffprobe"):
        return 60.0
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", full],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 60.0


def _content(store, ad, window):
    """Message content blocks for the ad's creative, and an identity for the cache (hashes, not bytes)."""
    blocks, ident = [], []
    paths = media_paths(store, ad)
    for rel, full in paths:
        ext = rel.rsplit(".", 1)[-1].lower()
        ident.append({"file": rel, "md5": _md5(full)})
        if ext in ("mp4", "mov", "webm", "m4v"):
            fr = _video_frames(full, window)
            ident[-1]["frames"] = [t for t, _ in fr]
            ident[-1]["window"] = window
            if not fr:
                blocks.append({"type": "text", "text": f"(video {rel}: frames could not be extracted)"})
            for t, data in fr:
                blocks.append({"type": "text", "text": f"Frame at {ts(t * 1000)} of the original video:"})
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                           "data": base64.standard_b64encode(data).decode()}})
        elif ext in MEDIA_TYPES:
            with open(full, "rb") as f:
                data = f.read()
            label = "Carousel slide" if len(paths) > 1 else "Still image"
            blocks.append({"type": "text", "text": f"{label} ({rel.split('/')[-1]}):"})
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": MEDIA_TYPES[ext],
                                                       "data": base64.standard_b64encode(data).decode()}})
    if not paths:
        blocks.append({"type": "text", "text": "This ad has no image or video: it is a text-only unit."})
    copy = f"Ad copy: {ad.get('ad_copy') or '(none)'}\nCTA: {ad.get('cta') or '(none)'}"
    return blocks, ident, copy


def check(store, ad, window, requirement, named=False):
    """{'verdict','evidence','timestamp'} or None when no model is available. `named`: the requirement is the
    name of a creative package (from the question), not a description of what must be on screen."""
    if not llm.enabled():
        return None
    blocks, ident, copy = _content(store, ad, window)
    if any("frames" in i and not i["frames"] for i in ident):
        return None  # a video with no frames: nothing to judge
    played = (f"The frames cover {ts(window[0])}–{ts(window[1])}, the part that played in this placement."
              if window else "")
    if named:
        files = ", ".join(i["file"].split("/")[-1] for i in ident) or "(none)"
        blocks.append({"type": "text", "text": f"{copy}\nMedia file: {files}\n{played}\n\nPlacement approval requires "
                                               f"the shipped creative to use: {requirement}\n\nIs this ad that creative?"})
        system, kind = SYSTEM_NAMED, "media_named"
    else:
        blocks.append({"type": "text", "text": f"{copy}\n{played}\n\nSigned placement note:\n{requirement}\n\n"
                                               "Does the served creative meet the note's creative requirement?"})
        system, kind = SYSTEM_CHECK, "media_check"
    payload = {"media": ident, "copy": copy, "requirement": requirement}
    return llm.call_json(kind, payload, system, blocks, CHECK_SCHEMA, use_model=llm.vision_model(), max_tokens=4000)


def describe(store, ad, window=None):
    if not llm.enabled():
        return None
    blocks, ident, copy = _content(store, ad, window)
    if any("frames" in i and not i["frames"] for i in ident):
        return None
    blocks.append({"type": "text", "text": f"{copy}\n\nDescribe this creative."})
    payload = {"media": ident, "copy": copy}
    return llm.call_json("media_describe", payload, SYSTEM_DESCRIBE, blocks, DESCRIBE_SCHEMA,
                         use_model=llm.vision_model(), max_tokens=4000)


COMPARE_SCHEMA = {"type": "object", "properties": {"choice": {"type": "string"}, "evidence": {"type": "string"},
                                                    "timestamp": {"type": "string"}},
                  "required": ["choice", "evidence", "timestamp"], "additionalProperties": False}

SYSTEM_COMPARE = (
    "You compare served ad creatives for a marketing team. Each ad below is shown by frames from the part of its "
    "video that actually played (timestamps in the original file) or by its still image(s). A signed placement note "
    "says what the creative must or must not show. Pick the one ad whose played creative best meets the note, "
    "comparing the ads with each other: a 'caption' means text burned into the frames, not the ad copy. Answer "
    "choice with that ad's ID, or 'none' only if no ad comes close. Evidence is one short sentence on the visual "
    "detail that decides it, with its timestamp (mm:ss.s), or an empty string for a still image.")


def compare(store, ads, cands, requirement, windows):
    """Side by side: which candidate best meets the requirement. {'choice','evidence','timestamp'} or None."""
    blocks, ident = [], []
    for c in cands:
        win = windows.get(c["ad_id"])
        b, i, copy = _content(store, ads[c["ad_id"]], win)
        if any("frames" in x and not x["frames"] for x in i):
            return None
        blocks.append({"type": "text", "text": f"Ad {c['ad_id']}" + (f" (played {ts(win[0])}–{ts(win[1])})" if win else "")
                                               + f":\n{copy}"})
        blocks += b
        ident.append({"ad": c["ad_id"], "media": i, "copy": copy})
    blocks.append({"type": "text", "text": f"Signed placement note:\n{requirement}\n\nWhich ad meets it?"})
    return llm.call_json("media_compare", {"ads": ident, "requirement": requirement}, SYSTEM_COMPARE, blocks,
                         COMPARE_SCHEMA, use_model=llm.vision_model(), max_tokens=4000)


def creative_requirement(c, cands):
    """The creative requirement that applies to a candidate: its own active limit when that limit talks about
    what the creative shows, else (a 'cross-check this unit' row) the requirement on another ad in the scope."""
    own = (c.get("limit") or {}).get("reason") or ""
    if own and CREATIVE.search(own) and not re.search(r"cross-check this unit", own, re.I):
        return own
    others = [o["limit"]["reason"] for o in cands if o is not c and o["scope_id"] == c["scope_id"] and o.get("limit")
              and CREATIVE.search(o["limit"]["reason"] or "") and not re.search(r"cross-check", o["limit"]["reason"], re.I)]
    if others:
        return others[0]
    return own if own and CREATIVE.search(own) else None


def gate(req, store, cands, requirement=None):
    """Check each eligible candidate's served creative. With a decisive verdict, a failing candidate gets
    fund_ok False (a passing one fund_ok True when `requirement` came from the question). Returns the results."""
    if not llm.enabled():
        return {}
    ads = store.get_ads(sorted({c["ad_id"] for c in cands if c["eligible"]}))
    results = {}
    for c in cands:
        if not c["eligible"] or c["ad_id"] not in ads:
            continue
        need = requirement or creative_requirement(c, cands)
        if not need:
            continue
        win = played_window(store, c["deliveries"], req["as_of"])
        r = check(store, ads[c["ad_id"]], win, need, named=bool(requirement))
        if r:
            results[(c["ad_id"], c["scope_id"])] = dict(r, requirement=need, window=win)
    if not any(r["verdict"] in ("pass", "fail") for r in results.values()):
        return results
    checked = [c for c in cands if (c["ad_id"], c["scope_id"]) in results]
    if (not requirement and len({c["ad_id"] for c in checked}) >= 2
            and all(results[(c["ad_id"], c["scope_id"])]["verdict"] == "fail" for c in checked)
            and len({results[(c["ad_id"], c["scope_id"])]["requirement"] for c in checked}) == 1):
        # every arm failed on its own: ask once with the arms side by side, which is steadier
        r = compare(store, ads, checked, results[(checked[0]["ad_id"], checked[0]["scope_id"])]["requirement"],
                    {c["ad_id"]: results[(c["ad_id"], c["scope_id"])]["window"] for c in checked})
        if r and r.get("choice") in {c["ad_id"] for c in checked}:
            for c in checked:
                if c["ad_id"] == r["choice"]:
                    results[(c["ad_id"], c["scope_id"])].update(verdict="pass", evidence=r["evidence"],
                                                                timestamp=r["timestamp"])
    for c in cands:
        r = results.get((c["ad_id"], c["scope_id"]))
        if not r:
            continue
        c["media"] = r
        if r["verdict"] == "fail":
            c["fund_ok"] = False
            c["why_not"] = "the creative that played does not meet the signed creative requirement"
        elif r["verdict"] == "pass" and requirement:
            if c.get("why_not") == PLACEMENT_WHY:  # undo the file-name guess, keep any other reason
                c["fund_ok"] = True
                c.pop("why_not", None)
    return results
