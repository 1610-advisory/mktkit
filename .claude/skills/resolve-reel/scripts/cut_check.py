#!/usr/bin/env python3
"""Cut gates for a talking edit (see ../../../../references/edit-craft.md). Both routes.

Two checks on a cut plan (shape: ../resources/cut.example.json):

  aroll   Every visible A-roll shot holds at least min_aroll_s (default 3.0 s), and every
          spine join is hidden: under a cutaway, at a camera switch, or at a framing change
          (a punch-in). An exposed same-angle, same-framing join is a jump cut. Exit 3 on FAIL.

  edges   Every spine edge sits in true silence on the full-band 48 kHz audio AND on a
          >2.5 kHz band (the band that carries s, f and th, which 8 kHz energy maps miss).
          In-edges may only move earlier and out-edges only later (keep more, never less),
          up to --max-move s. Prints a proposal per edge; --fix writes the clean moves back
          into the plan. An edge with no silence in reach (two words run together) is
          reported: cut at the quietest 10 ms and give that clip a 1-frame audio fade.
          Exit 3 while any edge needs attention. `reel.py build` puts such a waived edge in the
          dip between the two words itself (word_gap): a waiver never keeps half a word.

Times: spine in/out are SOURCE seconds of that segment's audio; cutaways are RECORD
(timeline) seconds, with the spine starting at lead_s.

    python3 cut_check.py aroll cut.json
    python3 cut_check.py edges cut.json [--fix] [--max-move 0.40]

Needs ffmpeg on PATH; `edges` also needs numpy.
"""
import argparse
import json
import subprocess
import sys

SR = 48000
WIN = 0.01          # envelope window, s
QUIET = 4.0         # quiet = under QUIET x the file's noise floor, on both bands
HOLD = 6            # windows of quiet needed on the removed side (60 ms)
HP_HZ = 2500
RISE = 8.0          # dB over the dip that means the next word has started
NEAR = 3.0          # dB: close enough to the bottom of the dip
STILL = 8.0         # dB over the noise floor: already quiet, no need to go further
BURST = 15          # windows: the longest puff that ends a word (a released t, k or p, a final s)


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


def quiet_map(a):
    import numpy as np
    spec = np.fft.rfft(a)
    spec[:int(HP_HZ * len(a) / SR)] = 0
    hf = np.fft.irfft(spec, len(a))
    w = int(WIN * SR)

    def env(x):
        n = len(x) // w
        x = x[:n * w].reshape(n, w)
        return np.sqrt((x * x).mean(1))
    ef, eh = env(a), env(hf)
    return (ef < QUIET * np.percentile(ef, 8)) & (eh < QUIET * np.percentile(eh, 8))


def loudness(a):
    """Per 10 ms: dB above the noise floor, the louder of the full band and the >2.5 kHz band
    (so a trailing s, f or th still counts as the word), smoothed over 30 ms."""
    import numpy as np
    spec = np.fft.rfft(a)
    spec[:int(HP_HZ * len(a) / SR)] = 0
    hf = np.fft.irfft(spec, len(a))
    w = int(WIN * SR)

    def level(x):
        n = len(x) // w
        p = (x[:n * w].reshape(n, w) ** 2).mean(1)
        p = np.convolve(np.pad(p, 1, mode='edge'), np.ones(3) / 3, 'valid')
        db = 10 * np.log10(p + 1e-12)
        return db - np.percentile(db, 8)
    return np.maximum(level(a), level(hf))


def reach(level, t, side, max_move=0.40):
    """Walk away from the kept words (side +1: an out-edge goes later; -1: an in-edge goes earlier)
    until the next sound starts: RISE dB over the lowest level so far. Returns (levels walked, start
    of the dip, its lowest level); an edge must never move past the levels walked."""
    n, k0, seen = len(level), round(t / WIN), []
    for d in range(int(round(max_move / WIN)) + 1):
        k = k0 + d * side if side > 0 else k0 - d - 1       # the window on the removed side
        if not 0 <= k < n:
            break
        seen.append(float(level[k]))
    start, low, d = 0, None, 0
    while d < len(seen):
        if low is not None and seen[d] > low + RISE:
            # A short puff with quiet after it is a final s or a released t, k or p: still this word.
            # The first sound of the next word has that word right behind it.
            calm = max(low + NEAR, STILL)
            back = next((j for j in range(d, min(d + BURST, len(seen) - HOLD))
                         if max(seen[j:j + HOLD]) <= calm), None)
            if side < 0 or back is None:
                return seen[:d], start, low
            start, low, d = back, seen[back], back
            continue
        low = seen[d] if low is None else min(low, seen[d])
        d += 1
    return seen, start, low


def word_gap(level, t, side, max_move=0.40):
    """The dip between two words that run together: where an edge with no true silence goes.

    Transcript times end a word early (a decaying vowel, a final s), so go to the nearest point
    before the next sound that is quiet or within NEAR dB of the dip's lowest level. Keeps more,
    never less. Returns source seconds (t itself when it is fine)."""
    seen, start, low = reach(level, t, side, max_move)
    if low is None:
        return t
    d = next(i for i in range(start, len(seen)) if seen[i] <= max(low + NEAR, STILL))
    return t if d == 0 else round((round(t / WIN) + d * side) * WIN, 2)


def check_edges(plan, path, fix, max_move):
    maps, bad, moved = {}, 0, 0
    for n, s in enumerate(plan['spine'], 1):
        src = s.get('audio') or plan.get('audio')
        if not src:
            sys.exit(f'K{n:02d}: no "audio" on the segment or the plan')
        if src not in maps:
            a = decode(src)
            maps[src] = quiet_map(a), loudness(a)
        q, level = maps[src]

        def clean(k, side):             # side -1: quiet before an in-edge; +1: quiet after an out-edge
            if k - HOLD < 0 or k + HOLD > len(q):
                return False
            return bool(q[k - HOLD:k].all() if side < 0 else q[k:k + HOLD].all())

        def find(t, side):
            k0 = round(t / WIN)
            if clean(k0, side):
                return round(k0 * WIN, 2), 0.0
            for d in range(len(reach(level, t, side, max_move)[0])):     # never over another word
                if clean(k0 + d * side, side):
                    return round((k0 + d * side) * WIN, 2), round(d * WIN, 2)
            return None, None

        line = []
        for key, side, word in (('in', -1, 'earlier'), ('out', 1, 'later')):
            t, d = find(s[key], side)
            if t is None:
                bad += 1
                line.append(f'{key} {s[key]:8.2f} NO CLEAN EDGE: quietest 10 ms + 1-frame audio fade')
            elif d == 0:
                line.append(f'{key} {s[key]:8.2f} ok')
            else:
                bad += 1
                line.append(f'{key} {s[key]:8.2f} -> {t:.2f} ({word} {d:.2f})')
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
