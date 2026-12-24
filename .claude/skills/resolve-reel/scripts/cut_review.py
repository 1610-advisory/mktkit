"""Cut-by-cut review: the plan as a list a person can tap through, and the taps back into the plan.

`reel.py build` writes <stem>.cuts.json next to the video. The review page shows one row per cut
(keep, change, drop). `reel.py apply` puts the answer in edit.json: a dropped cut goes, everything
after it moves up, and what cannot be decided by a script (a "change" note) is handed to the editor.
"""
import hashlib
import json

MIN_PUNCH_S = 1.0          # what is left of a cutaway after a drop; shorter reads as a flash


class ApplyError(Exception):
    pass


def plan_id(edit):
    """Names one state of the plan. The answers must come back to the plan that was reviewed."""
    keep = {k: edit.get(k) for k in ('id', 'fps', 'clips', 'spine', 'punches', 'hook')}
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]


def cut_list(edit, plan, words):
    """words: {clip: [(start, end, word)]} in source seconds."""
    fps, rows = plan['fps'], []

    def said(clip, a, b):
        return ' '.join(w[2].strip() for w in words.get(clip, []) if a <= (w[0] + w[1]) / 2 < b)
    for s in plan['spine']:
        rows.append({'k': s['k'], 'kind': 'talk', 'at': round(s['rec_in'] / fps, 2),
                     'dur': round((s['rec_out'] - s['rec_in']) / fps, 2),
                     'text': said(s['clip'], s['src_in'] / fps, s['src_out'] / fps),
                     'label': 'Hook' if s['k'] == plan['hook'] else ''})
    for p in plan['punches']:
        rows.append({'k': p['k'], 'kind': 'picture', 'at': round(p['at'] / fps, 2), 'dur': round(p['len'] / fps, 2),
                     'text': p['shows'] or 'B-roll', 'label': ''})
    rows.sort(key=lambda r: (r['at'], r['kind'] != 'talk'))
    return {'schema': 'reel-cuts/1', 'plan': plan_id(edit), 'cuts': rows}


def _set_at(e, frame, fps):
    if 'at' in e:
        e['at'] = frame
    else:
        e['at_s'] = round(frame / fps, 4)


def apply(edit, plan, answers, reviewed):
    """Change `edit` in place. Returns (done, todo): sentences for the log, and notes for the editor."""
    if reviewed != plan_id(edit):
        raise ApplyError('edit.json is not the plan that was reviewed (cuts_plan is missing, or the plan changed since). '
                         'Use the plan of that version.')
    kinds = {s['k']: 'talk' for s in plan['spine']} | {p['k']: 'picture' for p in plan['punches']}
    bad = [a.get('k') for a in answers if a.get('k') not in kinds or a.get('action') not in ('keep', 'change', 'drop')]
    if bad:
        raise ApplyError(f'answers do not match the plan: {bad}')
    drop = {a['k'] for a in answers if a['action'] == 'drop'}
    todo = [{'k': a['k'], 'note': (a.get('note') or '').strip()} for a in answers if a['action'] == 'change']
    if not any(s['k'] not in drop for s in plan['spine']):
        raise ApplyError('every talking cut is dropped; nothing is left')
    if not drop:
        return [], todo
    fps, done = plan['fps'], []
    shape = {(_cam(e), _size(e)): {k: e[k] for k in POSITION if k in e} for e in edit['spine']}
    ks = [s['k'] for s in plan['spine']]                          # the plan names cuts the author left unnamed
    for k, e in zip(ks, edit['spine']):
        e.setdefault('k', k)
    for i, e in enumerate(edit.get('punches') or []):
        e.setdefault('k', f'P{i + 1}')
    gone = [s for s in plan['spine'] if s['k'] in drop]
    lost = [(s['rec_in'], s['rec_out']) for s in gone]
    # normalize() trims a cut that meets the next one of its take with a frame or two too many
    for a, b, e in zip(plan['spine'], plan['spine'][1:], edit['spine']):
        if b['k'] in drop and a['clip'] == b['clip'] and a['src_out'] == b['src_in']:
            e.update({'out': a['src_out']} if 'out' in e else {'out_s': round(a['src_out'] / fps, 6)})
    left = [s for s in plan['spine'] if s['k'] not in drop]
    for a, b in zip(left, left[1:]):
        n = a['src_out'] - b['src_in']
        if a['clip'] == b['clip'] and 0 < n <= 2:
            lost.append((a['rec_out'] - n, a['rec_out']))

    def moved(f):
        """Record frame -> new record frame, or None inside a dropped cut."""
        if any(s['rec_in'] <= f < s['rec_out'] for s in gone):
            return None
        return f - sum(b - a for a, b in lost if f >= b)      # a trimmed frame is the first of the next cut too

    # cutaways: each stays on the words it was laid over
    by_k, punches, spans = {p['k']: p for p in plan['punches']}, [], []      # spans: what still covers, old frames
    for e in edit.get('punches') or []:
        p = by_k[e['k']]
        if e['k'] in drop:
            done.append(f"dropped picture {e['k']}")
            continue
        at = moved(p['at'])
        if at is None:
            done.append(f"dropped picture {e['k']} with the words under it")
            continue
        end = min([a for a, _ in lost if p['at'] < a < p['at'] + p['len']], default=None)
        if end is not None:
            n = end - p['at']
            if n < MIN_PUNCH_S * fps:
                done.append(f"dropped picture {e['k']}: under {MIN_PUNCH_S:.0f} s of it was left")
                continue
            if 'len' in e:
                e['len'] = round(n * p['len_src'] / p['len'])
            else:
                e['dur_s'] = round(n / fps, 4)
            done.append(f"shortened picture {e['k']} to {n / fps:.1f} s")
        _set_at(e, at, fps)
        punches.append(e)
        spans.append((p['at'], end or p['at'] + p['len']))
    if edit.get('punches'):
        edit['punches'] = punches
    if gone:
        done += [f"dropped {s['k']} ({(s['rec_out'] - s['rec_in']) / fps:.1f} s)" for s in gone]
        edit['spine'] = [e for e in edit['spine'] if e['k'] not in drop]
        if (edit.get('hook') or {}).get('k') in drop:
            edit.pop('hook')
            done.append('the hook is gone: the cut now opens on the next line')

    # joins that show now: a new one, or one whose picture is gone
    spine, was = edit['spine'], {s['k']: s for s in plan['spine']}
    before = {e['k']: _size(e) for e in spine}
    for i in range(1, len(spine)):
        a, b = was[spine[i - 1]['k']], was[spine[i]['k']]
        cut = b['rec_in']
        new = a['rec_out'] != cut
        bared = any(p['at'] <= cut <= p['at'] + p['len'] for p in plan['punches']) and not any(x <= cut <= y for x, y in spans)
        if (new or bared) and not (a['clip'] == b['clip'] and a['src_out'] == b['src_in']):
            done += _hide_join(spine, i, shape)
    resized = {e['k'] for e in spine if _size(e) != before[e['k']]}
    dead = drop | (set(by_k) - {e['k'] for e in punches})
    for name in list(edit.get('edge_exceptions') or {}):
        if name.rsplit(' ', 1)[0] in dead:
            del edit['edge_exceptions'][name]
    _grade(edit, dead, moved, [(s['rec_in'], s['rec_out']) for s in plan['spine'] if s['k'] in resized])
    return done, todo


POSITION = ('shift_px', 'pan', 'tilt')


def _size(e):
    return 'tight' if e.get('framing', 'wide') in ('tight', 'punch', 'close-punch') else 'wide'


def _cam(e):
    return e.get('cam', e['clip'])


def _hide_join(spine, i, shape):
    """A drop can put two same-size shots of one take side by side (a visible jump). Swap wide and
    tight from there to the next camera; the tight ones take over the old tight ones' position."""
    a, b = spine[i - 1], spine[i]
    run = spine[i:next((n for n in range(i, len(spine)) if _cam(spine[n]) != _cam(b)), len(spine))]
    if _cam(a) != _cam(b) or _size(a) != _size(b) or any(e.get('zoom') for e in run):
        return []
    for e in run:
        new = 'wide' if _size(e) == 'tight' else 'tight'
        for k in POSITION:
            e.pop(k, None)
        e['framing'] = new
        e.update(shape.get((_cam(e), new), {}))
    return [f"swapped wide and tight from {b['k']} on, to hide the new join"]


def _grade(edit, dead, moved, resized):
    """Shots list cuts by name and stills by timeline frame: both move. A still that stays keeps the
    color of the last version; one is lost with its cut, or when the shot size changed around a face box."""
    shots, order, touched = (edit.get('grade') or {}).get('shots') or {}, {}, set()
    for name in list(shots):
        sh = shots[name]
        if sh.get('items'):
            touched |= {name} if dead & set(sh['items']) else set()
            sh['items'] = [k for k in sh['items'] if k not in dead]
            if not sh['items']:
                del shots[name]
                continue
        if isinstance(sh.get('stills'), dict):
            names, faces = list(sh['stills']), sh.get('faces')
            if isinstance(faces, list):                     # [[still number, box]]
                faces = {names[n]: box for n, box in faces}
            faces = faces or {}
            keep = {n: moved(f) for n, f in sh['stills'].items()
                    if moved(f) is not None and (faces.get(n, 'auto') == 'auto'
                                                 or not any(a <= f < b for a, b in resized))}
            sh['stills'] = keep
            order[name] = names
            if faces:
                sh['faces'] = {n: b for n, b in faces.items() if n in keep}
            for key in ('stills', 'faces'):                 # empty: the build picks a still and finds the face
                if not sh.get(key):
                    sh.pop(key, None)
    for sh in shots.values():                               # a wall match names a shot and one of its stills by number
        m = sh.get('match_wall')
        if not m or m.get('ref_shot') is None:
            continue
        names, left = order.get(m['ref_shot']), list((shots.get(m['ref_shot']) or {}).get('stills') or {})
        ref = names[m.get('ref_still', 0)] if names and m.get('ref_still', 0) < len(names) else None
        unsure = not names and m.get('ref_still', 0) and m['ref_shot'] in touched     # it numbers stills the build picks
        if m['ref_shot'] not in shots or (names and ref not in left) or unsure:
            sh.pop('match_wall')
            sh.setdefault('kind', 'punch')                  # still matched to a wall (the default one), not to a face
        elif names:
            m['ref_still'] = left.index(ref)
