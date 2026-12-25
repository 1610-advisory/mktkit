#!/usr/bin/env python3
"""Score raw talking-head takes on the spoken word, before any edit.

Layer 1 measures the whisper word stream (pauses, fillers, restarts, slate
chatter, hook length, silence). Layer 2 asks a model to find the usable
windows of the take and grades the best one. Nothing in the input folder is
written. Exit 0 done, 2 bad input or no takes, 3 when --fail-on trips.

    python3 take_check.py PATH [PATH ...] --out-dir DIR [--report FILE.md]
"""

import argparse
import hashlib
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.2.0"
HERE = Path(__file__).resolve().parent
PROMPT_PATH = HERE.parent / "resources" / "judge-prompt.md"
EXAMPLE_CONFIG = HERE.parent / "resources" / "take-check.example.json"

# Default judge: Claude Code in print mode on Sonnet, no tools, no MCP
# servers, no user/project/local settings (so no hooks or CLAUDE.md), no
# saved session, a short system prompt in place of the coding-agent one.
# The prompt goes to stdin and the process runs in an empty temp dir.
CLAUDE_JUDGE = [
    "claude", "-p",
    "--model", "claude-sonnet-5-5",
    "--tools", "",
    "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
    "--setting-sources", "",
    "--disable-slash-commands",
    "--no-session-persistence",
    "--system-prompt", "You are a strict scoring judge. Reply with one JSON object and nothing else.",
]
# Alternative judge (pass with --judge-cmd or judge_cmd in the config).
GROK_JUDGE = [
    "pi", "-p", "--no-tools", "--no-mcp",
    "--model", "xai/grok-4.7", "--thinking", "low",
]

DEFAULTS = {
    "pause_s": 1.2,
    "restart_window_s": 6,
    "restart_min_n": 4,
    "restart_max_n": 6,
    "restart_adjacent_n": 3,
    "restart_stopwords": [
        "i", "you", "we", "it", "the", "a", "an", "to", "be", "is", "are",
        "of", "and", "so", "that", "this", "going", "gonna", "there",
        "there's", "what", "just", "it's", "we're", "you're",
    ],
    "restarts_per_min_max": 3,
    "setup_window_s": 8,
    "hook_max_s": 6,
    "min_speech_s": 4,
    "min_line_s": 1.5,
    "min_words": 4,
    "min_window_s": 8,
    "max_part_s": 240,
    "fillers_per_min_max": 4,
    "low_confidence_max": 0.15,
    "low_word_prob": 0.5,
    "longest_pause_s": 2.5,
    "no_speech_prob_min": 0.6,
    "fillers": ["um", "uh", "er", "ah", "hmm", "you know", "i mean"],
    "setup_cues": [
        "ready", "yep", "rolling", "all right", "alright", "okay", "ok",
        "go", "action", "are we good",
    ],
    "silence_phrases": ["thank you", "thanks for watching", "you"],
    "prefixes": ["ARoll-", "CB-"],
    "episode_keywords": ["Walkthrough", "Walk", "Progress", "Update", "Tour", "Episode", "Monthly"],
    "tip_keywords": ["Tip"],
    "default_kind": "tip",
    "judge_cmd": CLAUDE_JUDGE,
    "judge_timeout_s": 180,
    "jobs": 3,
}

JUDGE_RUNNER = None  # tests inject a fake judge here; production leaves this None

KINDS = ("tip", "episode", "line")
PROBLEM_TYPES = {
    "contradiction", "restart", "ramble", "filler",
    "dangling_end", "off_topic", "context_missing", "other",
}
USES = {"cut", "trim", "reshoot", "blooper", "voiceover"}
NO_WINDOW_USES = ("reshoot", "blooper", "voiceover")
VERDICTS = {"green", "yellow", "red"}
VERDICT_RANK = {"green": 0, "yellow": 1, "red": 2}
SENTENCE_END = (".", "?", "!", ";")
SPOKEN_END = (".", "?", "!")
MAX_WINDOWS = 3
WINDOW_SLACK_S = 0.5  # a snapped window may be this much under the minimum
TIME_SLACK_S = 5.0    # a judged time may miss the speech it was shown by this much
_SUFFIX = re.compile(r"-(?:Take\d+|BCam|PRIMARY|Phone|False-Start)$")
_VIDEO_EXTS = (".MP4", ".mp4", ".MOV", ".mov")
CACHE_DIRNAME = ".judge-cache"


class InputError(Exception):
    pass


def load_config(path):
    cfg = deepcopy(DEFAULTS)
    if not path:
        return cfg
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise InputError(f"config: {e}") from e
    if not isinstance(raw, dict):
        raise InputError("config must be a JSON object")
    block = raw["take_check"] if isinstance(raw.get("take_check"), dict) else raw
    unknown = [k for k in block if k not in DEFAULTS and not str(k).startswith("_")]
    for key in DEFAULTS:
        if key in block:
            cfg[key] = block[key]
    limit = cfg["max_part_s"]
    if type(limit) not in (int, float) or not math.isfinite(limit) or limit <= 0:
        raise InputError("max_part_s must be a positive number")
    cfg["_unknown"] = unknown
    return cfg


def config_hash(cfg):
    payload = {k: cfg[k] for k in DEFAULTS}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def token(word):
    word = str(word).strip().lower().replace("’", "'")
    return re.sub(r"^[^\w']+|[^\w']+$", "", word, flags=re.UNICODE)


def norm_phrase(text):
    text = str(text).lower().replace("’", "'")
    text = re.sub(r"[^\w\s']+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def r3(value):
    if value is None:
        return None
    return round(float(value), 3)


def iter_words(data):
    for seg in data.get("segments") or []:
        for word in seg.get("words") or []:
            if str(word.get("word", "")).strip():
                yield word


def take_text(data, words):
    joined = "".join(str(w.get("word", "")) for w in words).strip()
    top = str(data.get("text") or "").strip()
    return top or joined


def phrases(items):
    out = []
    for item in items:
        parts = tuple(p for p in (token(p) for p in str(item).split()) if p)
        if parts:
            out.append(parts)
    out.sort(key=len, reverse=True)
    return out


def match_phrases(words, norms, phrase_list, window=None):
    """Left-to-right non-overlapping phrase hits. window limits word start."""
    hits = []
    i = 0
    n = len(words)
    while i < n:
        if window is not None and float(words[i].get("start", 0)) >= window:
            break
        matched = None
        for phrase in phrase_list:
            k = len(phrase)
            if i + k <= n and tuple(norms[i:i + k]) == phrase:
                if window is None or float(words[i].get("start", 0)) < window:
                    matched = k
                    break
        if matched:
            hits.append((i, i + matched))
            i += matched
        else:
            i += 1
    return hits


def find_restarts(words, norms, cfg):
    """Repeated word runs that read as a restarted line.

    An n-gram of restart_min_n..restart_max_n words that comes back within
    restart_window_s counts. A shorter run (restart_adjacent_n words) counts
    only when the second copy follows the first with nothing between
    ("the reason we the reason we do this"). A run made only of stopwords
    never counts, so "it is going to be ... it is going to be" is speech.
    """
    window = float(cfg["restart_window_s"])
    lo = max(1, int(cfg["restart_min_n"]))
    hi = max(lo, int(cfg["restart_max_n"]))
    adjacent = int(cfg.get("restart_adjacent_n") or 0)
    stop = {token(w) for w in cfg["restart_stopwords"]}
    sizes = list(range(hi, lo - 1, -1))
    if 0 < adjacent < lo:
        sizes += list(range(lo - 1, adjacent - 1, -1))
    found = []
    covered = []
    n = len(words)
    for size in sizes:
        adjacent_only = size < lo
        grams = {}
        for i in range(n - size + 1):
            gram = tuple(norms[i:i + size])
            if not all(gram) or all(part in stop for part in gram):
                continue
            grams.setdefault(gram, []).append(i)
        for gram, idxs in grams.items():
            for a, b in zip(idxs, idxs[1:]):
                if b < a + size:
                    continue
                if adjacent_only and b != a + size:
                    continue
                if float(words[b]["start"]) - float(words[a]["start"]) > window:
                    continue
                if any(s0 <= a and a + size <= s1 and t0 <= b and b + size <= t1
                       for s0, s1, t0, t1 in covered):
                    continue
                covered.append((a, a + size, b, b + size))
                found.append({
                    "ngram": " ".join(gram),
                    "n": size,
                    "adjacent": b == a + size,
                    "first": {"start": r3(words[a]["start"]), "end": r3(words[a + size - 1]["end"])},
                    "second": {"start": r3(words[b]["start"]), "end": r3(words[b + size - 1]["end"])},
                })
    found.sort(key=lambda item: (item["first"]["start"], -item["n"]))
    return found


def sentences_of(words, pause_s=2.5):
    """Whisper can miss minutes of punctuation. A stop separates speech but is not a clean end."""
    out = []
    start = 0
    for i, word in enumerate(words):
        complete = str(word["word"]).rstrip().endswith(SENTENCE_END)
        if not complete and i + 1 < len(words):
            if float(words[i + 1]["start"]) - float(word["end"]) < pause_s:
                continue
        out.append({
            "text": "".join(str(words[j]["word"]) for j in range(start, i + 1)).strip(),
            "start": r3(words[start]["start"]), "end": r3(word["end"]), "complete": complete,
            "word_count": i - start + 1,
        })
        start = i + 1
    return out


def infer_kind(stem, span, silent, cfg):
    """line when a spoken take is shorter than min_window_s; else tip or episode
    by stem keyword (tokens split on - and _, tip_keywords checked first); else
    default_kind."""
    if not silent and span < float(cfg["min_window_s"]):
        return "line"
    tokens = {part.lower() for part in re.split(r"[-_\s]+", str(stem)) if part}
    if tokens & {str(k).lower() for k in cfg["tip_keywords"]}:
        return "tip"
    if tokens & {str(k).lower() for k in cfg["episode_keywords"]}:
        return "episode"
    kind = str(cfg["default_kind"])
    return kind if kind in ("tip", "episode") else "tip"


def level_of(flags):
    levels = {f["level"] for f in flags}
    if "red" in levels:
        return "red"
    if "yellow" in levels:
        return "yellow"
    return "green"


def measure(words, norms, cfg, kind, clean_in):
    """Soft metrics and yellow flags over one run of words (whole take or a window)."""
    speech_start = float(words[0]["start"])
    speech_end = float(words[-1]["end"])
    span = max(0.0, speech_end - speech_start)
    minutes = span / 60.0

    pauses = []
    for prev, nxt in zip(words, words[1:]):
        gap = float(nxt["start"]) - float(prev["end"])
        if gap > float(cfg["pause_s"]):
            pauses.append({"start": r3(prev["end"]), "end": r3(nxt["start"]), "duration_s": r3(gap)})
    longest = max((float(nxt["start"]) - float(prev["end"]) for prev, nxt in zip(words, words[1:])), default=0.0)
    longest = max(0.0, longest)

    filler_hits = [{
        "phrase": " ".join(norms[a:b]),
        "start": r3(words[a]["start"]),
        "end": r3(words[b - 1]["end"]),
    } for a, b in match_phrases(words, norms, phrases(cfg["fillers"]))]
    per_min = None if span <= 0 else len(filler_hits) / minutes

    repeats = []
    i = 1
    while i < len(norms):
        if norms[i] and norms[i] == norms[i - 1]:
            j = i
            while j < len(norms) and norms[j] == norms[i]:
                j += 1
            repeats.append({"word": norms[i], "start": r3(words[i - 1]["start"]), "end": r3(words[j - 1]["end"])})
            i = j
        else:
            i += 1

    restarts = find_restarts(words, norms, cfg)
    restart_rate = None if span <= 0 else len(restarts) / minutes

    hook = None
    for word in words:
        if str(word["word"]).rstrip().endswith(SENTENCE_END) and r3(word["end"]) > clean_in + 1e-6:
            hook = r3(word["end"]) - clean_in
            break
    if hook is None:
        hook = speech_end - clean_in
    ends = str(words[-1].get("word", "")).rstrip().endswith(SPOKEN_END)

    probs = [float(w["probability"]) for w in words if w.get("probability") is not None]
    low_cut = float(cfg["low_word_prob"])
    low_ratio = 0.0 if not probs else sum(1 for p in probs if p < low_cut) / len(probs)
    wpm = None if span <= 0 else len(words) / minutes

    flags = []
    if per_min is not None and per_min > float(cfg["fillers_per_min_max"]):
        flags.append({
            "code": "fillers_per_min", "level": "yellow",
            "reason": f"{per_min:.1f} fillers/min (max {cfg['fillers_per_min_max']})",
        })
    if low_ratio > float(cfg["low_confidence_max"]):
        flags.append({
            "code": "low_confidence", "level": "yellow",
            "reason": f"{low_ratio:.0%} of words below {low_cut} probability (max {float(cfg['low_confidence_max']):.0%})",
        })
    if longest > float(cfg["longest_pause_s"]):
        flags.append({
            "code": "long_pause", "level": "yellow",
            "reason": f"longest pause {longest:.1f}s (max {cfg['longest_pause_s']}s)",
        })
    if kind == "tip" and hook > float(cfg["hook_max_s"]):
        flags.append({
            "code": "long_hook", "level": "yellow",
            "reason": f"first sentence ends {hook:.1f}s after the in-point (max {cfg['hook_max_s']}s)",
        })
    if not ends:
        flags.append({"code": "no_sentence_end", "level": "yellow", "reason": "last word does not end a sentence"})
    if restarts and restart_rate is not None and restart_rate > float(cfg["restarts_per_min_max"]):
        flags.append({
            "code": "restart", "level": "yellow",
            "reason": (f"{len(restarts)} restart(s), {restart_rate:.1f}/min "
                       f"(max {cfg['restarts_per_min_max']}); first \"{restarts[0]['ngram']}\""),
        })
    return {
        "speech_start": speech_start, "speech_end": speech_end, "span": span,
        "pauses": pauses, "longest": longest, "filler_hits": filler_hits, "per_min": per_min,
        "repeats": repeats, "restarts": restarts, "restart_rate": restart_rate,
        "hook": hook, "ends": ends, "low_ratio": low_ratio, "wpm": wpm, "flags": flags,
    }


def analyze(data, cfg, video_duration=None, stem="", kind=None):
    words = list(iter_words(data))
    norms = [token(w.get("word", "")) for w in words]
    text = take_text(data, words)
    norm_text = norm_phrase(text)
    joined_norm = norm_phrase("".join(str(w.get("word", "")) for w in words))
    flags = []

    silent_reason = None
    phrases_set = {norm_phrase(p) for p in cfg["silence_phrases"]}
    if norm_text in phrases_set or joined_norm in phrases_set:
        silent_reason = f"known silence hallucination ({norm_text or joined_norm or 'empty'})"
    else:
        segs = data.get("segments") or []
        if segs and all(float(s.get("no_speech_prob", 0) or 0) > float(cfg["no_speech_prob_min"])
                       for s in segs):
            silent_reason = f"every segment no_speech_prob > {cfg['no_speech_prob_min']}"
        elif len(words) < int(cfg["min_words"]):
            silent_reason = f"fewer than {cfg['min_words']} words"
    silent = silent_reason is not None

    if not words:
        take_kind = kind or infer_kind(stem, 0.0, True, cfg)
        metrics = {
            "speech_start": None, "speech_end": None, "lead_silence_s": None,
            "tail_silence_s": r3(video_duration) if video_duration is not None else None,
            "speaking_span_s": 0.0, "word_count": 0, "wpm": None,
            "pauses": [], "longest_pause_s": 0.0,
            "fillers": {"count": 0, "per_min": None, "hits": []},
            "immediate_repeats": [], "restarts": [], "restarts_per_min": None, "setup_cues": [],
            "clean_in": None, "time_to_first_sentence_end": None,
            "ends_on_sentence": False, "low_confidence_ratio": 0.0,
            "silent": True, "silent_reason": silent_reason or "fewer than 4 words",
        }
        flags.append({"code": "silent", "level": "red", "reason": metrics["silent_reason"]})
        return {
            "metrics": metrics, "flags": flags, "sentences": [], "words": [], "norms": [],
            "text": text, "metrics_verdict": "red", "silent": True,
            "kind": take_kind, "kind_source": "flag" if kind else "inferred", "window_min_s": None,
        }

    speech_start = float(words[0]["start"])
    speech_end = float(words[-1]["end"])
    span = max(0.0, speech_end - speech_start)
    tail = None if video_duration is None else float(video_duration) - speech_end
    take_kind = kind or infer_kind(stem, span, silent, cfg)

    setup_idx = match_phrases(words, norms, phrases(cfg["setup_cues"]), window=float(cfg["setup_window_s"]))
    setup = [{
        "phrase": " ".join(norms[a:b]),
        "start": r3(words[a]["start"]),
        "end": r3(words[b - 1]["end"]),
    } for a, b in setup_idx]
    if setup_idx and setup_idx[-1][1] < len(words):
        clean_in = float(words[setup_idx[-1][1]]["start"])
    elif setup_idx:
        clean_in = float(words[-1]["end"])
    else:
        clean_in = speech_start

    m = measure(words, norms, cfg, take_kind, clean_in)

    if silent:
        flags.append({"code": "silent", "level": "red", "reason": silent_reason})
    # A one-liner (kind line) has its own, lower floor: a 3 s opener is a real take.
    floor_key = "min_line_s" if take_kind == "line" else "min_speech_s"
    if span < float(cfg[floor_key]):
        flags.append({
            "code": "short_speech", "level": "red",
            "reason": f"speaking span {span:.1f}s (min {cfg[floor_key]}s)",
        })
    flags.extend(m["flags"])

    # A take shorter than min_window_s cannot hold a full-size window; its
    # minimum is its own clean speaking span.
    window_min = min(float(cfg["min_window_s"]), max(0.0, speech_end - clean_in))

    metrics = {
        "speech_start": r3(speech_start),
        "speech_end": r3(speech_end),
        "lead_silence_s": r3(speech_start),
        "tail_silence_s": r3(tail) if tail is not None else None,
        "speaking_span_s": r3(span),
        "word_count": len(words),
        "wpm": None if m["wpm"] is None else round(m["wpm"], 1),
        "pauses": m["pauses"],
        "longest_pause_s": r3(m["longest"]),
        "fillers": {
            "count": len(m["filler_hits"]),
            "per_min": None if m["per_min"] is None else round(m["per_min"], 2),
            "hits": m["filler_hits"],
        },
        "immediate_repeats": m["repeats"],
        "restarts": m["restarts"],
        "restarts_per_min": None if m["restart_rate"] is None else round(m["restart_rate"], 2),
        "setup_cues": setup,
        "clean_in": r3(clean_in),
        "time_to_first_sentence_end": r3(m["hook"]),
        "ends_on_sentence": m["ends"],
        "low_confidence_ratio": round(m["low_ratio"], 4),
        "silent": silent,
        "silent_reason": silent_reason,
    }
    return {
        "metrics": metrics, "flags": flags, "words": words,
        "sentences": sentences_of(words, float(cfg["longest_pause_s"])),
        "norms": norms, "text": text, "metrics_verdict": level_of(flags), "silent": silent,
        "kind": take_kind, "kind_source": "flag" if kind else "inferred", "window_min_s": r3(window_min),
    }


def judge_parts(analysis, cfg):
    """Prefer a real pause; otherwise stop near the target without stranding a tiny tail."""
    limit = cfg["max_part_s"]
    if analysis["metrics"]["speaking_span_s"] <= limit:
        return []
    sentences, words = analysis["sentences"], analysis["words"]
    floor = limit * 0.375  # 90 s at the default 4 min
    pause = float(cfg["longest_pause_s"])
    parts = []
    lo = word_lo = 0
    while lo < len(sentences):
        start = sentences[lo]["start"]
        hi = len(sentences)
        if sentences[-1]["end"] - start > limit and lo + 1 < hi:
            target = min(limit * 0.85, (sentences[-1]["end"] - start) - floor)
            best = ()
            for i in range(lo + 1, hi):
                duration = sentences[i - 1]["end"] - start
                if duration > limit and best:
                    break
                gap = sentences[i]["start"] - sentences[i - 1]["end"]
                enough = duration >= floor and sentences[-1]["end"] - sentences[i]["start"] >= floor
                best = max(best, (enough, gap if gap >= pause else 0,
                                  -abs(duration - target), i))
            hi = best[-1]
        word_hi = word_lo + sum(sentences[j]["word_count"] for j in range(lo, hi))
        data = {"segments": [{"words": words[word_lo:word_hi]}]}
        parts.append({"_analysis": analyze(data, cfg, kind=analysis["kind"]),
                      "before": sentences[lo - 1]["text"][-200:] if lo else None,
                      "after": sentences[hi]["text"][:200] if hi < len(sentences) else None})
        lo, word_lo = hi, word_hi
    for i, part in enumerate(parts, 1):
        part["label"] = f"Part {i} of {len(parts)}"
    return parts


def window_flags(analysis, cfg, t_in, t_out):
    """Soft flags measured only on the words inside [t_in, t_out]."""
    words = analysis["words"]
    idx = [i for i, w in enumerate(words)
           if float(w["start"]) >= t_in - 1e-6 and float(w["end"]) <= t_out + 1e-6]
    if not idx:
        return []
    lo, hi = idx[0], idx[-1] + 1
    sub = words[lo:hi]
    return measure(sub, analysis["norms"][lo:hi], cfg, analysis["kind"], float(sub[0]["start"]))["flags"]


def fmt_ts(value):
    if value is None:
        return "-"
    tenths = int(round(max(0.0, float(value)) * 10))
    minutes, rem = divmod(tenths, 600)
    return f"{minutes:02d}:{rem / 10:04.1f}"


def piece_key(stem):
    prev = None
    while prev != stem:
        prev = stem
        stem = _SUFFIX.sub("", stem)
    return stem


def filler_count_of(row):
    if "filler_count" in row:
        return row["filler_count"]
    return ((row.get("metrics") or {}).get("fillers") or {}).get("count", 0)


def structure_of(row):
    if row.get("structure_score") is not None:
        return row["structure_score"]
    judge = row.get("judge") or {}
    return judge.get("structure_score")


def best_row(rows):
    return min(rows, key=lambda row: (
        VERDICT_RANK.get(row.get("verdict"), 9),
        -(structure_of(row) if structure_of(row) is not None else -1),
        filler_count_of(row),
        row.get("stem", ""),
    ))


def group_results(rows):
    groups = {}
    for row in rows:
        groups.setdefault(piece_key(row["stem"]), []).append(row)
    return {key: value for key, value in groups.items() if len(value) > 1}


def extract_json(text, validate):
    if not text:
        raise ValueError("empty judge reply")
    decoder = json.JSONDecoder()
    error = None
    incomplete = None
    for match in re.finditer("{", text):
        try:
            obj, _ = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError as e:
            if incomplete is None and e.msg.startswith("Unterminated string"):
                incomplete = match.start()
            continue
        try:
            return validate(obj)
        except ValueError as e:
            error = error or str(e)
    # Some judges omit the last quote on the reason. Prefer an intact reply above.
    if incomplete is not None:
        tail = text[incomplete:].rstrip().removesuffix("```").rstrip()
        if tail.endswith("}"):
            return validate(json.loads(tail[:-1] + '"}'))
    raise ValueError(error or "no JSON object in reply")


def _score(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be an integer 1-5")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{name} must be an integer 1-5")
    number = int(value)
    if number < 1 or number > 5:
        raise ValueError(f"{name} must be an integer 1-5")
    return number


def _num(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a number")
    return float(value)


def _quote_or_none(value, name):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string or null")
    return value if value.strip() else None


def validate_judge(obj):
    if not isinstance(obj, dict):
        raise ValueError("judge reply is not an object")
    required = ["windows", "problems", "verdict", "use", "reason"]
    missing = [key for key in required if key not in obj]
    if missing:
        raise ValueError("missing " + ", ".join(missing))
    if not isinstance(obj["windows"], list):
        raise ValueError("windows must be a list")
    windows = []
    for i, win in enumerate(obj["windows"]):
        if not isinstance(win, dict):
            raise ValueError(f"windows[{i}] must be an object")
        for key in ("in", "out", "idea", "score"):
            if key not in win:
                raise ValueError(f"windows[{i}].{key} missing")
        if not isinstance(win["idea"], str) or not win["idea"].strip():
            raise ValueError(f"windows[{i}].idea must be a non-empty string")
        windows.append({
            "in": _num(win["in"], f"windows[{i}].in"),
            "out": _num(win["out"], f"windows[{i}].out"),
            "idea": win["idea"].strip(),
            "hook_quote": _quote_or_none(win.get("hook_quote"), f"windows[{i}].hook_quote"),
            "payoff_quote": _quote_or_none(win.get("payoff_quote"), f"windows[{i}].payoff_quote"),
            "score": _score(win["score"], f"windows[{i}].score"),
            "continues_before": win.get("continues_before") is True,
            "continues_after": win.get("continues_after") is True,
            "judged": True,
        })
    if not isinstance(obj["problems"], list):
        raise ValueError("problems must be a list")
    clean_problems = []
    for i, problem in enumerate(obj["problems"]):
        if not isinstance(problem, dict):
            raise ValueError(f"problems[{i}] must be an object")
        for key in ("type", "quote", "start", "end", "note"):
            if key not in problem:
                raise ValueError(f"problems[{i}].{key} missing")
        if not isinstance(problem["type"], str) or problem["type"] not in PROBLEM_TYPES:
            raise ValueError(f"problems[{i}].type invalid")
        if not isinstance(problem["quote"], str) or not problem["quote"].strip():
            raise ValueError(f"problems[{i}].quote must be a non-empty string")
        if not isinstance(problem["note"], str):
            raise ValueError(f"problems[{i}].note must be a string")
        clean_problems.append({
            "type": problem["type"],
            "quote": problem["quote"],
            "start": _num(problem["start"], f"problems[{i}].start"),
            "end": _num(problem["end"], f"problems[{i}].end"),
            "note": problem["note"],
        })
    if not isinstance(obj["verdict"], str) or obj["verdict"] not in VERDICTS:
        raise ValueError("verdict invalid")
    if not isinstance(obj["use"], str) or obj["use"] not in USES:
        raise ValueError("use invalid")
    if not isinstance(obj["reason"], str) or not obj["reason"].strip():
        raise ValueError("reason must be a non-empty string")
    main_point = obj.get("main_point")
    return {
        "windows": windows,
        "main_point": main_point.strip() if isinstance(main_point, str) and main_point.strip() else None,
        "problems": clean_problems,
        "verdict": obj["verdict"],
        "use": obj["use"],
        "reason": obj["reason"].strip(),
    }


def check_times(obj, analysis):
    """A judge that counts from the start of its part gives times outside it. Snapping those would
    make a window it never chose, so ask again instead."""
    m = analysis["metrics"]
    lo, hi = m["speech_start"] - TIME_SLACK_S, m["speech_end"] + TIME_SLACK_S
    spans = [(f"windows[{i}]", w["in"], w["out"]) for i, w in enumerate(obj["windows"])]
    spans += [(f"problems[{i}]", p["start"], p["end"]) for i, p in enumerate(obj["problems"])]
    for name, start, end in spans:
        if not lo <= start <= end <= hi:
            raise ValueError(f"{name} is not inside {m['speech_start']:.1f}-{m['speech_end']:.1f} s; "
                             "use the absolute source times of the numbered sentences")
    return obj


def quote_ok(quote, normalized_text):
    folded = norm_phrase(quote)
    return bool(folded) and folded in normalized_text


def nearest(value, options):
    return min(options, key=lambda item: (abs(item - value), item))


def snap_in(value, words, speech_start, speech_end):
    value = min(speech_end, max(speech_start, float(value)))
    starts = [float(w["start"]) for w in words]
    return nearest(value, starts) if starts else value


def snap_out(value, words, speech_start, speech_end):
    value = min(speech_end, max(speech_start, float(value)))
    ends = [float(w["end"]) for w in words]
    return nearest(value, ends) if ends else value


def overlaps(a_start, a_end, b_start, b_end):
    return a_start < b_end - 1e-6 and b_start < a_end - 1e-6


def clean_windows(obj, analysis):
    """Snap and check the judge's claims against just the speech it saw."""
    words = analysis["words"]
    dropped = []

    speech_start = float(words[0]["start"]) if words else 0.0
    speech_end = float(words[-1]["end"]) if words else 0.0
    window_min = float(analysis.get("window_min_s") or 0.0)

    windows = []
    for i, win in enumerate(obj["windows"]):
        win["in"] = snap_in(win["in"], words, speech_start, speech_end)
        win["out"] = snap_out(win["out"], words, speech_start, speech_end)
        if win["out"] <= win["in"] + 1e-6:
            dropped.append({"where": f"windows[{i}]", "quote": None, "reason": "out is not after in"})
            continue
        length = win["out"] - win["in"]
        if length + WINDOW_SLACK_S < window_min and not (win["continues_before"] or win["continues_after"]):
            dropped.append({
                "where": f"windows[{i}]", "quote": None,
                "reason": f"window {length:.1f}s is shorter than the {window_min:.1f}s minimum",
            })
            continue
        if win["hook_quote"] or win["payoff_quote"]:
            spoken = norm_phrase("".join(str(w["word"]) for w in words
                                         if float(w["start"]) >= win["in"] and float(w["end"]) <= win["out"]))
            for key in ("hook_quote", "payoff_quote"):
                if win[key] and not quote_ok(win[key], spoken):
                    dropped.append({"where": f"windows[{i}].{key}", "quote": win[key]})
                    win[key] = None
        win["in"], win["out"], win["length_s"] = r3(win["in"]), r3(win["out"]), r3(length)
        win["_order"] = i
        windows.append(win)
    windows.sort(key=lambda w: (-w["score"], w["in"]))
    for extra in windows[MAX_WINDOWS:]:
        dropped.append({"where": f"windows[{extra['_order']}]", "quote": None,
                        "reason": f"more than {MAX_WINDOWS} windows"})
    windows = sorted(windows[:MAX_WINDOWS], key=lambda w: w["in"])
    for win in windows:
        win.pop("_order")

    kept = []
    if obj["problems"]:
        normalized = norm_phrase(analysis["text"])
        joined = None
        for i, problem in enumerate(obj["problems"]):
            if not quote_ok(problem["quote"], normalized):
                if joined is None:
                    joined = norm_phrase("".join(str(w["word"]) for w in words))
                if not quote_ok(problem["quote"], joined):
                    dropped.append({"where": f"problems[{i}].quote", "quote": problem["quote"]})
                    continue
            problem["start"] = r3(snap_in(problem["start"], words, speech_start, speech_end))
            problem["end"] = r3(snap_out(problem["end"], words, speech_start, speech_end))
            kept.append(problem)
    obj.update(windows=windows, problems=kept)
    return dropped


def finish_judge(obj, windows, kept, best):
    """Apply verdict rules once, after stitching the parts."""
    for win in windows:
        win["best"] = win is best
    for problem in kept:
        problem["in_best_window"] = bool(best) and overlaps(
            problem["start"], max(problem["end"], problem["start"] + 0.01), best["in"], best["out"])

    claimed = obj["verdict"]
    use = obj["use"]
    verdict = claimed
    corrections = []
    if best is not None and not best["judged"]:
        verdict = best["metrics_verdict"]
    elif best is None:
        if verdict != "red":
            corrections.append(f"judge said {verdict} but there is no valid window: red")
        verdict = "red"
        if use not in NO_WINDOW_USES:
            corrections.append(f"use {use} needs a window: reshoot")
            use = "reshoot"
    else:
        if verdict == "red":
            corrections.append(
                f"judge said red but window {fmt_ts(best['in'])}-{fmt_ts(best['out'])} is valid: yellow")
            verdict = "yellow"
        if verdict == "green" and best["score"] < 4:
            corrections.append(f"best window scores {best['score']} (green needs 4): yellow")
            verdict = "yellow"
        if verdict == "green" and any(p["in_best_window"] for p in kept):
            corrections.append("a problem sits inside the best window: yellow")
            verdict = "yellow"
        if use == "reshoot":
            corrections.append("use reshoot with a valid window: trim")
            use = "trim"

    judge = {
        "windows": windows,
        "best_window": None if best is None else windows.index(best),
        "main_point": obj["main_point"],
        "problems": kept,
        "claimed_verdict": claimed,
        "verdict": verdict,
        "use": use,
        "reason": obj["reason"],
        "corrections": corrections,
        "suggested_in": None if best is None else best["in"],
        "suggested_out": None if best is None else best["out"],
        "structure_score": 1 if best is None else best["score"],
    }
    return judge


def best_window_of(judge):
    if not judge or judge.get("best_window") is None:
        return None
    return judge["windows"][judge["best_window"]]


def layer1_summary(analysis):
    m = analysis["metrics"]
    flags = analysis["flags"]
    flag_txt = "none" if not flags else "; ".join(f"{f['code']}: {f['reason']}" for f in flags)
    return (
        f"speech_start={m['speech_start']} speech_end={m['speech_end']} "
        f"speaking_span_s={m['speaking_span_s']} wpm={m['wpm']}\n"
        f"lead_silence_s={m['lead_silence_s']} tail_silence_s={m['tail_silence_s']}\n"
        f"fillers={m['fillers']['count']} per_min={m['fillers']['per_min']} "
        f"longest_pause_s={m['longest_pause_s']} restarts={len(m['restarts'])} "
        f"restarts_per_min={m['restarts_per_min']} "
        f"immediate_repeats={len(m['immediate_repeats'])}\n"
        f"clean_in={m['clean_in']} hook_s={m['time_to_first_sentence_end']} "
        f"ends_on_sentence={'yes' if m['ends_on_sentence'] else 'no'} "
        f"low_confidence_ratio={m['low_confidence_ratio']}\n"
        f"whole-take metrics_verdict={analysis['metrics_verdict']} (whole-take numbers; "
        f"the verdict is re-measured on the best window)\n"
        f"flags: {flag_txt}"
    )


def sentence_block(sentences):
    if not sentences:
        return "(no sentences)"
    lines = []
    for i, sent in enumerate(sentences, 1):
        lines.append(f"{i}. [{sent['start']}-{sent['end']}] {sent['text']}")
    return "\n".join(lines)


def build_prompt(item, context):
    analysis = item["_analysis"]
    template = PROMPT_PATH.read_text(encoding="utf-8")
    part = ""
    if item.get("label"):
        part = (f"{item['label']}. Judge only the numbered sentences, using absolute source times. "
                "These adjacent excerpts are context only, not part of the windows:\n"
                f"Before: {item['before'] or '(start of take)'}\nAfter: {item['after'] or '(end of take)'}")
    window_min = analysis.get("window_min_s")
    return (
        template
        .replace("{{PART}}", part)
        .replace("{{KIND}}", analysis["kind"])
        .replace("{{MIN_WINDOW}}", "0" if window_min is None else f"{float(window_min):.1f}")
        .replace("{{CONTEXT}}", context.strip() if context else "(none)")
        .replace("{{LAYER1}}", layer1_summary(analysis))
        .replace("{{SENTENCES}}", sentence_block(analysis["sentences"]))
    )


def run_judge_process(cmd, prompt, timeout):
    """Run the judge in a fresh empty temp dir so no project instructions load.

    The prompt goes to stdin unless an argv element contains {prompt}.
    `claude -p` and `pi -p` both read a piped prompt from stdin when no
    message argument is given.
    """
    use_stdin = not any("{prompt}" in str(part) for part in cmd)
    argv = [str(part).replace("{prompt}", prompt) for part in cmd]
    try:
        with tempfile.TemporaryDirectory(prefix="take-check-judge-") as cwd:
            proc = subprocess.run(
                argv,
                input=prompt if use_stdin else None,
                text=True,
                capture_output=True,
                timeout=timeout,
                stdin=None if use_stdin else subprocess.DEVNULL,
                cwd=cwd,
            )
    except FileNotFoundError as e:
        raise RuntimeError(f"judge command not found: {cmd[0]}") from e
    except subprocess.TimeoutExpired as e:
        raise TimeoutError(f"judge timed out after {timeout}s") from e
    return proc.stdout or "", proc.stderr or "", proc.returncode


def cache_key(prompt, cmd):
    raw = json.dumps({"prompt": prompt, "judge_cmd": [str(p) for p in cmd]},
                     sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def read_cache(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    reply = data.get("reply") if isinstance(data, dict) else None
    return reply if isinstance(reply, str) and reply.strip() else None


def write_cache(path, reply, cmd):
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({
            "tool": "take-check", "version": VERSION,
            "judge_cmd": [str(p) for p in cmd], "reply": reply,
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        print(f"take-check: could not write judge cache {path}: {e}", file=sys.stderr)


def judge_with_retry(prompt, cfg, runner=None, cache_dir=None, validate=validate_judge, attempts=2):
    """Return (validated obj, error, cached)."""
    cmd = list(cfg["judge_cmd"])
    timeout = float(cfg["judge_timeout_s"])
    runner = runner or run_judge_process
    cache_file = None
    if cache_dir is not None:
        cache_file = Path(cache_dir) / f"{cache_key(prompt, cmd)}.json"
        hit = read_cache(cache_file)
        if hit is not None:
            try:
                return extract_json(hit, validate), None, True
            except ValueError:
                pass
    last_error = "judge failed"
    current = prompt
    for _attempt in range(attempts):
        try:
            stdout, _stderr, code = runner(cmd, current, timeout)
        except (TimeoutError, OSError, RuntimeError) as e:
            last_error = str(e)
            current = prompt + "\n\nReply with JSON only.\n"
            continue
        try:
            obj = extract_json(stdout, validate)
        except ValueError as e:
            last_error = str(e)
            if code not in (0, None) and not (stdout or "").strip():
                last_error = f"judge exited {code}: {last_error}"
            current = f"{prompt}\n\nYour last reply was refused: {last_error[:300]}\nReply with JSON only.\n"
            continue
        if cache_file is not None:
            write_cache(cache_file, stdout, cmd)
        return obj, None, False
    return None, last_error, False


def metrics_use(analysis):
    if analysis["silent"] or analysis["metrics_verdict"] == "red":
        return "none"
    if analysis["metrics_verdict"] == "yellow":
        return "trim"
    return "cut"


def worse(a, b):
    return a if VERDICT_RANK[a] >= VERDICT_RANK[b] else b


def combine(record, cfg):
    analysis = record["_analysis"]
    judge = record.get("judge")
    record["window_flags"] = []
    if judge:
        hard = "red" if any(f["level"] == "red" for f in analysis["flags"]) else "green"
        best = best_window_of(judge)
        soft = "green"
        if best is not None and not best["judged"]:
            record["window_flags"] = best["flags"]
        elif best is not None:
            # Soft metrics count only inside the window the editor will cut.
            record["window_flags"] = window_flags(analysis, cfg, best["in"], best["out"])
            soft = level_of(record["window_flags"])
        record["verdict"] = worse(worse(hard, soft), judge["verdict"])
        record["use"] = judge["use"]
        if record["verdict"] == "red" and record["use"] in ("cut", "trim"):
            judge["corrections"].append(f"use {record['use']} on a red take: reshoot")
            record["use"] = "reshoot"
        record["suggested_in"] = judge["suggested_in"]
        record["suggested_out"] = judge["suggested_out"]
        record["structure_score"] = judge["structure_score"]
    else:
        record["verdict"] = analysis["metrics_verdict"]
        record["use"] = metrics_use(analysis)
        if analysis["silent"]:
            record["suggested_in"] = None
            record["suggested_out"] = None
        else:
            record["suggested_in"] = analysis["metrics"]["clean_in"]
            record["suggested_out"] = analysis["metrics"]["speech_end"]
        record["structure_score"] = None
    record["metrics_verdict"] = analysis["metrics_verdict"]


def sibling_video(json_path):
    stem = json_path.stem
    video_dir = json_path.parent.parent / "Video"
    for ext in _VIDEO_EXTS:
        candidate = video_dir / f"{stem}{ext}"
        if candidate.is_file():
            return candidate
    return None


def probe_duration(path):
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    lines = (proc.stdout or "").strip().splitlines()
    if not lines:
        return None
    try:
        return float(lines[0].strip())
    except ValueError:
        return None


def collect_inputs(paths, prefixes, all_json):
    """Return (files, roots, skipped Audio dirs).

    A folder scan keeps only Audio/ folders whose parent also holds a Video/
    folder (a shoot folder). Stray nested Audio/ folders, such as
    Video/Audio/, are skipped and reported.
    """
    files = []
    roots = []
    skipped = []
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            raise InputError(f"not found: {raw}")
        if path.is_file():
            if path.suffix.lower() != ".json":
                raise InputError(f"not a json file: {raw}")
            files.append(path)
            roots.append(path.parent)
        elif path.is_dir():
            roots.append(path)
            for item in sorted(path.glob("**/Audio/*.json")):
                if not (all_json or any(item.stem.startswith(prefix) for prefix in prefixes)):
                    continue
                if not (item.parent.parent / "Video").is_dir():
                    if item.parent not in skipped:
                        skipped.append(item.parent)
                    continue
                files.append(item)
        else:
            raise InputError(f"not a file or folder: {raw}")
    seen = set()
    unique = []
    for item in files:
        key = str(item.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(item)
    if not unique:
        raise InputError("no takes found")
    return unique, roots, skipped


def inside(child, parent):
    child = child.resolve()
    parent = parent.resolve()
    return child == parent or parent in child.parents


def guard_outputs(out_dir, report, roots):
    for root in roots:
        if inside(out_dir, root):
            raise InputError(f"refusing to write --out-dir inside an input folder: {out_dir}")
        if inside(report, root):
            raise InputError(f"refusing to write --report inside an input folder: {report}")


def load_calibration(path):
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise InputError(f"calibrate: {e}") from e
    if not isinstance(raw, dict):
        raise InputError("calibrate file must be a JSON object of {stem: ok|bad}")
    labels = {}
    for stem, label in raw.items():
        if str(stem).startswith("_"):
            continue
        value = str(label).strip().lower() if isinstance(label, str) else None
        if value not in ("ok", "bad"):
            raise InputError(f"calibrate: {stem} must be \"ok\" or \"bad\"")
        labels[str(stem)] = value
    return labels


def calibrate(records, labels):
    by_stem = {r.get("source_stem", r["stem"]): r for r in records}
    counts = {label: {v: 0 for v in ("green", "yellow", "red")} for label in ("ok", "bad")}
    false_red = []
    false_green = []
    missing = []
    for stem in sorted(labels):
        label = labels[stem]
        record = by_stem.get(stem)
        if record is None:
            missing.append(stem)
            continue
        verdict = record.get("verdict")
        if verdict in counts[label]:
            counts[label][verdict] += 1
        if label == "ok" and verdict == "red":
            false_red.append({"stem": stem, "reason": top_reasons(record) or "-"})
        if label == "bad" and verdict == "green":
            false_green.append({"stem": stem, "reason": top_reasons(record, always=True) or "-"})
    return {"counts": counts, "false_red": false_red, "false_green": false_green, "missing": missing,
            "labelled": len(labels)}


def render_calibration(cal):
    c = cal["counts"]
    lines = [
        "## Calibration",
        "",
        f"Labels {cal['labelled']}: ok {sum(c['ok'].values())}, bad {sum(c['bad'].values())} "
        f"in this run, {len(cal['missing'])} missing.",
        "",
        "| label | green | yellow | red |",
        "|---|---|---|---|",
    ]
    for label in ("ok", "bad"):
        lines.append(f"| {label} | {c[label]['green']} | {c[label]['yellow']} | {c[label]['red']} |")
    lines.append("")
    for title, rows in (("False red (ok came out red)", cal["false_red"]),
                        ("False green (bad came out green)", cal["false_green"])):
        lines.append(f"{title}: {len(rows) or 'none'}")
        lines.append("")
        for row in rows:
            lines.append(f"- `{row['stem']}` — {cell(row['reason'], 300)}")
        if rows:
            lines.append("")
    if cal["missing"]:
        lines.append("Missing from this run:")
        lines.append("")
        for stem in cal["missing"]:
            lines.append(f"- `{stem}`")
        lines.append("")
    return "\n".join(lines)


def cell(text, limit=None):
    text = "" if text is None else str(text)
    text = text.replace("|", "/").replace("\n", " ").strip()
    if limit and len(text) > limit:
        text = text[: limit - 3].rstrip() + "..."
    return text or "-"


def length_of(record):
    video = record.get("video") or {}
    if video.get("duration_s") is not None:
        return fmt_ts(video["duration_s"])
    end = (record.get("metrics") or {}).get("speech_end")
    if end is not None:
        return fmt_ts(end)
    return "-"


def hook_quote(record):
    best = best_window_of(record.get("judge"))
    if best and best.get("hook_quote"):
        return best["hook_quote"]
    start = record.get("suggested_in")
    if start is None:
        start = (record.get("metrics") or {}).get("clean_in")
    for sent in record.get("sentences") or []:
        if start is None or float(sent["end"]) > float(start) + 1e-6:
            return sent["text"]
    return None


def verdict_flags(record):
    """Flags that set the verdict: window flags when a best window was graded."""
    flags = record.get("flags") or []
    if best_window_of(record.get("judge")) is not None:
        hard = [f for f in flags if f["level"] == "red"]
        return hard + (record.get("window_flags") or [])
    return flags


def top_reasons(record, always=False):
    reasons = [f["reason"] for f in verdict_flags(record)]
    judge = record.get("judge") or {}
    reasons.extend(judge.get("corrections") or [])
    if judge.get("reason") and (always or record.get("verdict") != "green"):
        reasons.append(judge["reason"])
    if record.get("judge_error"):
        reasons.append(record["judge_error"])
    return "; ".join(reasons[:3])


def sort_key(record):
    score = structure_of(record)
    return (
        VERDICT_RANK.get(record.get("verdict"), 9),
        -(score if score is not None else -999),
        record.get("stem", ""),
    )


def render_report(records, calibration=None, topics=()):
    ordered = sorted(records, key=sort_key)
    counts = {name: sum(1 for r in records if r["verdict"] == name) for name in ("red", "yellow", "green")}
    lines = [
        "# Take check",
        "",
        f"Scored {len(records)} takes. Red {counts['red']}, yellow {counts['yellow']}, green {counts['green']}.",
        "",
        "## Topics", "",
        "| topic | best take | in-out | length | score | hook | other attempts |",
        "|---|---|---|---|---|---|---|",
    ]
    for topic in topics:
        best = topic["best"]
        others = "; ".join(f"`{cell(w['take'])}` {fmt_ts(w['in'])}-{fmt_ts(w['out'])}"
                           for w in topic["other_attempts"])
        lines.append(f"| {cell(topic['topic'])} | `{cell(best['take'])}` | "
                     f"{fmt_ts(best['in'])}-{fmt_ts(best['out'])} | {fmt_ts(best['length_s'])} | "
                     f"{best['score'] or 'unjudged'} | {cell(best['hook_quote'], 100)} | {others or '-'} |")
    lines.extend(["", "## Takes", "",
                  "| take | kind | length | verdict | use | in-out | hook | top reasons |",
                  "|---|---|---|---|---|---|---|---|"])
    for record in ordered:
        inn = fmt_ts(record.get("suggested_in"))
        out = fmt_ts(record.get("suggested_out"))
        span = "-" if record.get("suggested_in") is None else f"{inn}-{out}"
        lines.append(
            "| `{take}` | {kind} | {length} | {verdict} | {use} | {span} | {hook} | {reasons} |".format(
                take=cell(record["stem"]),
                kind=record.get("kind") or "-",
                length=length_of(record),
                verdict=record.get("verdict") or "-",
                use=record.get("use") or "-",
                span=span,
                hook=cell(hook_quote(record), 60),
                reasons=cell(top_reasons(record), 140),
            )
        )
    lines.extend(["", "## Needs a look", ""])
    details = [r for r in ordered if r.get("verdict") in ("yellow", "red")]
    if not details:
        lines.append("None.")
        lines.append("")
    for record in details:
        judge = record.get("judge") or {}
        lines.append(f"### `{record['stem']}` — {record['verdict']}, {record['use']} ({record.get('kind') or '-'})")
        lines.append("")
        windows = judge.get("windows") or []
        if judge:
            lines.append("Windows:" if windows else "Windows: none valid.")
            lines.append("")
            for win in windows:
                mark = " (best)" if win.get("best") else ""
                hook = f" Hook: \"{win['hook_quote']}\"" if win.get("hook_quote") else ""
                score = f"score {win['score']}" if win["judged"] else "unjudged"
                lines.append(f"- {fmt_ts(win['in'])}-{fmt_ts(win['out'])} {score}{mark} — "
                             f"{win['idea']}{hook}")
            if windows:
                lines.append("")
        if judge.get("corrections"):
            lines.append("Verdict corrected by code: " + "; ".join(judge["corrections"]) + ".")
            lines.append("")
        flags = verdict_flags(record)
        if flags:
            lines.append("Flags (best window):" if best_window_of(judge) is not None else "Flags:")
            lines.append("")
            for flag in flags:
                lines.append(f"- **{flag['code']}** — {flag['reason']}")
            lines.append("")
        problems = judge.get("problems") or []
        if problems:
            lines.append("Problems:")
            lines.append("")
            for problem in problems:
                where = "" if problem.get("in_best_window") else " (outside best window)"
                lines.append(
                    f"- **{problem['type']}** {fmt_ts(problem['start'])}-{fmt_ts(problem['end'])}{where} "
                    f"\"{problem['quote']}\" — {problem['note']}"
                )
            lines.append("")
        if record.get("judge_error"):
            lines.append(f"Judge error: {record['judge_error']}")
            lines.append("")
    lines.extend(["## Takes of the same piece", ""])
    groups = group_results(records)
    if not groups:
        lines.append("No stems differed only by a take or camera suffix.")
        lines.append("")
    for key in sorted(groups):
        rows = groups[key]
        winner = best_row(rows)
        score = structure_of(winner)
        score_txt = "n/a" if score is None else str(score)
        lines.append(f"### `{key}`")
        lines.append("")
        lines.append(
            f"Best: `{winner['stem']}` ({winner['verdict']}, structure {score_txt}, "
            f"{filler_count_of(winner)} fillers)"
        )
        lines.append("")
        lines.append("| take | verdict | structure | fillers |")
        lines.append("|---|---|---|---|")
        for row in sorted(rows, key=sort_key):
            score = structure_of(row)
            lines.append(
                f"| `{row['stem']}` | {row['verdict']} | "
                f"{'n/a' if score is None else score} | {filler_count_of(row)} |"
            )
        lines.append("")
    if calibration is not None:
        lines.append(render_calibration(calibration))
    lines.append(f"Tool take-check {VERSION}.")
    lines.append("")
    return "\n".join(lines)


def output_stem(stem, path, seen):
    if stem not in seen:
        seen[stem] = str(path)
        return stem
    digest = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:8]
    return f"{stem}-{digest}"


def public_record(record, path, video, cfg, context):
    analysis = record["_analysis"]
    return {
        "tool": "take-check",
        "version": VERSION,
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input": str(path.resolve()),
        "stem": record["stem"],
        "kind": analysis["kind"],
        "kind_source": analysis["kind_source"],
        "window_min_s": analysis["window_min_s"],
        "video": video,
        "metrics": analysis["metrics"],
        "flags": analysis["flags"],
        "window_flags": record.get("window_flags") or [],
        "sentences": analysis["sentences"],
        "judge": record.get("judge"),
        "judge_skipped": record.get("judge_skipped"),
        "judge_error": record.get("judge_error"),
        "judge_cached": bool(record.get("judge_cached")),
        "judge_dropped": record.get("judge_dropped") or [],
        "metrics_verdict": record.get("metrics_verdict"),
        "verdict": record.get("verdict"),
        "use": record.get("use"),
        "suggested_in": record.get("suggested_in"),
        "suggested_out": record.get("suggested_out"),
        "structure_score": record.get("structure_score"),
        "config_hash": config_hash(cfg),
        "context": context or None,
    }


def judge_job(item, cfg, context, runner, cache_dir=None):
    analysis = item["_analysis"]
    obj, error, cached = judge_with_retry(build_prompt(item, context), cfg, runner, cache_dir,
                                          lambda reply: check_times(validate_judge(reply), analysis))
    dropped = clean_windows(obj, analysis) if obj else []
    return {"reply": obj, "judge_error": error, "judge_dropped": dropped, "judge_cached": cached}


def unjudged_part(part):
    """Offer a place to look, not a made-up structure score."""
    a = part["_analysis"]
    m = a["metrics"]
    window = {"in": m["speech_start"], "out": m["speech_end"], "length_s": m["speaking_span_s"],
              "idea": f"{part['label']}: {cell(a['sentences'][0]['text'], 90)}",
              "hook_quote": None, "payoff_quote": None, "score": None, "judged": False,
              "metrics": m, "flags": a["flags"], "metrics_verdict": a["metrics_verdict"]}
    return {"windows": [window], "problems": [], "verdict": None, "main_point": None,
            "use": metrics_use(a), "reason": f"{part['label']}: metrics only"}


def join_border(left, right, prev_end, next_start):
    """Two halves of one idea, never two complete retakes."""
    if not left["judged"] or not right["judged"]:
        return False
    if left["out"] < prev_end - WINDOW_SLACK_S or right["in"] > next_start + WINDOW_SLACK_S:
        return False
    flags = left["continues_after"], right["continues_before"]
    if not all(flags) and not (any(flags) and norm_phrase(left["idea"]) == norm_phrase(right["idea"])):
        return False
    left["out"] = right["out"]
    left["length_s"] = r3(left["out"] - left["in"])
    left["hook_quote"] = left["hook_quote"] or right["hook_quote"]
    left["payoff_quote"] = right["payoff_quote"] or left["payoff_quote"]
    left["score"] = max(left["score"], right["score"])
    left["continues_after"] = right["continues_after"]
    return True


def assemble(record):
    parts = record.pop("_parts")
    if not parts and not record.get("reply"):
        return
    if parts:
        errors = [f"{p['label']}: {p['judge_error']}" for p in parts if p.get("judge_error")]
        record["judge_error"] = "; ".join(errors) or None
        record["judge_cached"] = all(p.get("judge_cached") for p in parts)
        record["judge_dropped"] = [dict(d, part=p["label"]) for p in parts for d in p.get("judge_dropped", [])]
    windows, problems = [], []
    prev_end = None
    for i, p in enumerate(parts or [record]):
        obj = p.get("reply") or unjudged_part(p)
        p["reply"] = obj
        problems.extend(obj["problems"])
        m = p["_analysis"]["metrics"]
        for j, win in enumerate(obj["windows"]):
            if j == 0 and windows and join_border(windows[-1], win, prev_end, m["speech_start"]):
                continue
            win["_part"] = i
            windows.append(win)
        prev_end = m["speech_end"]
    # A short edge fragment is useful only if it joined its other half.
    minimum = record["_analysis"]["window_min_s"]
    for i in reversed(range(len(windows))):
        win = windows[i]
        if win["judged"] and win["length_s"] + WINDOW_SLACK_S < minimum:
            record["judge_dropped"].append({"where": win["idea"], "reason": "short unjoined fragment"})
            del windows[i]
    best = max(windows, key=lambda w: (w["score"] or 0, -VERDICT_RANK.get(w.get("metrics_verdict"), 0),
                                      -len(w.get("flags", ())), -w["in"]), default=None)
    obj = (parts or [record])[best["_part"] if best else 0]["reply"]
    for win in windows:
        del win["_part"]
    record["judge"] = finish_judge(obj, windows, problems, best)
    if len(parts) == 1 and best and not best["judged"]:
        # With no sentence break there is no honest shorter recommendation.
        record["judge"].update(suggested_in=None, suggested_out=None)


def load_whisper(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise InputError(f"{path}: invalid JSON ({e})") from e
    if not isinstance(data, dict) or not isinstance(data.get("segments"), list):
        raise InputError(f"{path}: expected whisper JSON with a segments list")
    return data


def score_paths(files, cfg, context, judge_mode, jobs, runner=None, kind=None, cache_dir=None):
    if runner is None:
        runner = JUDGE_RUNNER
    loaded = [(path, load_whisper(path)) for path in files]
    records = []
    seen = {}
    for path, data in loaded:
        video_path = sibling_video(path)
        video = None
        duration = None
        if video_path is not None:
            duration = probe_duration(video_path)
            video = {"path": str(video_path.resolve()), "duration_s": r3(duration) if duration is not None else None}
        analysis = analyze(data, cfg, video_duration=duration, stem=path.stem, kind=kind)
        record = {
            "stem": output_stem(path.stem, path, seen),
            "source_stem": path.stem,
            "_parts": [] if analysis["silent"] else judge_parts(analysis, cfg),
            "input_path": path,
            "video": video,
            "kind": analysis["kind"],
            "_analysis": analysis,
            "metrics": analysis["metrics"],
            "flags": analysis["flags"],
            "sentences": analysis["sentences"],
            "judge": None,
            "judge_skipped": "silent" if analysis["silent"] else ("disabled" if judge_mode == "none" else None),
            "judge_error": None,
            "judge_dropped": [],
        }
        records.append(record)

    pending = [p for r in records if r["judge_skipped"] is None for p in (r["_parts"] or [r])]
    if pending:
        workers = max(1, min(int(jobs), len(pending)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(judge_job, item, cfg, context, runner, cache_dir): item for item in pending
            }
            for future in as_completed(futures):
                item = futures[future]
                try:
                    item.update(future.result())
                except Exception as e:  # a judge bug should not hide the metrics
                    item["judge_error"] = f"judge crashed: {e}"
                    item["judge"] = None
    for record in records:
        assemble(record)
        combine(record, cfg)
        if record.get("judge_error"):
            print(f"{record['stem']}: {record['judge_error']}", file=sys.stderr)
    return records


def validate_topics(obj):
    topics = obj.get("topics")
    if not isinstance(topics, list) or any(
            not isinstance(t, dict) or not isinstance(t.get("topic"), str) or not t["topic"].strip()
            or not isinstance(t.get("ids"), list) for t in topics):
        raise ValueError("expected topics with topic and ids")
    return topics


def group_topics(records, cfg, judge_mode, cache_dir):
    """The model can propose membership, never new windows, times or scores."""
    windows = {}
    for r in records:
        for w in (r["judge"] or {}).get("windows", []):
            key = f"w{len(windows) + 1}"
            w.update(id=key, take=r["stem"])
            windows[key] = (w, r)
    groups = []
    if judge_mode != "none" and len(windows) > 1 and any(w["judged"] for w, _ in windows.values()):
        fields = ("id", "take", "in", "out", "idea", "hook_quote", "payoff_quote", "score")
        rows = []
        for w, r in windows.values():
            row = {k: w[k] for k in fields}
            # Retakes often share a setup but the judge picked different hooks.
            words = r["_analysis"]["words"]
            start = bisect_left(words, w["in"], key=lambda word: r3(word["start"]))
            row["opening"] = "".join(str(words[i]["word"]) for i in range(start, min(start + 50, len(words)))
                                     if r3(words[i]["end"]) <= w["out"]).strip()
            rows.append(row)
        prompt = (
            'Group windows by topic. Return JSON only: {"topics":[{"topic":"short specific title",'
            '"ids":["w1","w2"]}]}. Use each id exactly once. Group retakes of the same point, even '
            'within one take. A repeated opening anecdote or scene is a retake even if the payoff '
            'or chosen hook changes. Name the specific story they share. Separate different scenes, '
            'applications or angles even if the underlying theme, product or pitch is the same. '
            'Keep null-score windows separate. Order each group best first, preferring a cleaner, '
            'tighter retelling over a rambling version on a tie. Data:\n'
            + json.dumps(rows, ensure_ascii=False, separators=(",", ":")))
        groups, error, _ = judge_with_retry(prompt, cfg, JUDGE_RUNNER, cache_dir, validate_topics, attempts=1)
        if error:
            print(f"take-check: topics: {error}; listing windows separately", file=sys.stderr)
            groups = []

    topics = []

    def add(topic, members):
        members.sort(key=lambda pair: -(pair[0]["score"] or 0))
        attempts = []
        for w, r in members:
            w.update(topic=topic, topic_best=not attempts)
            attempts.append({k: v for k, v in w.items() if k not in ("flags", "metrics", "best")})
            attempts[-1].update(input=str(r["input_path"].resolve()), video=(r["video"] or {}).get("path"))
        topics.append({"topic": topic, "best": attempts[0], "other_attempts": attempts[1:]})

    for group in groups:
        members = []
        for key in group["ids"]:
            if isinstance(key, str) and key in windows and windows[key][0]["judged"]:
                members.append(windows.pop(key))
        if members:
            add(group["topic"].strip(), members)
    for w, r in windows.values():
        add(w["idea"], [(w, r)])
    return topics


def write_outputs(records, out_dir, report_path, cfg, context, topics, calibration=None):
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    written = []
    for record in records:
        stem = record["stem"]
        payload = public_record(record, record["input_path"], record.get("video"), cfg, context)
        dest = out_dir / f"{stem}.take.json"
        dest.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(dest)
    (out_dir / "topics.json").write_text(json.dumps({"topics": topics}, indent=2, ensure_ascii=False) + "\n",
                                         encoding="utf-8")
    report_path.write_text(render_report(records, calibration, topics), encoding="utf-8")
    return written


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("paths", nargs="+", help="whisper JSON file or shoot folder")
    parser.add_argument("--out-dir", required=True, help="where <stem>.take.json files are written")
    parser.add_argument("--report", default=None, help="markdown report (default: <out-dir>/take-report.md)")
    parser.add_argument("--all", action="store_true", help="folder scan: keep every Audio JSON")
    parser.add_argument("--prefix", action="append", default=None,
                        help="folder-scan stem prefix, comma-separated; replaces the default list")
    parser.add_argument("--context", default=None, help="what the take was meant to be")
    parser.add_argument("--kind", choices=list(KINDS), default=None,
                        help="take kind for every take in the run (default: inferred per take)")
    parser.add_argument("--judge", default=None, choices=["none"], help="none skips the model judge")
    parser.add_argument("--judge-cmd", default=None, help="shell-split argv overriding judge_cmd")
    parser.add_argument("--no-judge-cache", action="store_true",
                        help="always call the judge; do not read or write <out-dir>/.judge-cache")
    parser.add_argument("--calibrate", default=None,
                        help="JSON {stem: ok|bad}; adds a Calibration section to the report")
    parser.add_argument("--jobs", type=int, default=None, help="parallel judge calls (default 3)")
    parser.add_argument("--fail-on", choices=["red", "yellow"], default=None,
                        help="exit 3 if a take hits this level (yellow includes red)")
    parser.add_argument("--config", default=None, help="threshold JSON, or an object with a take_check key")
    return parser.parse_args(argv)


def main(argv=None):
    try:
        return _main(argv)
    except InputError as e:
        print(f"take-check: {e}", file=sys.stderr)
        return 2


def _main(argv):
    args = parse_args(argv)
    cfg = load_config(args.config)
    if cfg.get("_unknown"):
        print("take-check: ignoring unknown config keys: " + ", ".join(cfg["_unknown"]), file=sys.stderr)
    if args.judge_cmd:
        cfg["judge_cmd"] = shlex.split(args.judge_cmd)
    if args.jobs is not None:
        if args.jobs < 1:
            raise InputError("--jobs must be >= 1")
        cfg["jobs"] = args.jobs
    labels = load_calibration(args.calibrate) if args.calibrate else None
    prefixes = list(cfg["prefixes"])
    if args.prefix:
        prefixes = []
        for item in args.prefix:
            prefixes.extend([part for part in item.split(",") if part])
        if not prefixes:
            raise InputError("--prefix did not contain a prefix")
    files, roots, skipped = collect_inputs(args.paths, prefixes, args.all)
    if skipped:
        print(f"take-check: skipped {len(skipped)} Audio folder(s) with no sibling Video folder: "
              + ", ".join(str(p) for p in skipped), file=sys.stderr)
    out_dir = Path(args.out_dir)
    report = Path(args.report) if args.report else out_dir / "take-report.md"
    guard_outputs(out_dir, report, roots)
    judge_mode = "none" if args.judge == "none" else "auto"
    cache_dir = None if args.no_judge_cache else out_dir / CACHE_DIRNAME
    records = score_paths(files, cfg, args.context, judge_mode, cfg["jobs"], runner=None,
                          kind=args.kind, cache_dir=cache_dir)
    calibration = calibrate(records, labels) if labels is not None else None
    topics = group_topics(records, cfg, judge_mode, cache_dir)
    written = write_outputs(records, out_dir, report, cfg, args.context, topics, calibration)
    for record in sorted(records, key=sort_key):
        cached = " (cached)" if record.get("judge_cached") else ""
        print(f"{record['stem']}  {record['kind']}  {record['verdict']}  {record['use']}{cached}")
    if calibration is not None:
        print()
        print(render_calibration(calibration))
    print(f"wrote {len(written)} take file(s), report {report}")
    if args.fail_on:
        limit = VERDICT_RANK[args.fail_on]
        if any(VERDICT_RANK.get(r["verdict"], 0) >= limit for r in records):
            return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
