"""Cut-by-cut review: the plan as a list a person can tap through, and the taps back into the plan.

`reel.py build` writes <stem>.cuts.json next to the video. The review page shows one row per cut
(keep, change, drop). `reel.py apply` puts the answer in edit.json: a dropped cut goes, everything
after it moves up, and what cannot be decided by a script (a "change" note) is handed to the editor.
"""
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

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


def frozen_path(job):
    media = job.get('media') or []
    if media and media[0].get('source'):
        return Path(media[0]['source']).with_suffix('.plan.json')


def read_frozen(path, job):
    if not path:
        raise ApplyError('missing media[0].source: cannot locate the frozen <stem>.plan.json')
    if not path.is_file():
        raise ApplyError(f'missing frozen plan {path}; older builds need the plan of that version')
    frozen = json.loads(path.read_text())
    if (frozen.get('schema') != 'reel-plan/1' or not frozen.get('edit')
            or frozen.get('plan') != plan_id(frozen['edit'])
            or (('cuts' in job or 'cuts_plan' in job) and job.get('cuts_plan') != frozen['plan'])):
        raise ApplyError(f'{path} is not the plan that was reviewed; check cuts_plan and the frozen file')
    return frozen


def data(value):
    """One labeled JSON string even if a reviewer pasted markup, controls or line separators."""
    return 'DATA: ' + json.dumps(value, ensure_ascii=True)


def geometry(probes):
    """Enough to replay normalization after the source is no longer open."""
    return {cid: {k: info[k] for k in ('fps', 'display') if k in info} for cid, info in probes.items()}


def owners(edit, plan=None):
    """An item override wins over a shot list, then the clip's own shot is the fallback."""
    names = {}
    for n, sh in ((edit.get('grade') or {}).get('shots') or {}).items():
        for k in sh.get('items') or []:
            names.setdefault(k, n)
    out = {}
    for group, prefix in (('spine', 'K'), ('punches', 'P')):
        for i, e in enumerate((plan or edit).get(group) or []):
            k = e.get('k') or f'{prefix}{i + 1}'
            out[k] = e.get('grade') or names.get(k, e['clip'])
    return out


def normalized(edit, probes):
    """Use the renderer's defaults and frame rounding. No probing or baking old photos."""
    # reel.cut_review supplies its normalizer; direct script imports use the sibling module.
    normalizer = globals().get('normalize')
    if normalizer is None:
        from reel import normalize as normalizer
    clips = edit['clips']
    geometry = {cid: (probes or {}).get(cid, {}) for cid in clips}
    return normalizer({**edit, 'clips': dict.fromkeys(clips, 'source')}, 'edit.json', probes=geometry)


def settled_edges(frozen, edit, plan):
    """Only the same named, previously checked audio boundary can keep a classification."""
    kinds = frozen.get('edge_kinds')
    if not kinds:
        return {}

    def media(clip):
        return (clip, clip) if isinstance(clip, str) else (clip['path'], clip.get('audio') or clip['path'])

    old = frozen['edit']
    prior = normalized(old, frozen.get('probes', plan['probes']))
    before = {s['k']: s for s in prior['spine']}
    edges = {}
    for s in plan['spine']:
        k, cid = s['k'], s['clip']
        if k not in before or before[k]['clip'] != cid or media(edit['clips'][cid]) != media(old['clips'][cid]):
            continue
        for side in ('in', 'out'):
            name = f'{k} {side}'
            if name not in kinds or name in prior['continuous'] or name in plan['continuous']:
                continue
            if s['src_' + side] == before[k]['src_' + side]:
                edges[name] = kinds[name]
    return edges


def effective(e, group, clip, fps, gain, snapshot, owner):
    """The rendered cut, not the spelling of its defaults or the solver's diagnostics."""
    talk, k = group == 'spine', e['k']
    cut = {'kind': group, 'clip': e['clip'], 'path': clip if isinstance(clip, str) else clip['path'], 'fps': fps,
           'in': e['src_in'], 'out': e['src_out'] if talk else e['src_in'] + e['len_src'],
           'at': e['rec_in'] if talk else e['at'], 'len': e['rec_out'] - e['rec_in'] if talk else e['len'],
           'zoom': e['zoom'], 'pan': e['pan'], 'tilt': e['tilt'], 'rotation': e['rotation'], 'pip': e.get('pip')}
    if talk:
        cut['gain_db'] = gain if e['gain_db'] is None else float(e['gain_db'])
        fades = snapshot.get('fades', {}).get(k)
        if fades is None:
            fades = e['fades']
            if not e['explicit_fades']:
                for i, side in enumerate(('in', 'out')):
                    if snapshot.get('edge_kinds', {}).get(f'{k} {side}') in ('dip', 'waived'):
                        fades[i] = max(1, fades[i])
        cut['fades'] = fades
    if owner is not None:
        cdl = snapshot['cdl'].get(owner[k])
        cut['grade'] = None if not cdl or k in snapshot.get('bypassed', []) else (
            cdl['slope'], cdl['offset'], cdl['sat'])
    return cut


def index(edit, probes=None, gain=4.0, snapshot=None, color=False):
    snapshot = snapshot or {}
    plan = normalized(edit, snapshot.get('probes', probes))
    gain = float(edit.get('voice_gain_db', snapshot.get('voice_gain_db', gain)))
    owner = owners(edit, plan) if color else None
    cuts = {e['k']: effective(e, group, edit['clips'][e['clip']], plan['fps'], gain, snapshot, owner)
            for group in ('spine', 'punches') for e in plan[group]}
    # A picture belongs to a spoken source frame. A ripple moves that frame in the
    # timeline; a retime moves the picture to different speech. Both tracks are sorted.
    i = 0
    for p in plan['punches']:
        while p['at'] >= plan['spine'][i]['rec_out']:
            i += 1
        s = plan['spine'][i]
        frame = s['src_in'] + p['at'] - s['rec_in']
        cuts[p['k']]['anchor'] = (s['k'], cuts[s['k']]['path'], frame)
    return cuts


def compare(old_edit, new_edit, probes=None, gain=4.0, baseline=None, current=None, *, local=False):
    """Match exact source spans before names. An edit may change an edge but not steal another cut."""
    baseline, current = baseline or {}, current or {}
    color = 'cdl' in baseline and 'cdl' in current
    old = index(old_edit, probes, gain, baseline, color)
    new = index(new_edit, probes, gain, current, color)

    def sources(cuts):
        found = defaultdict(list)
        for k, c in cuts.items():
            found[(c['kind'], c['path'], c['in'], c['out'])].append(k)
        return found

    before, after = sources(old), sources(new)
    pairs = {}
    for span in before.keys() & after.keys():
        left, right = before[span], after[span]
        if len(left) == len(right) == 1:
            pairs[left[0]] = right[0]
        elif left == right or set(left) > set(right) or set(right) > set(left):
            # A repeated hook can lose a copy or have one edge trimmed without renumbering.
            pairs.update((k, k) for k in set(left) & set(right))
        else:
            raise ApplyError(f'ambiguous renumbering: {left} -> {right}; keep the reviewed cut names')
    unused = new.keys() - pairs.values()
    for k in old.keys() - pairs.keys():
        if k in unused:
            if old[k]['kind'] != new[k]['kind']:
                raise ApplyError(f'{k} changed cut kind; a picture and a talking cut need separate names')
            pairs[k] = k
            unused.remove(k)
        elif k in new:
            raise ApplyError(f'ambiguous renumbering at {k}; keep the reviewed cut names')
    if unused & old.keys():
        raise ApplyError(f'ambiguous renumbering: {sorted(unused & old.keys())}; keep the reviewed cut names')
    delta = {k: 'new' for k in unused}
    details = {}
    master = local and old_edit.get('voice_gain_db') != new_edit.get('voice_gain_db')
    if local:
        # The gate's automatic fade is audible on the page, but is not the editor's answer.
        authored = [{s.get('k') or f'K{i + 1}': s['fades'] for i, s in enumerate(doc['spine']) if 'fades' in s}
                    for doc in (old_edit, new_edit)]
    for k, a in old.items():
        if k not in pairs:
            delta[k] = 'gone'
            continue
        b = new[pairs[k]]
        if 'anchor' in a:
            seg, path, frame = a['anchor']
            a['anchor'] = (pairs.get(seg), path, frame)
        fields = {f for f in a if f != 'at' and a[f] != b[f]}
        if a['kind'] == 'spine':
            fields.discard('len')        # it follows from in and out: a gate move on one end must not prove a trim on the other
        if local and 'fades' in fields and authored[0].get(k) == authored[1].get(pairs[k]):
            fields.remove('fades')
        if master and 'gain_db' in fields:
            # A master gain change is one piece-level ask. Never rewrite the reviewed gain:
            # first compare the actual levels, then discount only a change inherited from the master.
            if (a['gain_db'] == float(old_edit.get('voice_gain_db', baseline.get('voice_gain_db', gain)))
                    and b['gain_db'] == float(new_edit.get('voice_gain_db', current.get('voice_gain_db', gain)))):
                fields.remove('gain_db')
        if fields:
            details[k] = fields
            delta[k] = 'changed'
        else:
            delta[k] = 'same' if a['at'] == b['at'] else 'moved'
    return delta, pairs, details


def changes(old_edit, new_edit, probes=None, gain=4.0, baseline=None):
    return compare(old_edit, new_edit, probes, gain, baseline)[0]


def join_swaps(old_edit, edit, asked, probes, gain=4.0):
    """Only allow a wide/tight run that hides a new join, without an independent zoom edit."""
    old, new = index(old_edit, probes, gain), index(edit, probes, gain)
    order = [s.get('k') or f'K{i + 1}' for i, s in enumerate(edit['spine'])]
    previous_items = {s.get('k') or f'K{i + 1}': s for i, s in enumerate(old_edit['spine'])}
    previous = dict(zip(list(previous_items)[1:], previous_items))
    allowed = set()
    for i, k in enumerate(order[1:], 1):
        left = order[i - 1]
        if k not in previous_items or left not in old:
            continue
        a, b = edit['spine'][i - 1:i + 1]
        if _cam(a) != _cam(b) or _size(a) == _size(b) or _size(b) == _size(previous_items[k]):
            continue
        if b.get('zoom') or previous_items[k].get('zoom'):
            continue
        if old[k] != {**new[k], 'zoom': old[k]['zoom'], 'at': old[k]['at']}:
            continue
        if left in asked or left in allowed or previous.get(k) in asked:
            allowed.add(k)
    return allowed


def mark_changes(sheet, old_edit, edit, probes=None, previous=None, built=None):
    gain = (built or {}).get('voice_gain_db', 4.0)
    delta, pairs, _ = compare(old_edit, edit, probes, gain, previous, built)
    origin = {now: old for old, now in pairs.items()}
    for row in sheet['cuts']:
        k = row['k']
        was = origin.get(k, k)
        status = delta[was]
        if status in ('changed', 'new'):
            row['changed'] = status
    sheet['gone'] = sum(v == 'gone' for v in delta.values())


def _check_sources(edit, plan, answers, frozen, path):
    old = index(frozen['edit'], frozen.get('probes', plan.get('probes')))
    new = index(edit, plan.get('probes'))
    bad = []
    for a in answers:
        k = a.get('k')
        if (k not in old or k not in new
                or any(old[k][f] != new[k][f] for f in ('kind', 'clip', 'path', 'fps'))
                or any(abs(old[k][f] - new[k][f]) > 2 for f in ('in', 'out'))):
            bad.append(k)
    if bad:
        raise ApplyError(f'cuts differ or are missing: {bad}; use the edit in the frozen plan {path}')


def note_text(job):
    # comment repeats the taps in prose. Never turn that prose into more asks.
    return job.get('note') or ('' if job.get('cuts') else job.get('comment') or '')


_MOMENT = r'(?:\d+:[0-5]\d(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:seconds?|secs?|s))'
_TIME = re.compile(rf'(?<![\w:])({_MOMENT}|\d+(?=\s*(?:[-–—]|to)\s*{_MOMENT}))\b'
                   rf'(?:\s*(?:[-–—]|to|through)\s*({_MOMENT})\b)?', re.I)
_PIECE = re.compile(r'\b(covers?|captions?|music|soundtrack|thumbnail)\b', re.I)


def _seconds(s):
    minutes, _, seconds = s.rpartition(':')
    return 60 * int(minutes or 0) + float(re.match(r'[\d.]+', seconds)[0])


def _tokens(text):
    return re.findall(r"\w+(?:'\w+)?", text.lower().replace('’', "'"))


def caption_only(job):
    lines = [s for s in re.split(r'[\r\n]+|(?<=[.!?])\s+', note_text(job).strip()) if s.strip()]
    return not job.get('cuts') and bool(lines) and all(
        re.search(r'\bcaptions?\b', s, re.I) and not re.search(r'\b(cover|music|thumbnail|soundtrack)\b', s, re.I)
        for s in lines)


def match_note(text, rows):
    """Resolve explicit references first. A repeated phrase is evidence, not a drop command."""
    if not text.strip():
        return []
    talk = [r for r in rows if r['kind'] == 'talk']
    names = {r['k'].lower(): r['k'] for r in rows}
    words, phrases = defaultdict(set), defaultdict(set)
    for r in talk:
        tokens = _tokens(r['text'])
        for w in tokens:
            words[w].add(r['k'])
        for triple in zip(tokens, tokens[1:], tokens[2:]):
            phrases[triple].add(r['k'])

    carried = re.compile(r'^(?:from\s+v|version\s+)\d+\b', re.I)

    def match(line):
        older = carried.match(line)
        piece = _PIECE.search(line)
        if piece:
            return [], f'whole piece ({piece[0].lower()})'
        keys = [] if older else [names[k] for k in re.findall(r'[\w.-]+', line.lower().rstrip('.')) if k in names]
        if keys:
            return list(dict.fromkeys(keys)), 'cut name'
        # A carried draft is one line even if the owner typed several sentences.
        # Only unique speech survives a recut. Even an exact time belongs to the old timeline.
        if older:
            quote = re.search(r'["“](.*?)["”]', line)
            if quote:
                phrase = ' '.join(_tokens(quote[1]))
                found = [r['k'] for r in talk if f' {phrase} ' in ' ' + ' '.join(_tokens(r['text'])) + ' ']
                if len(found) == 1 and len(phrase.split()) >= 3:
                    return found, 'words carried from an older version'
            return [], 'whole piece (no unique speech from older version)'
        hits = []
        for m in _TIME.finditer(line):
            a, b = _seconds(m[1]), _seconds(m[2]) if m[2] else None
            choices = [r for r in rows if a < r['at'] + r['dur']
                       and (r['at'] <= a if b is None else r['at'] < b)]
            if re.search(r'\b(picture|b-roll|cutaway)\b', line, re.I):
                choices = [r for r in choices if r['kind'] == 'picture']
            if not choices or (b is not None and b <= a):
                return [], f'whole piece (no match at {m[0]})'
            if b is None and len(choices) > 1:
                return [], f'whole piece (ambiguous time {m[0]})'
            hits.extend(r['k'] for r in choices)
        if hits:
            return list(dict.fromkeys(hits)), 'reviewed time'
        if talk and not older:
            refs = []
            if re.search(r'\bhook\b', line, re.I):
                refs.append(next((r for r in talk if r.get('label') == 'Hook'), talk[0]))
            if re.search(r'\b(opening|first line)\b', line, re.I):
                refs.append(talk[0])
            if re.search(r'\b(the end|last line|ending)\b', line, re.I):
                refs.append(talk[-1])
            if refs:
                return list(dict.fromkeys(r['k'] for r in refs)), 'position in reviewed cut'
        tokens = _tokens(line)
        groups = [phrases[t] for t in zip(tokens, tokens[1:], tokens[2:]) if t in phrases]
        why = 'spoken phrase'
        if not groups:
            common = {'this', 'that', 'there', 'here', 'with', 'what', 'from', 'when', 'about', 'have',
                      'your', 'just', 'more', 'make', 'change', 'please', 'start', 'after', 'before', 'line'}
            groups = [words[w] for w in tokens if w in words and len(w) >= 3 and w not in common
                      and w not in {'the', 'and', 'for', 'you', 'but', 'was', 'are', 'can', 'our', 'how', 'cut', 'out'}]
            why = 'distinctive spoken word'
        if groups:
            shared = set.intersection(*groups)
            if len(shared) == 1:
                return list(shared), why
            return [], f'whole piece (ambiguous {why})'
        return [], 'whole piece (no match)'

    out = []
    for paragraph in text.strip().splitlines():
        lines = [paragraph] if carried.match(paragraph.strip()) else re.split(r'(?<=[.!?])\s+', paragraph)
        for line in lines:
            if line.strip():
                keys, why = match(line.strip())
                out.append({'text': line.strip(), 'cuts': keys, 'why': why})
    return out


def suggestions(job, path, make_sheet):
    text = note_text(job)
    if not text.strip():
        return []
    cuts = path.with_name(path.name.removesuffix('.plan.json') + '.cuts.json') if path else None
    sheet = json.loads(cuts.read_text()) if cuts and cuts.is_file() else make_sheet()
    if job.get('cuts_plan') and job['cuts_plan'] != sheet['plan']:
        raise ApplyError(f'cut list does not match the reviewed plan: {cuts}')
    notes = match_note(text, sheet['cuts'])
    for n in notes:
        if n['cuts']:
            print(f"  candidate {', '.join(n['cuts'])} ({n['why']}): {data(n['text'])}")
        else:
            print(f"  {n['why']}; note on the whole piece: {data(n['text'])}")
    return notes


def _set_at(e, frame, fps):
    if 'at' in e:
        e['at'] = frame
    else:
        e['at_s'] = round(frame / fps, 4)


def apply(edit, plan, answers, reviewed, frozen=None, path=None):
    """Change `edit` in place. Returns (done, todo): sentences for the log, and notes for the editor."""
    if answers and reviewed != plan_id(edit):
        if not frozen or reviewed != frozen['plan']:
            raise ApplyError('edit.json is not the plan that was reviewed. Include media[0].source and cuts_plan '
                             f'to check the tapped cuts against {path or "<stem>.plan.json"}.')
        _check_sources(edit, plan, answers, frozen, path)
        print('  plan changed; tapped cuts still match within two source frames. Applying to the current plan.')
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
    # Where the take ran on into a dropped cut there was no edge, so nobody chose a pause there. The owner's
    # drop decides that place: it may cut between two words that run together.
    for a, b in zip(plan['spine'], plan['spine'][1:]):
        if a['clip'] == b['clip'] and a['src_out'] == b['src_in'] and (a['k'] in drop) != (b['k'] in drop):
            name = f"{b['k']} in" if a['k'] in drop else f"{a['k']} out"
            edit['edge_exceptions'] = {**(edit.get('edge_exceptions') or {})}
            edit['edge_exceptions'].setdefault(name, RAN_ON)
    _grade(edit, dead, moved, [(s['rec_in'], s['rec_out']) for s in plan['spine'] if s['k'] in resized])
    return done, todo


RAN_ON = 'the words ran on into a cut that the owner dropped'
POSITION = ('shift_px', 'pan', 'tilt')


def _size(e):
    return 'tight' if e.get('framing', 'wide') in ('tight', 'punch', 'close-punch') else 'wide'


def _cam(e):
    return e.get('cam', e['clip'])


def _hide_join(spine, i, shape):
    """A drop can put two same-size shots of one take side by side (a visible jump). Swap wide and
    tight on the side of the join with fewer cuts, up to the next camera: every swapped cut looks
    different to the owner and is drawn again. The new tight ones take the old tight ones' position."""
    a, b = spine[i - 1], spine[i]
    if _cam(a) != _cam(b) or _size(a) != _size(b):
        return []
    left = next((n + 1 for n in range(i - 1, -1, -1) if _cam(spine[n]) != _cam(a)), 0)
    right = next((n for n in range(i, len(spine)) if _cam(spine[n]) != _cam(b)), len(spine))
    runs = [r for r in (spine[i:right], spine[left:i]) if not any(e.get('zoom') for e in r)]
    if not runs:
        return []
    run = min(runs, key=len)
    for e in run:
        new = 'wide' if _size(e) == 'tight' else 'tight'
        for k in POSITION:
            e.pop(k, None)
        e['framing'] = new
        e.update(shape.get((_cam(e), new), {}))
    names = run[0]['k'] + (f" to {run[-1]['k']}" if len(run) > 1 else '')
    return [f'swapped wide and tight on {names}, to hide the new join']


def _grade(edit, dead, moved, resized):
    """Shots list cuts by name and stills by timeline frame: both move. A still that stays keeps the
    color of the last version; one is lost with its cut, or when the shot size changed around a face box."""
    shots, order, touched = (edit.get('grade') or {}).get('shots') or {}, {}, set()
    if not shots:
        return
    used = set(owners(edit).values())
    for name in list(shots):
        sh = shots[name]
        if name not in used:
            del shots[name]
            continue
        if sh.get('items'):
            if dead.intersection(sh['items']):
                touched.add(name)
            sh['items'] = [k for k in sh['items'] if k not in dead]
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
