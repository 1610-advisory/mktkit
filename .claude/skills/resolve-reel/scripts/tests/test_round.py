"""Review a synthetic timeline with a file-backed CLI. No renderer, footage or page."""
import copy
import importlib.util
import json
import shlex
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location('reel', Path(__file__).resolve().parents[1] / 'reel.py')
reel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reel)
cr = reel.cut_review()

CLI = '''import json, sys
from pathlib import Path
folder = Path(__file__).parent
job = folder / 'job.json'
j = json.loads(job.read_text())
cmd = sys.argv[1]
args = {}
rest = iter(sys.argv[2:])
for token in rest:
    key, sep, value = token.partition('=')
    if key in ('--ask', '--editor'):
        assert sep
    args[key] = value if sep else next(rest)
assert args['--client'] == j['client']
if cmd == 'jobs':
    print(json.dumps(dict(j, id='other')))
elif cmd == 'claim':
    assert j['state'] == 'open' and args['--job'] == j['id']
    if j.get('busy'):
        sys.exit('claim refused')
    j.update(state='in-edit', claimed_by=args['--editor'])
elif cmd == 'submit':
    assert j['state'] == 'in-edit' and j['claimed_by'] == args['--editor']
    assert args['--job'] == j['id']
    assert args['--code'] == j['code'] and Path(args['--media']).is_file()
    if j.get('offline'):
        sys.exit('submit refused')
    j.update(state='done', submitted=args)
else:
    sys.exit('unexpected command')
if cmd != 'jobs':
    job.write_text(json.dumps(j))
print(json.dumps(j, ensure_ascii=False))
'''


def read(path):
    return json.loads(path.read_text())


def put(path, **updates):
    reel.write_json(path, {**read(path), **updates})


@pytest.fixture
def piece(tmp_path, monkeypatch):
    monkeypatch.setattr(reel, 'ensure_python', lambda: None)
    monkeypatch.setattr(reel, 'probe', lambda path: {'fps': 30})
    clip = tmp_path / 'take.mp4'
    clip.touch()
    words = {'C': [(i, i + .4, word, False) for i, word in enumerate(
        'in the blue room we chose oak doors in the blue room'.split())]}
    monkeypatch.setattr(reel, 'spoken', lambda plan, work: words)
    ep, job = tmp_path / 'edit.json', tmp_path / 'job.json'
    edit = {'id': 'piece', 'fps': 30, 'clips': {'C': {'path': str(clip)}}, 'hook': {'k': 'S1'},
            'out_dir': 'renders', 'cover_text': 'Blue room',
            'spine': [{'k': f'S{i+1}', 'clip': 'C', 'in': i * 120, 'out': (i + 1) * 120} for i in range(3)]}
    reel.write_json(ep, edit)
    master = tmp_path / 'renders' / 'piece_v4.mp4'
    master.parent.mkdir()
    master.touch()
    plan = reel.normalize(edit, ep)
    frozen = {'schema': 'reel-plan/1', 'plan': cr.plan_id(edit), 'edit_path': str(ep), 'style': str(tmp_path / 'style.json'),
              'version': 'v4', 'route': 'ffmpeg', 'output_res': '2160x3840', 'edit': edit}
    reel.write_json(tmp_path / 'style.json', {})
    reel.write_json(master.with_suffix('.plan.json'), frozen)
    reel.write_json(master.with_suffix('.cuts.json'), cr.cut_list(edit, plan, words))
    reel.write_json(job, {'id': 'A-v2', 'client': 'demo', 'code': 'A', 'version': 2, 'next_version': 3,
                          'state': 'open', 'media': [{'source': str(master)}], 'cuts_plan': frozen['plan'],
                          'cuts': [{'k': 'S1', 'action': 'drop'}], 'comment': 'Drop S1', 'caption': 'keep this'})
    cli = tmp_path / 'review cli.py'
    cli.write_text(CLI)
    args = ['round', '--review', shlex.join([sys.executable, str(cli)]), '--client', 'demo', '--job', 'A-v2']
    ctx = SimpleNamespace(ep=ep, job=job, master=master, builds=[], code=0, folder=tmp_path / 'round-A-v2',
                          run=lambda *extra: reel.main([*args, *extra]))

    def build(a):
        ctx.builds.append(a)
        if ctx.code:
            return ctx.code
        doc = read(ep)
        plan = reel.normalize(doc, ep)
        if getattr(ctx, 'gate', False):
            gates = reel.run_gates(plan, tmp_path, settled=a.settled)
            if gates['moved']:
                reel.write_back(doc, ep, plan)
        if doc.get('grade'):
            reel.grade_shots(doc, plan)
        video = master.with_name(f'piece_{a.version}.mp4')
        video.touch(exist_ok=False)
        sheet = cr.cut_list(doc, plan, words)
        built = {**a.reviewed, 'edit': doc, 'plan': sheet['plan'], 'version': a.version,
                 'probes': cr.geometry(plan['probes'])}
        if getattr(ctx, 'gate', False):
            built['edge_kinds'] = gates['edge_kinds']
            built['fades'] = {s['k']: s['fades'] for s in plan['spine']}
        cr.mark_changes(sheet, a.previous_edit, doc, plan['probes'], a.reviewed, built)
        reel.write_json(video.with_suffix('.cuts.json'), sheet)
        reel.write_json(video.with_suffix('.plan.json'), built)
        reel.write_json(tmp_path / f'build-{a.version}.json', {'round_job': a.round_job, 'status': 'ok',
                                                           'cuts': str(video.with_suffix('.cuts.json'))})
        return 0

    monkeypatch.setattr(reel, 'cmd_build', build)
    return ctx


@pytest.fixture
def grade(piece, tmp_path, monkeypatch):
    exports, solves = [], []

    def export(frames, folder):
        exports.append(set(frames))
        for n in frames:
            (folder / f'di_{n}.tif').touch()

    def solve(path, style_path, **kw):
        shots = read(path)['shots']
        solves.append(list(shots))
        for shot in shots.values():
            if 'match_wall' in shot:
                assert shot['match_wall']['ref_shot'] in shots
        return {n: {'slope': 1 + len(solves) / 10, 'offset': [.001, -.002, .003], 'sat': .85} for n in shots}

    monkeypatch.setattr(reel, 'grade_solve_mod', lambda: SimpleNamespace(solve=solve))
    monkeypatch.setattr(reel, 'bars', lambda path: False)
    monkeypatch.setattr(reel, 'detect_face', lambda path: [10, 20, 50, 70])

    def render(doc, previous=None, **settings):
        return reel.solve_grade(doc, reel.normalize(doc, piece.ep), {'resolve': {'grade': settings}},
                                str(tmp_path / 'style.json'), SimpleNamespace(export_stills=export),
                                tmp_path / 'cache', False, previous)

    return SimpleNamespace(render=render, exports=exports, solves=solves)


def freeze_grade(piece, edit, result):
    reel.write_json(piece.ep, edit)
    plan = cr.plan_id(edit)
    put(piece.master.with_suffix('.plan.json'), edit=edit, plan=plan,
        cdl=result['cdl'], solved_for=result['solved_for'])
    put(piece.master.with_suffix('.cuts.json'), plan=plan)
    put(piece.job, cuts_plan=plan)


def test_drop_keeps_reviewed_color_without_an_export(piece, grade):
    edit = read(piece.ep)
    original = grade.render(edit)
    freeze_grade(piece, edit, original)
    assert piece.run('--no-submit') == 0
    current = read(piece.ep)
    kept = grade.render(current, piece.builds[0].previous_grade)
    assert kept['cdl'] == original['cdl'] and kept['kept'] == ['C']
    assert grade.solves == [['C']] and grade.exports == [{'C_1', 'C_2'}]
    # Without a round the new first and middle frames still trigger a normal solve.
    assert grade.render(current)['cdl'] != original['cdl']


def test_editor_grade_change_solves_only_that_shot(piece, grade):
    edit = read(piece.ep)
    edit['grade'] = {'shots': {'X': {'items': ['S1', 'S2']}, 'Y': {'items': ['S3']}}}
    original = grade.render(edit)
    freeze_grade(piece, edit, original)
    put(piece.job, cuts=[*read(piece.job)['cuts'], {'k': 'S2', 'action': 'change', 'note': 'warmer and closer'}])
    assert piece.run() == 10
    doc = read(piece.ep)
    doc['grade']['shots']['X']['manual_wb'] = [1.02, 1, .96]
    doc['spine'][0]['zoom'] = 1.1
    reel.write_json(piece.ep, doc)
    assert piece.run('--no-submit') == 0
    after = grade.render(doc, piece.builds[0].previous_grade)
    assert grade.solves == [['X', 'Y'], ['X']] and grade.exports[-1] == {'X_1'}
    assert after['cdl']['Y'] == original['cdl']['Y'] and after['cdl']['X'] != original['cdl']['X']


def test_automatic_still_bookkeeping_does_not_request_a_solve(piece, grade):
    edit = read(piece.ep)
    edit['grade'] = {'shots': {'X': {'items': ['S1', 'S2', 'S3'], 'stills': {'a': 50, 'b': 180}}}}
    original = grade.render(edit)
    freeze_grade(piece, edit, original)
    assert piece.run('--no-submit') == 0
    current = read(piece.ep)
    assert current['grade']['shots']['X']['stills'] == {'b': 60}
    after = grade.render(current, piece.builds[0].previous_grade)
    assert after['cdl'] == original['cdl'] and grade.solves == [['X']]


@pytest.mark.parametrize('change', ['style', 'input', 'clip', 'look'])
def test_new_solve_inputs_invalidate_reviewed_color(piece, grade, tmp_path, change):
    edit = read(piece.ep)
    look = tmp_path / 'look.json'
    look.write_text('{"contrast": 1}')
    settings = {'face_ire': 55, 'look_profile': str(look)}
    original = grade.render(edit, **settings)
    if change == 'style':
        settings['face_ire'] = 60
    elif change == 'input':
        edit['clips']['C']['input'] = 'Rec.709 Gamma 2.4'
    elif change == 'clip':
        other = tmp_path / 'other.mp4'
        other.touch()
        edit['clips']['C']['path'] = str(other)
    else:
        look.write_text('{"contrast": 2}')
    result = grade.render(edit, original, **settings)
    assert not result['kept'] and result['cdl'] != original['cdl']


def test_new_picture_can_match_a_kept_reference(piece, grade, tmp_path):
    edit = read(piece.ep)
    original = grade.render(edit)
    other = tmp_path / 'other.mp4'
    other.touch()
    edit['clips']['B'] = {'path': str(other)}
    edit['punches'] = [{'k': 'P1', 'clip': 'B', 'src_in': 0, 'len': 45, 'at': 20}]
    mixed = grade.render(edit, original)
    assert grade.solves[-1] == ['C', 'B'] and mixed['kept'] == ['C']
    assert mixed['cdl']['C'] == original['cdl']['C'] != mixed['cdl']['B']
    # Temporary reference solves, not reviewed CDLs, belong in the ordinary cache.
    assert grade.render(edit)['cdl']['C'] == mixed['cdl']['B']


def local(piece):
    return reel.main(['round', '--job-file', str(piece.job)])


def ask_zoom(piece):
    put(piece.job, cuts=[{'k': 'S2', 'action': 'change', 'note': 'zoom tighter'}])
    assert local(piece) == 10
    return read(piece.ep)


def test_swapped_keys_cannot_fulfil_two_asks(piece, capsys):
    put(piece.job, cuts=[{'k': k, 'action': 'change', 'note': 'closer'} for k in ('S1', 'S2')])
    assert local(piece) == 10
    doc = read(piece.ep)
    doc['spine'][0]['k'], doc['spine'][1]['k'] = 'S2', 'S1'
    reel.write_json(piece.ep, doc)
    assert local(piece) == 2 and not piece.builds
    assert 'unchanged: S1, S2' in capsys.readouterr().out


def test_renumbering_duplicate_material_is_ambiguous(piece):
    old = read(piece.ep)
    old['spine'][2].update({'in': 0, 'out': 120})
    new = copy.deepcopy(old)
    new['spine'][2]['k'] = 'Elsewhere'
    with pytest.raises(cr.ApplyError, match='ambiguous renumbering'):
        cr.changes(old, new)


def test_missing_change_target_needs_an_explanation(piece, capsys):
    doc = ask_zoom(piece)
    doc['spine'].pop(1)
    reel.write_json(piece.ep, doc)
    assert local(piece) == 2 and not piece.builds
    assert 'change target removed: S2' in capsys.readouterr().out
    reel.write_json(piece.folder / 'changes.json', {'S2': 'No usable close-up, so removed that line.'})
    assert local(piece) == 0
    assert 'No usable close-up' in read(piece.folder / 'state.json')['ask']


def test_explicit_default_is_not_an_edit(piece):
    doc = ask_zoom(piece)
    doc['spine'][1].update(pan=0, zoom=1.067, tilt=0, rotation=0, framing='wide', fades=[0, 0])
    reel.write_json(piece.ep, doc)
    assert local(piece) == 2 and not piece.builds


def test_drop_untagged_clip_does_not_switch_kept_shot_to_passthrough(piece, grade, tmp_path, monkeypatch):
    edit = read(piece.ep)
    other = tmp_path / 'other.mp4'
    other.touch()
    edit['clips']['U'] = {'path': str(other)}
    edit['spine'][0]['clip'] = 'U'
    edit['grade'] = {'shots': {'X': {'items': ['S1', 'S2', 'S3']}}}
    monkeypatch.setattr(reel, 'probe', lambda path: {'fps': 30, 'tagged_input': None if path == str(other) else 'Rec.709'})
    original = grade.render(edit)
    passthrough = reel.apply_cdl_overrides(edit, reel.normalize(edit, piece.ep), original)
    assert not passthrough
    freeze_grade(piece, edit, original)
    put(piece.master.with_suffix('.plan.json'), passthrough=passthrough)
    assert local(piece) == 0
    doc = read(piece.ep)
    result = grade.render(doc, piece.builds[0].previous_grade)
    assert not reel.apply_cdl_overrides(doc, reel.normalize(doc, piece.ep), result)
    assert result['cdl'] == original['cdl'] and result['cdl']['X'] != reel.PASSTHROUGH_CDL


def test_carried_draft_cannot_address_a_new_key():
    rows = [{'kind': 'talk', 'at': 0, 'dur': 4, 'k': 'K2', 'text': 'This is the opening'},
            {'kind': 'talk', 'at': 4, 'dur': 4, 'k': 'K3', 'text': 'doors swing wide'}]
    hits = cr.match_note('Version 1, change K2\nFrom v1, 0:04-0:08 "doors swing wide": change. Trim K2.\n'
                         'Version 1, drop K2 at 0:05\nK2 please', rows)
    assert [h['cuts'] for h in hits] == [[], ['K3'], [], ['K2']]
    old = 'From v1, 0:04-0:08 "Oak doors": drop.'
    assert not cr.match_note(old, rows)[0]['cuts']
    rows[0]['text'] = rows[1]['text']
    ambiguous = cr.match_note('From v1, 0:04-0:08 "doors swing wide": drop.', rows)[0]
    assert not ambiguous['cuts'] and 'whole piece' in ambiguous['why']


def review_edit(piece, edit, **meta):
    reel.write_json(piece.ep, edit)
    plan = reel.normalize(edit, piece.ep)
    sheet = cr.cut_list(edit, plan, reel.spoken(plan, piece.ep.parent))
    reel.write_json(piece.master.with_suffix('.cuts.json'), sheet)
    put(piece.master.with_suffix('.plan.json'), edit=edit, plan=sheet['plan'], probes=cr.geometry(plan['probes']), **meta)
    put(piece.job, cuts_plan=sheet['plan'])


def test_round_resumes_with_mixed_rates_and_display_size(piece, monkeypatch):
    def probe(path):
        return {'fps': 60, 'display': [1920, 1080]} if Path(path).stem == 'other' else {'fps': 30}

    monkeypatch.setattr(reel, 'probe', probe)
    doc = read(piece.ep)
    doc['spine'][-1]['out'] = 300
    other = piece.ep.with_name('other.mp4')
    other.touch()
    doc['clips']['B'] = str(other)
    doc['punches'] = [{'k': 'P1', 'at': 240, 'clip': 'B', 'len': 120, 'src_in': 0, 'shift_px': [2, 5]}]
    review_edit(piece, doc)
    put(piece.job, cuts=[{'k': 'S2', 'action': 'change', 'note': 'zoom'}])
    assert piece.run() == 10
    doc['spine'][1]['zoom'] = 1.2
    reel.write_json(piece.ep, doc)
    assert piece.run('--no-submit') == 0
    put(piece.folder / 'state.json', built=False)
    monkeypatch.setattr(reel, 'probe', lambda path: pytest.fail('reopened source to validate a completed render'))
    assert piece.run() == 0 and len(piece.builds) == 1
    built = Path(read(piece.job)['submitted']['--media'])
    assert read(built.with_suffix('.plan.json'))['probes']['B'] == probe(other)
    assert {r['k'] for r in read(built.with_suffix('.cuts.json'))['cuts'] if r.get('changed')} == {'S2'}


def test_new_picture_uses_existing_shot_without_changing_authored_items(piece):
    doc = read(piece.ep)
    doc['clips']['B'] = doc['clips']['C']
    doc['punches'] = [{'k': 'P1', 'at': 60, 'clip': 'B', 'len': 45, 'src_in': 0}]
    doc['grade'] = {'shots': {'B': {'items': ['P1']}, 'C': {'items': ['S1', 'S2', 'S3']}}}
    review_edit(piece, doc)
    doc = ask_zoom(piece)
    doc['spine'][1]['zoom'] = 1.1
    doc['punches'].append({'k': 'P2', 'at': 200, 'clip': 'B', 'len': 45, 'src_in': 80})
    reel.write_json(piece.ep, doc)
    reel.write_json(piece.folder / 'answers.json', {'extra:P2': 'Cover the join'})
    assert local(piece) == local(piece) == 0 and len(piece.builds) == 1
    master = Path(read(piece.folder / 'state.json')['master'])
    assert read(master.with_suffix('.plan.json'))['edit'] == read(piece.ep) == doc
    shots, _ = reel.grade_shots(doc, reel.normalize(doc, piece.ep))
    assert shots['B']['items'] == ['P1', 'P2'] and doc['grade']['shots']['B']['items'] == ['P1']
    put(piece.job, id='A-v3', version=3, next_version=4, media=[{'source': str(master)}],
        cuts_plan=cr.plan_id(doc), cuts=[{'k': 'P1', 'action': 'drop'}])
    assert local(piece) == 0
    next_doc = read(piece.ep)
    shots, owner = reel.grade_shots(next_doc, reel.normalize(next_doc, piece.ep))
    assert shots['B']['items'] == ['P2'] and owner['P2'] == 'B'
    assert next_doc['grade']['shots']['B']['items'] == []


def test_passthrough_checks_implicit_owner_as_well_as_explicit_items(piece):
    doc = read(piece.ep)
    doc['clips'].update(B=doc['clips']['C'], tagged=doc['clips']['C'])
    doc['punches'] = [{'k': 'P1', 'at': 60, 'clip': 'tagged', 'len': 45, 'src_in': 0},
                      {'k': 'P2', 'at': 210, 'clip': 'B', 'len': 45, 'src_in': 90}]
    doc['grade'] = {'shots': {'B': {'items': ['P1']}, 'C': {'items': ['S1', 'S2', 'S3']}}}
    plan = reel.normalize(doc, piece.ep)
    plan['probes']['tagged']['tagged_input'] = 'Rec.709'
    _, owner = reel.grade_shots(doc, plan)
    cdl = {'slope': .93, 'offset': [.02, 0, 0], 'sat': .8}
    gr = {'cdl': {'B': cdl}, 'owner': owner}
    assert reel.apply_cdl_overrides(doc, plan, gr) == [] and gr['cdl']['B'] == cdl
    plan['probes']['B']['tagged_input'] = 'Rec.709'
    assert reel.apply_cdl_overrides(doc, plan, gr) == ['B']


RAN_ON = 'the words ran on into a cut that the owner dropped'


def fake_gate(piece, monkeypatch, targets=None):
    calls = []

    def edges(q, level, a, b, sides, max_move, fps):
        calls.append((a, b, sides))
        result = {side: ('silence', a - 1 / fps if side == 'in' else b + 1 / fps) for side in sides}
        for side in sides:
            key = side, round((a if side == 'in' else b) * fps)
            if targets and key in targets:
                result[side] = targets[key]
        return result

    check = SimpleNamespace(audio_maps=lambda src, cache: (None, None, None), segment_edges=edges, check_aroll=lambda cp: 0)
    monkeypatch.setattr(reel, 'cut_check', lambda: check)
    piece.gate = True
    return calls


def spaced(piece, count=3):
    edit = read(piece.ep)
    edit['spine'] = [{'k': f'S{i + 1}', 'clip': 'C', 'in': i * 180, 'out': i * 180 + 120,
                      'framing': 'tight' if i % 2 else 'wide'} for i in range(count)]
    return edit


def test_drop_creates_two_real_edges_and_searches_both(piece, monkeypatch):
    calls = fake_gate(piece, monkeypatch)
    doc = read(piece.ep)
    doc['spine'][1]['framing'] = 'tight'
    review_edit(piece, doc, edge_kinds={'S1 in': 'silence', 'S3 out': 'silence'})
    put(piece.job, cuts=[{'k': 'S2', 'action': 'drop'}])
    assert local(piece) == 0
    assert calls == [(0, 4, ['out']), (8, 12, ['in'])]
    assert [(s['in'], s['out']) for s in read(piece.ep)['spine']] == [(0, 121), (239, 360)]


def test_a_drop_inside_one_take_builds_where_the_words_run_together(piece, monkeypatch):
    # No edge was there before, so nobody could have named an exception.
    fake_gate(piece, monkeypatch, {('out', 120): ('run-together', 4), ('in', 240): ('run-together', 8)})
    doc = read(piece.ep)
    doc['spine'][1]['framing'] = 'tight'
    review_edit(piece, doc, edge_kinds={'S1 in': 'silence', 'S3 out': 'silence'})
    put(piece.job, cuts=[{'k': 'S2', 'action': 'drop'}])
    assert local(piece) == 0
    assert set(read(piece.ep)['edge_exceptions']) == {'S1 out', 'S3 in'}


@pytest.mark.parametrize('action', ['automatic', 'remove_zero', 'explicit'])
def test_only_an_authored_fade_can_count_after_the_gate_undoes_a_trim(piece, monkeypatch, capsys, action):
    fake_gate(piece, monkeypatch, {('out', 119): ('dip', 3.98), ('in', 240): ('silence', 8)})
    doc = read(piece.ep)
    doc['spine'][1]['framing'] = 'tight'
    if action == 'remove_zero':
        doc['spine'][0]['fades'] = [0, 0]
    review_edit(piece, doc, edge_kinds={'S1 in': 'silence', 'S3 out': 'silence'})
    put(piece.job, cuts=[{'k': 'S2', 'action': 'drop'}, {'k': 'S1', 'action': 'change', 'note': 'Shorten this'}])
    assert local(piece) == 10
    edit = read(piece.ep)
    edit['spine'][0]['out'] = 119
    if action == 'explicit':
        edit['spine'][0]['fades'] = [0, 1]
    elif action == 'remove_zero':
        del edit['spine'][0]['fades']  # still silent before the gate, no effective fade edit
    reel.write_json(piece.ep, edit)
    assert local(piece) == (0 if action == 'explicit' else 2)
    if action != 'explicit':
        assert 'asked but unchanged: S1' in capsys.readouterr().out
        assert local(piece) == 2 and len(piece.builds) == 1
    master = Path(read(piece.folder / 'state.json')['master'])
    assert read(piece.ep)['spine'][0]['out'] == 120
    assert read(master.with_suffix('.plan.json'))['fades']['S1'] == [0, 1]


@pytest.mark.parametrize('requested', [False, True])
def test_picture_retime_requires_a_request_or_reason_and_marks_the_page(piece, capsys, requested):
    doc = read(piece.ep)
    doc['punches'] = [{'k': 'P1', 'clip': 'C', 'at': 150, 'len': 45, 'src_in': 12}]
    review_edit(piece, doc)
    tap = {'k': 'P1', 'action': 'change', 'note': 'Show this over the next sentence'}
    put(piece.job, cuts=[tap if requested else {'k': 'S1', 'action': 'change', 'note': 'Closer'}])
    assert local(piece) == 10
    doc['punches'][0]['at'] = 240
    if not requested:
        doc['spine'][0]['zoom'] = 1.3
    reel.write_json(piece.ep, doc)
    if not requested:
        assert local(piece) == 2 and not piece.builds and 'not requested: P1' in capsys.readouterr().out
        reel.write_json(piece.folder / 'answers.json', {'extra:P1': 'Cover the next sentence'})
    assert local(piece) == 0
    master = Path(read(piece.folder / 'state.json')['master'])
    picture = next(r for r in read(master.with_suffix('.cuts.json'))['cuts'] if r['k'] == 'P1')
    assert picture['changed'] == 'changed'


def test_picture_follows_matched_speech_not_key_or_timeline_position(piece):
    old = read(piece.ep)
    old['punches'] = [{'k': 'P1', 'clip': 'C', 'at': 150, 'len': 30, 'src_in': 60}]
    new = copy.deepcopy(old)
    new['spine'][0]['out'] -= 10
    new['spine'][1]['k'] = 'K2'
    new['punches'][0]['at'] -= 10
    assert cr.changes(old, new)['P1'] == 'moved'
    new['punches'][0]['at'] = 150
    assert cr.changes(old, new)['P1'] == 'changed'  # same time, different spoken frame
    old['spine'][2] = {**old['spine'][1], 'k': 'S3'}
    new = copy.deepcopy(old)
    new['punches'][0]['at'] = 270
    assert cr.changes(old, new)['P1'] == 'changed'  # same source frame, different occurrence


def test_repeated_hook_keeps_its_own_dip_and_old_plans_search_normally(piece, monkeypatch):
    calls = fake_gate(piece, monkeypatch)
    doc = read(piece.ep)
    doc['spine'].insert(0, {**doc['spine'][0], 'k': 'H'})
    plan = reel.normalize(doc, piece.ep)
    frozen = {'edit': doc, 'edge_kinds': {'H in': 'silence', 'H out': 'dip', 'S1 in': 'silence', 'S3 out': 'silence'}}
    # S1 out has the very same source frame as H out, but was continuous with S2.
    edit = copy.deepcopy(doc)
    edit['spine'].pop(2)
    current = reel.normalize(edit, piece.ep)
    settled = cr.settled_edges(frozen, edit, current)
    reel.run_gates(current, piece.ep.parent, settled=settled)
    assert calls == [(0, 4, ['out']), (8, 12, ['in'])]
    assert current['spine'][0]['fades'] == [0, 1] and current['spine'][1]['fades'] == [0, 0]
    assert cr.settled_edges({'edit': doc}, doc, plan) == {}


def test_settled_waiver_must_still_be_present_on_that_cut(piece, monkeypatch):
    calls = fake_gate(piece, monkeypatch)
    doc = read(piece.ep)
    doc['edge_exceptions'] = {'S1 in': 'Run together'}
    frozen = {'edit': doc, 'edge_kinds': {'S1 in': 'waived', 'S3 out': 'silence'}}
    current = {**doc, 'edge_exceptions': {'S2 in': 'Another cut'}}
    plan = reel.normalize(current, piece.ep)
    with pytest.raises(reel.GateError, match='S1 in'):
        reel.run_gates(plan, piece.ep.parent, settled=cr.settled_edges(frozen, current, plan))
    assert not calls


@pytest.mark.parametrize('fps', [23.976, 24, 25, 29.97, 30, 50, 59.94, 60])
def test_write_back_leaves_original_seconds_and_roundtrips_moved_frames(piece, fps):
    doc = read(piece.ep)
    doc.update(fps=fps, spine=[{'k': 'H', 'clip': 'C', 'in_s': .0007, 'out_s': 5.055},
                                {'k': 'B', 'clip': 'C', 'in_s': 8, 'out_s': 16}])
    probes = {'C': {'fps': fps}}
    plan = reel.normalize(doc, piece.ep, probes=probes)
    if fps == 59.94:
        assert plan['spine'][0]['src_out'] == 303
    plan['spine'][1].update(src_in=399, src_out=605)
    reel.write_back(doc, piece.ep, plan)
    written = read(piece.ep)
    assert (written['spine'][0]['in_s'], written['spine'][0]['out_s']) == (.0007, 5.055)
    again = reel.normalize(written, piece.ep, probes=probes)
    assert [(s['src_in'], s['src_out']) for s in again['spine']] == [
        (s['src_in'], s['src_out']) for s in plan['spine']]


@pytest.mark.parametrize('fades,code', [([1, 0], 2), ([0, 0], 0)])
def test_explicit_fade_must_change_the_reviewed_dip(piece, monkeypatch, fades, code):
    fake_gate(piece, monkeypatch)
    doc = spaced(piece)
    kinds = {f"{s['k']} {side}": 'silence' for s in doc['spine'] for side in ('in', 'out')}
    kinds['S2 in'] = 'dip'
    review_edit(piece, doc, edge_kinds=kinds, fades={'S2': [1, 0]})
    doc = ask_zoom(piece)
    doc['spine'][1]['fades'] = fades
    reel.write_json(piece.ep, doc)
    assert local(piece) == code
    if code == 0:
        master = Path(read(piece.folder / 'state.json')['master'])
        assert read(master.with_suffix('.plan.json'))['fades']['S2'] == [0, 0]
        assert [r['k'] for r in read(master.with_suffix('.cuts.json'))['cuts'] if 'changed' in r] == ['S2']
    else:
        assert not piece.builds


def test_master_gain_cannot_make_an_unchanged_cut_count_as_edited(piece, capsys):
    doc = ask_zoom(piece)
    doc['voice_gain_db'] = 0
    doc['spine'][1]['gain_db'] = 4
    reel.write_json(piece.ep, doc)
    reel.write_json(piece.folder / 'answers.json', {'extra:voice_gain_db': 'Soften the other lines'})
    assert local(piece) == 2 and 'asked but unchanged: S2' in capsys.readouterr().out and not piece.builds
    doc['spine'][1]['gain_db'] = 2
    reel.write_json(piece.ep, doc)
    assert local(piece) == 0


def test_automatic_swap_cannot_hide_a_trim_undone_by_the_gate(piece, monkeypatch, capsys):
    calls = fake_gate(piece, monkeypatch)
    doc = spaced(piece)
    doc['edge_exceptions'] = {'S1 in': 'Words run together'}
    review_edit(piece, doc, edge_kinds={'S1 in': 'waived', 'S1 out': 'dip', 'S3 in': 'silence', 'S3 out': 'silence'})
    put(piece.job, cuts=[{'k': 'S2', 'action': 'drop'}, {'k': 'S3', 'action': 'change', 'note': 'shorten the end'}])
    assert local(piece) == 10
    edit = read(piece.ep)
    assert edit['spine'][-1]['framing'] == 'tight'
    edit['spine'][-1]['out'] -= 1
    reel.write_json(piece.ep, edit)
    assert local(piece) == 2 and 'asked but unchanged: S3' in capsys.readouterr().out
    assert calls == [(12, 479 / 30, ['out'])]
    state = read(piece.folder / 'state.json')
    assert read(piece.ep) == state['applied']
    master = Path(state['master'])
    assert read(master.with_suffix('.cuts.json'))['cuts'][-1]['changed'] == 'changed'
    assert read(master.with_suffix('.plan.json'))['edge_kinds'] == {
        'S1 in': 'waived', 'S1 out': 'dip', 'S3 in': 'silence', 'S3 out': 'silence'}
    reel.write_json(piece.folder / 'answers.json', {'S3': 'The last consonant needs that frame'})
    assert local(piece) == 0 and len(piece.builds) == 1


def test_a_gate_move_on_one_end_does_not_prove_a_trim_on_the_other(piece, monkeypatch, capsys):
    fake_gate(piece, monkeypatch, {('in', 240): ('dip', 239 / 30), ('out', 359): ('silence', 12)})
    doc = read(piece.ep)
    doc['spine'][1]['framing'] = 'tight'
    review_edit(piece, doc, edge_kinds={'S1 in': 'silence', 'S3 out': 'silence'})
    put(piece.job, cuts=[{'k': 'S2', 'action': 'drop'}, {'k': 'S3', 'action': 'change', 'note': 'Shorten the end'}])
    assert local(piece) == 10
    edit = read(piece.ep)
    edit['spine'][1]['out'] = 359
    reel.write_json(piece.ep, edit)
    assert local(piece) == 2 and 'asked but unchanged: S3' in capsys.readouterr().out
    assert (read(piece.ep)['spine'][1]['in'], read(piece.ep)['spine'][1]['out']) == (239, 360)


def test_field_drift_has_to_be_explained_even_before_dropping(piece, capsys):
    doc = read(piece.ep)
    doc['edge_exceptions'] = {'S1 in': 'Old join'}
    review_edit(piece, doc)
    put(piece.ep, cover_text='New title', voice_gain_db=1, edge_exceptions={'S1 in': 'Deleted', 'S3 out': 'Kept'})
    assert local(piece) == 2 and not piece.builds
    out = capsys.readouterr().out
    fields = ('cover_text', 'voice_gain_db', 'edge_exceptions')
    assert all(f in out for f in fields)
    assert read(piece.ep)['edge_exceptions'] == {'S3 out': 'Kept', 'S2 in': RAN_ON}
    reel.write_json(piece.folder / 'answers.json', {f'extra:{f}': f'Check {f}' for f in fields})
    assert local(piece) == 0
    assert all(f'Check {f}' in read(piece.folder / 'state.json')['ask'] for f in fields)


def test_dropped_exception_drift_is_not_a_surviving_change(piece):
    put(piece.ep, edge_exceptions={'S1 in': 'Obsolete once dropped'})
    assert local(piece) == 0 and read(piece.ep)['edge_exceptions'] == {'S2 in': RAN_ON}


def test_picture_cannot_take_the_name_of_a_removed_talking_cut(piece, capsys):
    doc = ask_zoom(piece)
    doc['spine'].pop(1)
    doc['punches'] = [{'k': 'S2', 'clip': 'C', 'src_in': 0, 'len': 60, 'at': 120}]
    reel.write_json(piece.ep, doc)
    assert local(piece) == 2 and not piece.builds and 'S2 changed cut kind' in capsys.readouterr().out


@pytest.mark.parametrize('gain,override', [(4, None), (2, 2), (6, None)])
def test_effective_gain_defaults(piece, gain, override):
    old = read(piece.ep)
    if override is not None:
        old['voice_gain_db'] = override
    new = copy.deepcopy(old)
    new['spine'][1]['gain_db'] = gain
    style_gain = 6 if gain == 6 else 4
    assert cr.changes(old, new, gain=style_gain)['S2'] == 'same'
    new['spine'][1]['gain_db'] = 0
    assert cr.changes(old, new, gain=style_gain)['S2'] == 'changed'


def test_fixed_color_does_not_change_when_the_solver_setting_changes(piece, capsys):
    doc = read(piece.ep)
    doc['grade'] = {'shots': {'C': {'items': ['S1', 'S2', 'S3'], 'cdl': 'passthrough'}}}
    review_edit(piece, doc, cdl={'C': reel.PASSTHROUGH_CDL}, passthrough=['C'])
    doc = ask_zoom(piece)
    doc['grade']['shots']['C']['manual_wb'] = [1.02, 1, .96]
    reel.write_json(piece.ep, doc)
    assert local(piece) == 2 and 'asked but unchanged: S2' in capsys.readouterr().out
    before = read(piece.master.with_suffix('.plan.json'))
    sheet = read(piece.master.with_suffix('.cuts.json'))
    after = {**before, 'edit': doc, 'cdl': {'C': {**reel.PASSTHROUGH_CDL, 'p1_code': .1}}}
    cr.mark_changes(sheet, before['edit'], doc, previous=before, built=after)
    assert all('changed' not in r for r in sheet['cuts'])
    doc['grade']['shots']['C']['cdl'] = reel.PASSTHROUGH_CDL
    after['passthrough'] = []
    cr.mark_changes(sheet, before['edit'], doc, previous=before, built=after)
    assert all('changed' not in r for r in sheet['cuts'])  # look mode applies the same identity CDL
    before['bypassed'] = ['S1', 'S2', 'S3']
    cr.mark_changes(sheet, before['edit'], doc, previous=before, built=after)
    assert all(r['changed'] == 'changed' for r in sheet['cuts'])


def test_new_solver_inputs_are_not_proof_of_a_different_grade(piece, capsys):
    doc = read(piece.ep)
    doc['grade'] = {'shots': {'X': {'items': ['S2']}, 'C': {'items': ['S1', 'S3']}}}
    review_edit(piece, doc, cdl={'X': {'slope': .9, 'offset': [.01, 0, 0], 'sat': 1}})
    doc = ask_zoom(piece)
    doc['grade']['shots']['X']['manual_wb'] = [1.02, 1, .96]
    reel.write_json(piece.ep, doc)
    # The stub returned the same effective CDL after the new solve.
    assert local(piece) == 2 and len(piece.builds) == 1
    assert 'asked but unchanged: S2' in capsys.readouterr().out


def test_apply_labels_both_suggestions_and_taps(piece, capsys):
    put(piece.job, note='Change S3 \x1b[31m', cuts=[{'k': 'S2', 'action': 'change', 'note': 'Trim\n# text'}])
    assert reel.main(['apply', '--edit', str(piece.ep), '--answers', str(piece.job)]) == 0
    out = capsys.readouterr().out
    assert r'DATA: "Change S3 \u001b[31m"' in out and r'YOUR CALL S2: DATA: "Trim\n# text"' in out


def test_unicode_job_and_corrected_reason_after_no_submit(piece):
    put(piece.job, note='Cover\u2028needs work')
    assert piece.run() == 10
    put(piece.ep, cover_text='Replacement')
    answers = piece.folder / 'answers.json'
    reel.write_json(answers, {'extra:cover_text': 'Old explanation'})
    assert piece.run('--no-submit') == 0
    reel.write_json(answers, {})
    assert piece.run() == 2
    reel.write_json(answers, {'extra:cover_text': 'Corrected explanation'})
    assert piece.run() == 0 and len(piece.builds) == 1
    ask = read(piece.job)['submitted']['--ask']
    assert 'Corrected explanation' in ask and 'Old explanation' not in ask


def test_two_rounds_resume_at_each_checkpoint(piece, monkeypatch, capsys):
    """Interrupt one ordinary job at successive durable transitions; always restart with the same argv."""
    calls = fake_gate(piece, monkeypatch, {('out', 119): ('dip', 3.98)})
    original = spaced(piece, 8)
    for i, s in enumerate(original['spine'][:3]):
        s['in'], s['out'] = i * 120, (i + 1) * 120
    for s in original['spine'][3:]:
        s['cam'] = 'second'
    original['punches'] = [{'k': 'P1', 'clip': 'C', 'at': 270, 'len': 60, 'src_in': 40}]
    continuous = reel.normalize(original, piece.ep)['continuous']
    kinds = {f"{s['k']} {side}": 'silence' for s in original['spine'] for side in ('in', 'out')}
    review_edit(piece, original, edge_kinds={k: v for k, v in kinds.items() if k not in continuous})
    put(piece.job, cuts=[{'k': 'S2', 'action': 'drop'}, {'k': 'S6', 'action': 'change', 'note': 'Trim ending'},
                         {'k': 'S1', 'action': 'change', 'note': 'Shorten the opening'},
                         {'k': 'P1', 'action': 'change', 'note': 'Show over the next sentence'}],
        note='Check the music level.')
    module = reel.load_module('reel_round', reel.SCRIPTS / 'round.py')
    load, save, review = reel.load_module, module.save, module.review
    monkeypatch.setattr(reel, 'load_module', lambda n, p: module if n == 'reel_round' else load(n, p))

    class Stop(Exception):
        pass

    def interrupt(path, value):
        if checkpoint == 'QA' and value.get('built'):
            raise Stop  # master and successful build report exist, but the state write is still pending
        save(path, value)
        phase = ('edit' if path == piece.ep else 'checked' if 'ask' in value else 'built' if value.get('built')
                 else 'queued' if 'master' in value else 'applied' if value['prepared'] else 'prepared')
        if checkpoint == phase:
            raise Stop

    def cli(a, cmd, *args):
        out = review(a, cmd, *args)
        if checkpoint == cmd:
            raise Stop
        return out

    monkeypatch.setattr(module, 'save', interrupt)
    monkeypatch.setattr(module, 'review', cli)
    for checkpoint, builds in [('claim', 0), ('prepared', 0), ('edit', 0), ('applied', 0), ('wait', 0),
                               ('queued', 0), ('QA', 1), ('built', 1), ('undone', 1), ('checked', 1),
                               ('submit', 1), ('done', 1)]:
        if checkpoint == 'wait':
            assert piece.run() == 10
            todo = (piece.folder / 'todo.md').read_text()
            assert 'S6' in todo and 'Trim ending' in todo and 'Check the music level.' in todo
            doc = read(piece.ep)
            assert [s['k'] for s in doc['spine']] == ['S1', 'S3', 'S4', 'S5', 'S6', 'S7', 'S8']
            assert doc['spine'][1]['framing'] == 'tight'
            doc['spine'][0]['out'] -= 1
            doc['spine'][4]['out'] -= 10
            assert doc['punches'][0]['at'] == 150  # the automatic ripple follows S3
            doc['punches'][0]['at'] = 240
            doc['punches'].append({'k': 'P2', 'clip': 'C', 'at': 360, 'len': 60, 'src_in': 120})
            reel.write_json(piece.ep, doc)
            reel.write_json(piece.folder / 'answers.json', {'extra:P2': 'Cover the transition'})
        elif checkpoint == 'undone':
            assert piece.run() == 2 and 'asked but unchanged: S1' in capsys.readouterr().out
            assert read(piece.job)['state'] == 'in-edit'
            put(piece.folder / 'answers.json', S1='Keep the final consonant')
        elif checkpoint == 'done':
            assert piece.run() == 0
        else:
            with pytest.raises(Stop):
                piece.run()
        assert len(piece.builds) == builds, checkpoint
    submitted = read(piece.job)['submitted']
    assert 'Check the music level.' in submitted['--ask'] and 'Cover the transition' in submitted['--ask']
    assert 'Keep the final consonant' in submitted['--ask']
    master = Path(submitted['--media'])
    sheet = read(master.with_suffix('.cuts.json'))
    assert sheet['gone'] == 1
    assert {r['k']: r['changed'] for r in sheet['cuts'] if 'changed' in r} == {
        'S1': 'changed', 'S3': 'changed', 'S6': 'changed', 'P1': 'changed', 'P2': 'new'}
    doc = read(piece.ep)
    assert doc['spine'][4]['out'] == original['spine'][5]['out'] - 9
    assert read(master.with_suffix('.plan.json'))['edit'] == doc
    put(piece.job, id='A-v3', state='open', version=3, next_version=4, media=[{'source': str(master)}],
        cuts_plan=sheet['plan'], cuts=[{'k': 'S4', 'action': 'change', 'note': 'Zoom in'}], note='')
    assert piece.run('--job', 'A-v3') == 10
    doc['spine'][2]['zoom'] = 1.3
    reel.write_json(piece.ep, doc)
    assert piece.run('--job', 'A-v3') == 0
    next_master = Path(read(piece.job)['submitted']['--media'])
    sheet = read(next_master.with_suffix('.cuts.json'))
    assert not sheet['gone'] and [r['k'] for r in sheet['cuts'] if 'changed' in r] == ['S4']
    assert read(next_master.with_suffix('.plan.json'))['edit'] == doc
    assert [a.version for a in piece.builds] == ['v5', 'v6']
    assert [sides for _, _, sides in calls] == [['out'], ['in'], ['out']]


def test_interrupted_build_record_leaves_previous_json_intact(monkeypatch, tmp_path):
    # The cover gate stops before any render. Interrupt just the final report write.
    real = reel.load_module('report_test', Path(reel.__file__))
    ep, style, report = tmp_path / 'edit.json', tmp_path / 'style.json', tmp_path / 'build-v2.json'
    for path in (ep, style):
        reel.write_json(path, {})
    reel.write_json(report, {'status': 'previous'})

    def interrupt(path, record):
        Path(path).write_text('{')
        raise OSError('interrupted')

    monkeypatch.setattr(real, 'write_json', interrupt)
    args = real.parser().parse_args(['build', '--edit', str(ep), '--style', str(style), '--route', 'ffmpeg', '--version', 'v2'])
    with pytest.raises(OSError, match='interrupted'):
        real.cmd_build(args)
    assert read(report) == {'status': 'previous'}


def test_partial_build_record_is_not_a_success(piece):
    assert local(piece) == 0
    put(piece.folder / 'state.json', built=False)
    (piece.ep.parent / 'build-v5.json').write_text('{')
    assert local(piece) == 0
    assert [a.version for a in piece.builds] == ['v5', 'v6']


def test_after_no_submit_recheck_and_build_without_replaying_drop(piece):
    assert piece.run('--no-submit') == 0
    put(piece.ep, cover_text='New cover')
    assert piece.run() == 2 and len(piece.builds) == 1
    reel.write_json(piece.folder / 'answers.json', {'extra:cover_text': 'Replace cover'})
    assert piece.run() == 0
    assert [a.version for a in piece.builds] == ['v5', 'v6']
    assert read(piece.job)['submitted']['--media'].endswith('_v6.mp4')
    assert [s['k'] for s in read(piece.ep)['spine']] == ['S2', 'S3']


def test_dash_ask_is_one_argument(piece):
    put(piece.job, note='- Darker cover please')
    assert piece.run('--editor=-editor') == 10
    reel.write_json(piece.folder / 'answers.json', {'extra:cover_text': 'Adjusted contrast'})
    assert piece.run('--editor=-editor') == 0
    assert read(piece.job)['submitted']['--ask'].startswith('- Darker cover please')


def test_wrong_plan_refused_even_without_taps(piece):
    put(piece.job, cuts=[], cuts_plan='obsolete', comment='Shorten opening')
    assert local(piece) == 2 and not piece.builds


def test_every_unrelated_field_needs_its_own_reason(piece, capsys):
    doc = ask_zoom(piece)
    doc['spine'][1]['zoom'] = 1.2
    doc.update(cover_text='New title', voice_gain_db=1, edge_exceptions={'S1 in': 'unrelated'})
    doc['clips']['C'].update(words='replacement.json', audio='replacement.wav')
    reel.write_json(piece.ep, doc)
    assert local(piece) == 2 and not piece.builds
    out = capsys.readouterr().out
    fields = ['cover_text', 'voice_gain_db', 'edge_exceptions', 'clips.C.words', 'clips.C.audio']
    assert all(f in out for f in fields)
    reel.write_json(piece.folder / 'answers.json', {f'extra:{f}': f'Check {f}' for f in fields})
    assert local(piece) == 0
    assert all(f'Check {f}' in read(piece.folder / 'state.json')['ask'] for f in fields)


def test_editor_text_on_stdout_is_labeled_data(piece, capsys):
    put(piece.job, note='Cover: \u202echange\x1b[31m')
    assert local(piece) == 10
    out = capsys.readouterr().out
    assert r'DATA: "Cover: \u202echange\u001b[31m"' in out
    assert '\x1b' not in out and '\u202e' not in out


def test_editor_timeout_kills_the_whole_group(piece, monkeypatch):
    mod = reel.load_module('reel_round', Path(reel.__file__).with_name('round.py'))
    killed = []

    class Slow:
        pid = 8910

        def __init__(self, argv, **options):
            assert options['start_new_session']

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def wait(self, timeout):
            raise subprocess.TimeoutExpired('editor', timeout)

    monkeypatch.setattr(mod.subprocess, 'Popen', Slow)
    monkeypatch.setattr(mod.os, 'killpg', lambda pid, sig: killed.append((pid, sig)))
    with pytest.raises(mod.Refused, match='timed out'):
        mod.run_editor('editor {todo}', piece.ep.with_name('todo.md'))
    assert killed == [(Slow.pid, signal.SIGKILL)]


def test_apply_rebases_only_matching_sources(piece, capsys):
    p = piece
    args = ['apply', '--edit', str(p.ep), '--answers', str(p.job)]
    doc = read(p.ep)
    doc['spine'][1]['framing'] = 'tight'
    doc['spine'][0]['in'] = 3
    reel.write_json(p.ep, doc)
    assert reel.main(args) == 2
    msg = capsys.readouterr().out
    assert 'S1' in msg and 'piece_v4.plan.json' in msg and read(p.ep) == doc
    doc['spine'][0]['in'] = 2
    reel.write_json(p.ep, doc)
    assert reel.main(args) == 0
    assert 'current plan' in capsys.readouterr().out
    assert read(p.ep)['spine'] == doc['spine'][1:]


def test_notes_refer_to_the_reviewed_version():
    rows = [{'k': k, 'kind': 'talk', 'at': t, 'dur': length, 'text': text} for k, t, length, text in (
        ('S1', 0, 10, 'we love this old house'), ('S4', 10, 50, 'a skylight in the kitchen'),
        ('S5', 60, 8, 'we love this old house'))]
    rows.append({'k': 'P1', 'kind': 'picture', 'at': 20, 'dur': 2, 'text': 'ceiling'})
    for text, keys in [('0:12', ['S4']), ('at 1:05', ['S5']), ('at 12s', ['S4']), ('12 seconds', ['S4']),
                       ('0:08–0:12', ['S1', 'S4']), ('8 to 12 seconds', ['S1', 'S4']), ('S4 and P1', ['S4', 'P1']),
                       ('the hook', ['S1']), ('opening', ['S1']), ('first line', ['S1']), ('last line', ['S5']),
                       ('the end', ['S5']), ('shorten “in the kitchen”', ['S4']), ('skylight', ['S4']),
                       ('a skylight in the kitchen', ['S4']), ('music at 0:12', []), ('cover on S4', []),
                       ('caption on the hook', []), ('no clue', [])]:
        hit, = cr.match_note(text, rows)
        assert hit['cuts'] == keys and hit['why'], text
    hits = cr.match_note('Remove “we love this”. At 0:20!\nThe hook.', rows)
    assert [h['cuts'] for h in hits] == [[], [], ['S1']]
    assert all('ambiguous' in h['why'] for h in hits[:2])


def test_changes_distinguish_ripples_and_new_pictures(piece):
    old = read(piece.ep)
    old['punches'] = [{'k': 'P1', 'clip': 'C', 'src_in': 30, 'len': 30, 'at': 150}]
    new = copy.deepcopy(old)
    new['spine'].pop(0)
    new['spine'][1]['shift_px'] = [5, 0]
    new['punches'][0]['at'] = 30
    new['punches'].append({'k': 'P2', 'clip': 'C', 'src_in': 50, 'len': 30, 'at': 70})
    assert cr.changes(old, new) == {'S1': 'gone', 'S2': 'moved', 'S3': 'changed', 'P1': 'moved', 'P2': 'new'}
    new['punches'][0]['len'] = 25
    assert cr.changes(old, new)['P1'] == 'changed'
    sheet = cr.cut_list(new, reel.normalize(new, piece.ep), {})
    cr.mark_changes(sheet, old, new)
    assert sheet['gone'] == 1 and {r['k']: r.get('changed') for r in sheet['cuts']} == {
        'S2': None, 'S3': 'changed', 'P1': 'changed', 'P2': 'new'}


def test_drop_only_claim_build_submit_once(piece):
    p = piece
    p.master.with_name('piece_v5.mp4').touch()
    assert p.run() == 0 and p.run() == 0
    build, = p.builds
    assert (build.version, build.route, build.output_res) == ('v6', 'ffmpeg', '2160x3840')
    sent = read(p.job)['submitted']
    assert '--caption' not in sent and '--caption-file' not in sent
    assert read(Path(sent['--cuts']))['gone'] == 1
    assert [s['k'] for s in read(p.ep)['spine']] == ['S2', 'S3']


def test_wrong_cut_is_blocked_until_explained(piece, capsys):
    p = piece
    put(p.job, cuts=[*read(p.job)['cuts'], {'k': 'S2', 'action': 'change', 'note': 'Start one word later'}],
        note='Darker cover.')
    assert p.run() == 10
    todo = (p.folder / 'todo.md').read_text()
    for detail in ('DATA: "Start one word later"', 'S2', 'Reviewed: starts at 4.00s', 'Now: starts at 0.00s', 'Clip C', '120:240',
                   'we chose oak doors', 'Before:', 'After:', 'Framing: wide', 'Darker cover.'):
        assert detail in todo
    doc = read(p.ep)
    doc['spine'][1]['zoom'] = 1.25
    reel.write_json(p.ep, doc)
    assert p.run() == 2 and not p.builds
    msg = capsys.readouterr().out
    assert 'unchanged: S2' in msg and 'not requested: S3' in msg
    doc['spine'][0]['in'] += 30
    reel.write_json(p.ep, doc)
    assert p.run() == 2 and not p.builds
    reel.write_json(p.folder / 'answers.json', {'extra:S3': 'Keep the new join hidden'})
    assert p.run() == 0
    ask = read(p.job)['submitted']['--ask']
    assert 'Keep the new join hidden' in ask and 'Darker cover.' in ask


def test_explain_unchanged_candidate(piece):
    p = piece
    put(p.job, cuts=[], comment='Start at 0:05.')
    assert p.run() == 10
    assert 'S2' in (p.folder / 'todo.md').read_text()
    reel.write_json(p.folder / 'answers.json', {'S2': 'That splits a word.'})
    assert p.run() == 0 and 'That splits a word.' in read(p.job)['submitted']['--ask']


def test_failed_build_then_submit_retry_reuses_master(piece):
    p = piece
    p.code = 3
    assert p.run() == 3 and read(p.job)['state'] == 'in-edit'
    p.code = 0
    assert p.run('--no-submit') == 0
    put(p.job, offline=True)
    assert p.run() == 2 and read(p.job)['state'] == 'in-edit'
    put(p.job, offline=False)
    assert p.run() == 0 and len(p.builds) == 2 and read(p.job)['state'] == 'done'


def test_resume_after_qa_before_state_write(piece):
    p = piece
    assert p.run('--no-submit') == 0
    put(p.folder / 'state.json', built=False)
    assert p.run() == 0 and len(p.builds) == 1


def test_offline_editor_argv_and_log(piece):
    p = piece
    put(p.job, cuts=[{'k': 'S2', 'action': 'change', 'note': 'closer'}])
    script = p.ep.with_name('local editor.py')
    script.write_text('''import json, sys
from pathlib import Path
assert 'closer' in Path(sys.argv[1]).read_text()
ep = Path('edit.json')
edit = json.loads(ep.read_text())
edit['spine'][1]['framing'] = 'tight'
ep.write_text(json.dumps(edit))
print('edited S2')
''')
    command = shlex.join([sys.executable, str(script), '{todo}'])
    assert reel.main(['round', '--job-file', str(p.job), '--editor-cmd', command]) == 0
    assert read(p.job)['state'] == 'open' and len(p.builds) == 1
    assert 'edited S2' in (p.folder / 'editor.log').read_text()


@pytest.mark.parametrize('fields', [{'busy': True}, {'state': 'in-edit', 'claimed_by': 'another'}, {'state': 'cancelled'}])
def test_refused_claim_never_edits(piece, fields):
    before = read(piece.ep)
    put(piece.job, **fields)
    assert piece.run() == 2 and not piece.builds and read(piece.ep) == before


def test_caption_and_older_master_are_not_rebuilt(piece, capsys):
    put(piece.job, cuts=[], comment='Shorter caption please.')
    assert piece.run() == 2 and 'words from a person' in capsys.readouterr().out
    put(piece.job, media=[{'source': str(piece.master.with_name('older.mp4'))}], comment='Shorten the opening.')
    assert piece.run() == 2 and 'older.plan.json' in capsys.readouterr().out
    assert not piece.builds
