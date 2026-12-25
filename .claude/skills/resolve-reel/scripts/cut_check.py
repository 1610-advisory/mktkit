#!/usr/bin/env python3
"""Cut gates for a talking edit (see ../../../../references/edit-craft.md). Both routes.

Two checks on a cut plan (shape: ../resources/cut.example.json):

  aroll   Every visible A-roll shot holds at least min_aroll_s (default 3.0 s), and every
          spine join is hidden: under a cutaway, at a camera switch, or at a framing change
          (a punch-in). An exposed same-angle, same-framing join is a jump cut. Exit 3 on FAIL.

  edges   Check the full-band 48 kHz audio AND the >2.5 kHz band that carries s, f and th.
          Find silence first, then a sustained dip under the voice. In-edges may only move
          earlier and out-edges only later (keep more, never less), up to --max-move s.
          Prints a proposal per edge; --fix writes the clean moves back into the plan.
          Exit 3 while any edge needs attention. Only run-together words need a waiver
          in `reel.py build`, which adds a 1-frame fade on dips and waived edges.

Times: spine in/out are SOURCE seconds of that segment's audio; cutaways are RECORD
(timeline) seconds, with the spine starting at lead_s.

    python3 cut_check.py aroll cut.json
    python3 cut_check.py edges cut.json [--fix] [--max-move 0.40]

Needs ffmpeg on PATH; `edges` also needs numpy.
"""
import argparse
import hashlib
import json
import math
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

SR = 48000
WIN = 0.01          # envelope window, s
QUIET = 4.0         # quiet = under QUIET x the file's noise floor, on both bands
HOLD = 6            # windows of quiet needed on the removed side (60 ms)
HP_HZ = 2500
FLOOR = 8           # percentile over the whole file, not just the cut
SMOOTH = 3          # windows for speech and dip levels
DIP_DB = 12         # dB below this segment's voice
DIP_HOLD = 3        # a single low window can be a glitch
RISE = 8.0          # dB over the dip that means the next word has started
NEAR = 3.0          # dB: close enough to the bottom of the dip
STILL = 8.0         # dB over the noise floor: already quiet, no need to go further
BURST = 15          # windows: the longest puff that ends a word (a released t, k or p, a final s)
PAUSE = 10          # windows: after a pause this long even a short sound is another word


def load(path):
    with open(path) as f:
        return json.load(f)


def record_layout(plan):
    """Spine segments with record in/out frames, in playback order."""
    fps = plan['fps']
    rec = round(plan.get('lead_s', 0.0) * fps)
    out = []
    for n, s in enumerate(plan['spine']):
        length = round(s['out'] * fps) - round(s['in'] * fps)
        out.append({'n': n + 1, 'cam': s.get('cam', 'A'), 'framing': s.get('framing', 'wide'),
                    'rec_in': rec, 'rec_out': rec + length})
        rec += length
    return out


def check_aroll(plan):
    fps = plan['fps']
    min_s = plan.get('min_aroll_s', 3.0)
    segs = record_layout(plan)
    cov = sorted((round(c['at'] * fps), round(c['until'] * fps)) for c in plan.get('cutaways', []))

    visible = []
    for s in segs:
        t = s['rec_in']
        for a, b in cov:
            if b <= t or a >= s['rec_out']:
                continue
            if a > t:
                visible.append([t, a, s['cam'], s['framing']])
            t = max(t, b)
        if t < s['rec_out']:
            visible.append([t, s['rec_out'], s['cam'], s['framing']])
    shots = []                          # one shot = touching pieces with the same camera and framing
    for p in visible:
        if shots and shots[-1][1] == p[0] and shots[-1][2:] == p[2:]:
            shots[-1][1] = p[1]
        else:
            shots.append(p)
    short = [(round(a / fps, 2), round((b - a) / fps, 2), cam) for a, b, cam, _ in shots
             if (b - a) / fps < min_s - 1e-6]

    exposed = []
    for prev, nxt in zip(segs, segs[1:]):
        j = nxt['rec_in']
        under = any(a <= j <= b for a, b in cov)
        if not (under or prev['cam'] != nxt['cam'] or prev['framing'] != nxt['framing']):
            exposed.append((round(j / fps, 2), f"K{prev['n']:02d}|K{nxt['n']:02d}"))

    for t, d, cam in short:
        print(f'FAIL short A-roll: {d:.2f} s of {cam} at {t:.2f} s (min {min_s} s). '
              'Run the cutaways back to back, or move one so the gap holds.')
    for t, k in exposed:
        print(f'FAIL exposed jump cut at {t:.2f} s ({k}): put it under a cutaway or punch in '
              '(alternate framing, eyes on the same spot).')
    if short or exposed:
        return 3
    shortest = min((b - a) / fps for a, b, _, _ in shots) if shots else 0
    print(f'ok: {len(shots)} A-roll shots, shortest {shortest:.2f} s; {len(segs) - 1} joins hidden')
    return 0


def decode(path):
    import numpy as np
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-map', '0:a:0', '-ac', '1',
                          '-ar', str(SR), '-f', 'f32le', '-'], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32)


def _maps(a):
    """One full-file FFT for both gates. Keep 10 ms power too, for prep's valley dB."""
    import numpy as np
    w = int(WIN * SR)

    def power(x):
        x = x[:len(x) // w * w].reshape(-1, w)
        return (x * x).mean(1)

    spec = np.fft.rfft(a)
    spec[:int(HP_HZ * len(a) / SR)] = 0
    hf = np.fft.irfft(spec, len(a))
    del spec
    high = power(hf)
    del hf
    full = power(a)

    def quiet(p):
        rms = np.sqrt(p)
        return rms < QUIET * np.percentile(rms, FLOOR)

    def level(p):
        p = np.convolve(np.pad(p, SMOOTH // 2, mode='edge'), np.ones(SMOOTH) / SMOOTH, 'valid')
        db = 10 * np.log10(p + 1e-12)
        return db - np.percentile(db, FLOOR)

    return quiet(full) & quiet(high), np.maximum(level(full), level(high)), full


def loudness(a):
    """Smoothed dB above the floor, the louder of the two bands (so a trailing s counts)."""
    return _maps(a)[1]


_MAPS = {}


def audio_maps(path, cache=None):
    """Decode once per source revision. A missing, damaged or read-only cache is optional."""
    import numpy as np
    src = Path(path).resolve()
    st = src.stat()
    key = (str(src), st.st_size, st.st_mtime_ns, SR, WIN, HP_HZ, QUIET, FLOOR, SMOOTH)
    maps = _MAPS.get(key)
    if cache is not None:
        tag = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:24]
        dest = Path(cache) / f'edges-{tag}.npz'
    if maps is not None and (cache is None or dest.is_file()):
        return maps
    if cache is not None and maps is None:
        try:
            with np.load(dest, allow_pickle=False) as data:
                q, level, power = data['quiet'], data['level'], data['power']
                if (q.ndim == 1 and q.size and q.shape == level.shape == power.shape
                        and q.dtype == bool and level.dtype.kind == power.dtype.kind == 'f'
                        and np.isfinite(level).all() and np.isfinite(power).all()):
                    _MAPS[key] = q, level, power
                    return _MAPS[key]
        except (OSError, ValueError, EOFError, KeyError, TypeError, zipfile.BadZipFile):
            pass
    if maps is None:
        maps = _MAPS[key] = _maps(decode(str(src)))
    if cache is not None:
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            f = tempfile.NamedTemporaryFile(dir=dest.parent, delete=False)
            tmp = Path(f.name)
            try:
                with f:
                    np.savez(f, quiet=maps[0], level=maps[1], power=maps[2])
                tmp.replace(dest)
            finally:
                tmp.unlink(missing_ok=True)
        except OSError:
            pass                         # standalone QA may not be able to write beside the video
    return maps


def paused(level, q, k):
    """Is the sound near window k after a real pause? True silence may vary in level; a noisy pause
    must be flat. The smoothed onset is up to two windows from the raw one, and rising room tone can
    look like an onset, so take the whole run of raw silence around k."""
    if q is not None:
        for j in (k - 1, k, k + 1):
            if 0 <= j < len(q) and q[j]:
                a = b = j
                while a > 0 and q[a - 1] and j - a < PAUSE:
                    a -= 1
                while b + 1 < len(q) and q[b + 1] and b - j < PAUSE:
                    b += 1
                if b - a + 1 >= PAUSE:
                    return True
    calm = level[max(0, k - (PAUSE - SMOOTH + 1)):k]          # smoothing takes one window at each end
    return len(calm) == PAUSE - SMOOTH + 1 and max(calm) <= max(min(calm) + NEAR, STILL)


def reach(level, t, side, max_move=0.40, q=None):
    """Walk away from the kept words (side +1: an out-edge goes later; -1: an in-edge goes earlier)
    until the next sound starts: RISE dB over the lowest level so far. Returns (levels walked, start
    of the dip, its lowest level); an edge must never move past the levels walked."""
    k0 = round(t / WIN)
    if not 0 <= k0 <= len(level):
        return [], 0, None
    away = level[k0:] if side > 0 else level[:k0][::-1]
    steps = math.floor((max_move + side * (t - k0 * WIN)) / WIN + 1e-9)
    stop = min(len(away), steps + 1)
    # The move is bounded, but the evidence is not. Even a closure at the limit
    # may have a puff after it, and the next build must see the same consonant.
    scan = min(len(away), stop + PAUSE) if side > 0 else stop
    seen = away[:scan + BURST + HOLD] if side > 0 else away[:stop]
    start, low, d = 0, None, 0
    while d < scan:
        if low is not None and seen[d] > low + RISE:
            calm = max(low + NEAR, STILL)
            k = k0 + d
            # Judged on the pause itself, not on `low`, so the start of the search cannot change it.
            if side < 0 or paused(level, q, k):
                break
            back = next((j for j in range(d + 1, min(d + BURST, len(seen) - HOLD) + 1)
                         if max(seen[j:j + HOLD]) <= calm), None)
            if back is None:
                break
            if back >= stop:             # cannot keep the consonant inside the allowed move
                return [], 0, None
            start, low, d = back, seen[back], back
            continue
        if d < stop:
            low = seen[d] if low is None else min(low, seen[d])
        d += 1
    return seen[:min(d, stop)], start, low


def word_gap(level, t, side, max_move=0.40, walk=None, q=None):
    """The dip between two words that run together: where an edge with no true silence goes.

    Transcript times end a word early (a decaying vowel, a final s), so go to the nearest point
    before the next sound that is quiet or within NEAR dB of the dip's lowest level. Keeps more,
    never less. Returns source seconds (t itself when it is fine)."""
    seen, start, low = walk if walk is not None else reach(level, t, side, max_move, q)
    if low is None:
        return t
    d = next(i for i in range(start, len(seen)) if seen[i] <= max(low + NEAR, STILL))
    return t if d == 0 else round((round(t / WIN) + d * side) * WIN, 2)


def _candidate(q, level, t, side, limit, max_move, back):
    """Frame rounding may have put the bottom just inside the kept side. Look there too."""
    k = round(t / WIN)
    if side < 0 and k >= HOLD and q[k - HOLD:k].all():
        return 'silence', t, False       # already on silence: a click just inside must not hide it
    inside = min(back, max(0, k if side > 0 else len(q) - k))
    k -= side * inside
    origin = round(k * WIN, 2)
    walk = reach(level, origin, side, max_move + side * (t - origin), q)
    seen, start, low = walk
    for d in range(start, len(seen)):
        j = k + side * d
        i = j if side > 0 else j - HOLD
        if i >= 0 and i + HOLD <= len(q) and q[i:i + HOLD].all():
            kind, target = 'silence', round(j * WIN, 2)
            break
    else:
        target = word_gap(level, origin, side, walk=walk)
        dip = low is not None and low <= limit and any(
            max(seen[i:i + DIP_HOLD]) <= limit for i in range(start, len(seen) - DIP_HOLD + 1))
        kind = 'dip' if dip else 'run-together'
    if (target - t) * side <= 0 or target == origin:
        target = t
    return kind, target, start > inside


def segment_edges(q, level, a, b, sides, max_move, fps=None):
    """Silence or a sustained drop below this segment's voice, never past the next sound."""
    import numpy as np
    kept = level[max(0, round(a / WIN)):round(b / WIN)]
    limit = np.percentile(kept, 85) - DIP_DB if len(kept) else -math.inf
    back = math.ceil(1 / (fps * WIN)) if fps else 0
    edges = {}
    for key in sides:
        t, side = (a, -1) if key == 'in' else (b, 1)
        kind, target, final_puff = _candidate(q, level, t, side, limit, max_move, back)
        if fps and target != t and not final_puff:
            # A fresh 400 ms search can see a deeper dip beyond the original horizon.
            # Keep an already selected frame unless it would chop off a final consonant.
            for f in range(1, math.ceil(max_move * fps) + 1):
                prev = t - side * f / fps
                if not a < prev < b:
                    break
                prior, point, _ = _candidate(q, level, prev, side, limit, max_move, back)
                if point == prev or (prior == 'run-together' and kind != prior):
                    continue
                if 0 <= (t - point) * side * fps < 1:
                    kind, target = prior, t
                    break
        edges[key] = kind, target
    return edges


def check_edges(plan, path, fix, max_move, cache=None):
    bad, moved = 0, 0
    for n, s in enumerate(plan['spine'], 1):
        src = s.get('audio') or plan.get('audio')
        if not src:
            sys.exit(f'K{n:02d}: no "audio" on the segment or the plan')
        q, level, _ = audio_maps(src, cache)
        edges = segment_edges(q, level, s['in'], s['out'], ('in', 'out'), max_move)
        line = []
        for key, (kind, t) in edges.items():
            old = s[key]
            if kind == 'run-together':
                bad += 1
                line.append(f'{key} {old:8.2f} NO CLEAN EDGE: words run together; move the cut to a pause')
            elif t == old:
                line.append(f'{key} {old:8.2f} ok ({kind})')
            else:
                bad += 1
                line.append(f'{key} {old:8.2f} -> {t:.2f} ({kind}, {abs(t - old):.2f} s)')
                if fix:
                    s[key] = t
                    moved += 1
        print(f'K{n:02d}  ' + '   '.join(line))
    if fix and moved:
        with open(path, 'w') as f:
            json.dump(plan, f, indent=2)
            f.write('\n')
        print(f'wrote {moved} moved edges to {path}; run again to confirm')
    return 3 if bad else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('check', choices=['aroll', 'edges'])
    ap.add_argument('plan')
    ap.add_argument('--fix', action='store_true', help='edges: write clean moves into the plan')
    ap.add_argument('--max-move', type=float, default=0.40, help='edges: furthest move, s')
    a = ap.parse_args()
    plan = load(a.plan)
    if a.check == 'aroll':
        sys.exit(check_aroll(plan))
    sys.exit(check_edges(plan, a.plan, a.fix, a.max_move))


if __name__ == '__main__':
    main()
