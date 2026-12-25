"""Tests for reel.py: prep, build (dry run and FakeBackend), qa and the Resolve lock.

Synthetic media only (ffmpeg lavfi). Nothing here talks to DaVinci Resolve.

    python3.12 -m pytest resolve-reel/scripts/tests -q
"""
import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REEL_PY = HERE.parent / 'reel.py'
FPS = '30000/1001'

# No speech model in the tests: the qa read-back uses this stand-in, which hears $FAKE_HEARD.
FAKE_ASR = HERE / 'fake_transcribe.py'
os.environ['REEL_TRANSCRIBE'] = str(FAKE_ASR)
os.environ.setdefault('FAKE_HEARD', 'echo foxtrot golf alpha beta gamma delta echo foxtrot golf hotel india juliet')

spec = importlib.util.spec_from_file_location('reel', REEL_PY)
reel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reel)

pytestmark = pytest.mark.skipif(shutil.which('ffmpeg') is None, reason='needs ffmpeg')


def ff(*args):
    subprocess.run(['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error', *map(str, args)], check=True)


def find_font():
    for p in ('/System/Library/Fonts/Supplemental/Arial.ttf', '/System/Library/Fonts/Supplemental/Verdana.ttf',
              '/System/Library/Fonts/Supplemental/Georgia.ttf', '/Library/Fonts/Arial Unicode.ttf',
              '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'):
        if Path(p).exists():
            return p
    return None


# Speech stand-in: 0.8 s bursts (440 Hz + 5 kHz, so both check bands see them) every 2 s, from
# 0.2 s; quiet in between over a low noise floor. Words sit on the bursts.
BURSTS = [(0.2, 1.0), (2.2, 3.0), (4.2, 5.0), (6.2, 7.0), (8.2, 9.0)]
WORDS = ['alpha', 'beta', 'gamma', 'delta', 'echo', 'foxtrot', 'golf', 'hotel', 'india', 'juliet']


def make_clip(path, seconds=10.0, speech=True, color=None):
    gate = '+'.join(f'between(t,{a},{b})' for a, b in BURSTS) if speech else '0'
    expr = f'(0.25*sin(2*PI*440*t)+0.08*sin(2*PI*5000*t))*({gate})+0.0006*(random(0)*2-1)'
    video = f'color=c={color}:s=1080x1920:r={FPS}' if color else f'testsrc2=s=1080x1920:r={FPS}'
    ff('-f', 'lavfi', '-i', f'{video}:d={seconds}', '-f', 'lavfi',
       '-i', f"aevalsrc=exprs='{expr}':s=48000:d={seconds}", '-c:v', 'libx264', '-preset', 'ultrafast',
       '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', path)
    return path


def make_words(path):
    words = []
    for i, (a, b) in enumerate(BURSTS):
        mid = (a + b) / 2
        words.append({'word': ' ' + WORDS[2 * i], 'start': a + 0.02, 'end': mid - 0.02})
        words.append({'word': ' ' + WORDS[2 * i + 1] + '.', 'start': mid, 'end': b - 0.02})
    Path(path).write_text(json.dumps({'text': '', 'segments': [{'start': 0, 'end': 10, 'words': words,
                                                                 'no_speech_prob': 0.01, 'avg_logprob': -0.2}]}))
    return path


@pytest.fixture(scope='module')
def media(tmp_path_factory):
    font = find_font()
    if font is None:
        pytest.skip('no TrueType font found')
    d = tmp_path_factory.mktemp('media')
    (d / 'Video').mkdir()
    (d / 'Audio').mkdir()
    aroll = make_clip(d / 'Video' / 'ARoll-Take1.mp4')
    broll = make_clip(d / 'Video' / 'BRoll-Detail.mp4', 6.0, speech=False, color='0x806040')
    words = make_words(d / 'Audio' / 'ARoll-Take1.json')          # found by prep in the Audio/ sibling
    shutil.copy(font, d / 'font.ttf')
    (d / 'banned.txt').write_text('# test list\nforbiddenword\n')
    style = {
        'platforms': ['instagram_reels', 'youtube_shorts', 'tiktok'],
        'cover': {'font': str(d / 'font.ttf'), 'color': '#F2EDE0', 'size': 72, 'case': 'upper',
                  'anchor': 'center', 'seconds': 1.0},
        'captions': {'font': str(d / 'font.ttf'), 'size': 64, 'style': 'phrase', 'placement': 'safe-lower',
                     'max_chars_per_line': 32, 'min_cue_s': 0.5, 'max_cue_s': 2.8},
        'audio': {'loudnorm': 'two-pass', 'target_i': -16, 'true_peak': -1.5, 'lra': 11},
        'qa': {'banned_words_file': str(d / 'banned.txt')},
        'resolve': {'grade': {'camera_input': 'Rec.709 Gamma 2.4', 'lut_resolve': 'Test/house.cube',
                              'vignette': 0.035, 'voice_gain_db': 4.0, 'face_ire': 55}},
    }
    (d / 'resources').mkdir()
    (d / 'resources' / 'reel-style.json').write_text(json.dumps(style))
    return {'dir': d, 'aroll': aroll, 'broll': broll, 'words': words, 'style': d / 'resources' / 'reel-style.json'}


def edit_doc(media, **over):
    e = {
        'id': 'test-piece', 'project': 'Test Project', 'timeline': 'Test - Reel',
        'cover_text': 'Test cover', 'fps': 30000 / 1001,
        'clips': {'C1': {'path': str(media['aroll']), 'words': str(media['words'])},
                  'C2': {'path': str(media['broll'])}},
        'hook': {'k': 'H'},
        'spine': [{'k': 'H', 'clip': 'C1', 'in_s': 4.0, 'out_s': 7.6, 'framing': 'wide'},
                  {'k': 'K1', 'clip': 'C1', 'in_s': 0.1, 'out_s': 9.6, 'framing': 'tight', 'shift_px': [4, 30]}],
        'punches': [{'k': 'P1', 'clip': 'C2', 'src_in_s': 1.0, 'dur_s': 2.0, 'at_s': 8.0, 'shows': 'detail'}],
        'grade': {'shots': {
            'A': {'items': ['H', 'K1'], 'stills': {'A1': 30, 'A2': 200}, 'faces': {'A1': [400, 600, 700, 900],
                                                                                 'A2': [400, 600, 700, 900]}},
            'BR': {'items': ['P1'], 'stills': {'BR': 270},
                   'match_wall': {'box': [100, 400, 900, 1400], 'ref_shot': 'A', 'ref_still': 0,
                                  'ref_box': [100, 400, 900, 1400]}}}},
    }
    e.update(over)
    return e


def write_edit(work, doc):
    work.mkdir(parents=True, exist_ok=True)
    p = work / 'edit.json'
    p.write_text(json.dumps(doc, indent=1))
    return p


def cli(*args, env=None):
    return subprocess.run([sys.executable, str(REEL_PY), *map(str, args)], capture_output=True, text=True,
                          env={**os.environ, 'REEL_NO_REEXEC': '1', **(env or {})})


# ---------------------------------------------------------------- prep

def test_prep_writes_compact_md(media, tmp_path):
    note = tmp_path / 'note.md'
    note.write_text('# Piece\n\n## Editor Brief\n\nOpen on the gamma line.\n- Footage: take 1\n\n'
                    'Cover title (public-safe): TEST COVER\n\n## History\n\nold stuff\n')
    work = tmp_path / 'work'
    r = cli('prep', '--work', work, '--footage', media['aroll'], media['broll'], '--note', note,
            '--style', media['style'], '--no-transcribe')
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(r.stdout.strip().splitlines()) <= 5
    md = (work / 'prep.md').read_text()
    assert '### C1: ARoll-Take1.mp4' in md and '### C2: BRoll-Detail.mp4' in md
    assert '[0.22-0.98] alpha beta.' in md                     # one phrase per burst, not per word
    assert '[2.22-2.98] gamma delta.' in md
    assert 'Open on the gamma line.' in md and 'Cover title (public-safe): TEST COVER' in md
    assert 'old stuff' not in md                               # only the Editor Brief section
    pj = json.loads((work / 'prep.json').read_text())
    c1 = pj['clips']['C1']
    assert c1['words_source'] == 'found' and c1['words'].endswith('Audio/ARoll-Take1.json')
    assert abs(c1['fps'] - 29.97) < 0.01 and c1['audio_rate'] == 48000 and c1['display'] == [1080, 1920]
    # valleys between the bursts, each >= 120 ms, both bands quiet
    gaps = [(1.0, 2.2), (3.0, 4.2), (5.0, 6.2), (7.0, 8.2)]
    for a, b in gaps:
        assert any(v[0] >= a - 0.05 and v[1] <= b + 0.05 and v[1] - v[0] >= 0.5 for v in c1['valleys']), (a, b)
    assert all(v[1] - v[0] >= 0.12 for v in c1['valleys'])
    assert '  ~ ' in md
    assert Path(c1['sheet']).exists() and Path(pj['clips']['C2']['sheet']).exists()
    assert pj['clips']['C2']['words'] is None
    assert len(md) // 4 < 12000


# ---------------------------------------------------------------- build (dry run)

def test_build_dry_run_plans_resolve_calls(media, tmp_path, monkeypatch):
    monkeypatch.setenv('REEL_LOCK', str(tmp_path / 'lock' / 'resolve.lock'))
    ep = write_edit(tmp_path / 'piece', edit_doc(media))
    before = ep.read_text()
    r = cli('build', '--edit', ep, '--style', media['style'], '--version', 'v1', '--dry-run',
            env={'REEL_LOCK': str(tmp_path / 'lock' / 'resolve.lock')})
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(r.stdout.strip().splitlines()) <= 10
    assert not (tmp_path / 'lock' / 'resolve.lock').exists()    # dry run never takes the lock
    assert ep.read_text() == before                            # dry run never edits edit.json
    b = json.loads((tmp_path / 'piece' / 'build-v1.json').read_text())
    assert b['status'] == 'ok' and b['dry_run'] is True
    names = [c[0] for c in b['resolve_calls']]
    order = ['connect', 'open_project', 'import_media', 'set_clip_input', 'build_timeline', 'set_transform',
             'export_stills', 'apply_grade', 'add_graphics', 'voice_chain', 'render', 'export_drp', 'close']
    firsts = [names.index(n) for n in order]
    assert firsts == sorted(firsts), names
    assert names.count('apply_grade') == 3 and names.count('set_clip_input') == 2
    bt = next(c[1] for c in b['resolve_calls'] if c[0] == 'build_timeline')
    assert bt['name'] == 'Test - Reel v1'
    assert [x[1:] for x in bt['spine']] == [[119, 228], [2, 288]]             # floor in, ceil out
    assert bt['punches'][0][1:] == [29, 60, 240, 60]                          # src_in, len, record, timeline len
    st = next(c[1] for c in b['resolve_calls'] if c[0] == 'set_transform')
    assert st['idx'] == 1 and abs(st['zoom'] - 1.067 * 1.12) < 1e-6
    assert abs(st['pan'] - 4 / 0.9375) < 0.01 or abs(st['pan'] - 4.0) < 0.01  # display-derived calibration
    assert st['tilt'] == -30.0
    ag = [c[1] for c in b['resolve_calls'] if c[0] == 'apply_grade']
    assert ag[1]['geom']['w'] < 1.35 and ag[0]['geom']['w'] == 1.35          # vignette follows the punch-in
    assert all(c.get('drx') is None for c in ag)                             # no post_drx: same calls as before
    assert all(not (c.get('override')) for c in (b['resolve']['grade'].get('cameras') or {}).values())
    assert Path(b['graphics']['captions_mov']).exists() and Path(b['graphics']['cover_mov']).exists()
    assert (tmp_path / 'piece' / '.reel-cache' / '.gitignore').read_text() == '*\n'
    assert b['gates']['aroll'].startswith('ok')


def test_build_gate_fails_on_short_aroll_and_banned_cover(media, tmp_path):
    doc = edit_doc(media)
    doc['spine'][0]['out_s'] = 5.6          # hook 1.6 s on the speaker, under the 3.0 s hold
    ep = write_edit(tmp_path / 'short', doc)
    r = cli('build', '--edit', ep, '--style', media['style'], '--version', 'v1', '--dry-run')
    assert r.returncode == 2 and 'gate aroll' in r.stdout
    ep2 = write_edit(tmp_path / 'banned', edit_doc(media, cover_text='A forbiddenword cover'))
    r = cli('build', '--edit', ep2, '--style', media['style'], '--version', 'v1', '--dry-run')
    assert r.returncode == 2 and 'gate public-safe' in r.stdout and 'forbiddenword' in r.stdout


def test_edges_fix_moves_edge_and_keeps_punch_on_its_moment(media, tmp_path):
    doc = edit_doc(media)
    doc['spine'][0]['in_s'] = 4.3            # inside a burst: must move earlier into the quiet
    doc['punches'][0]['at_s'] = 7.0
    ep = write_edit(tmp_path / 'fix', doc)
    style = json.loads(media['style'].read_text())
    plan = reel.normalize(doc, ep, style)
    p_src_before = plan['punches'][0]['at'] - plan['spine'][1]['rec_in'] + plan['spine'][1]['src_in']
    g = reel.run_gates(plan, tmp_path / 'fix' / '.reel-cache')
    assert g['moved'] and g['moved'][0].startswith('H in ')
    assert plan['spine'][0]['src_in'] / plan['fps'] <= 4.2
    p = plan['punches'][0]
    assert p['at'] - plan['spine'][1]['rec_in'] + plan['spine'][1]['src_in'] == p_src_before
    reel.write_back(doc, ep, plan)
    assert json.loads(ep.read_text())['spine'][0]['in_s'] <= 4.2


def test_continuous_join_is_not_an_edge_and_overlap_fails(media, tmp_path):
    doc = edit_doc(media)
    doc['spine'][1:] = [{'k': 'K1', 'clip': 'C1', 'in_s': 0.1, 'out_s': 4.5, 'framing': 'tight'},
                        {'k': 'K2', 'clip': 'C1', 'in_s': 4.5, 'out_s': 9.6, 'framing': 'wide'}]
    doc['grade']['shots']['A']['items'] = ['H', 'K1', 'K2']
    doc['edge_exceptions'] = {'K2 in': 'set on purpose: a continuous join still gets no fade'}
    ep = write_edit(tmp_path / 'cont', doc)
    style = json.loads(media['style'].read_text())
    plan = reel.normalize(doc, ep, style)
    k1, k2 = plan['spine'][1], plan['spine'][2]
    assert k1['src_out'] == k2['src_in'] and k1['rec_out'] == k2['rec_in']   # rounding snapped shut
    assert k1['fades'][1] == 0 and k2['fades'][0] == 0
    assert plan['continuous'] == {'K1 out', 'K2 in'}
    g = reel.run_gates(plan, tmp_path / 'cont' / '.reel-cache')          # 4.5 s is mid-burst
    assert not any(m.startswith(('K1 out', 'K2 in')) for m in g['moved'])
    assert k1['src_out'] == k2['src_in']
    doc['spine'][1]['out_s'] = 4.7                                       # 0.2 s plays twice
    with pytest.raises(reel.GateError, match='overlaps'):
        reel.normalize(doc, write_edit(tmp_path / 'over', doc), style)


# ---------------------------------------------------------------- whole words

def tone_word(path, spans, seconds=6.0, floor=0.003):
    """Speech-like spans (start, end, level at start, level at end) over a steady room noise."""
    expr = '+'.join(f'between(t,{a},{b})*({v0}+({v1}-{v0})*(t-{a})/({b}-{a}))' for a, b, v0, v1 in spans)
    ff('-f', 'lavfi', '-i', f"aevalsrc=exprs='0.5*sin(2*PI*300*t)*({expr})+{floor}*(random(0)*2-1)':s=48000:d={seconds}",
       '-c:a', 'pcm_s16le', path)
    return path


def gap(path, t, side):
    cc = reel.cut_check()
    return cc.word_gap(cc.loudness(cc.decode(str(path))), t, side)


def test_word_gap_keeps_the_end_of_a_word(tmp_path):
    # the word decays until 2.30, the next one starts at 2.40; the transcript says the word ends at 2.00
    w = tone_word(tmp_path / 'decay.wav', [(1.0, 2.0, 0.8, 0.8), (2.0, 2.30, 0.8, 0.02), (2.40, 3.0, 0.8, 0.8)])
    assert 2.25 <= gap(w, 2.00, 1) <= 2.40
    assert gap(w, 2.36, 1) == pytest.approx(2.36)                     # already in the dip: left alone
    assert 2.28 <= gap(w, 2.60, -1) <= 2.40                           # an in-edge inside the next word goes back


def test_word_gap_keeps_a_final_released_t(tmp_path):
    # vowel to 2.0, 80 ms closure, 30 ms puff, then room noise
    w = tone_word(tmp_path / 'puff.wav', [(1.0, 2.0, 0.8, 0.8), (2.08, 2.11, 0.3, 0.3)])
    assert 2.11 <= gap(w, 1.95, 1) <= 2.16


def test_word_gap_keeps_a_final_s(tmp_path):
    # "years": the vowel fades by 2.04, then a 130 ms s, then quiet
    w = tone_word(tmp_path / 'years.wav', [(1.0, 2.0, 0.8, 0.8), (2.0, 2.04, 0.8, 0.03), (2.04, 2.07, 0.03, 0.03),
                                           (2.07, 2.20, 0.1, 0.1)])
    assert 2.19 <= gap(w, 2.04, 1) <= 2.25


def test_the_first_sound_of_the_next_word_is_not_a_final_t(tmp_path):
    # "time. So": a 60 ms s at 2.10, a 20 ms dip, then the vowel
    w = tone_word(tmp_path / 'so.wav', [(1.0, 2.0, 0.8, 0.8), (2.10, 2.16, 0.2, 0.2), (2.18, 2.8, 0.8, 0.8)])
    assert 2.0 <= gap(w, 1.95, 1) <= 2.10


def test_edges_never_jump_over_a_word_to_find_silence(tmp_path, capsys):
    # "here. We're": 50 ms between the words, real silence only before "here"
    w = tone_word(tmp_path / 'here.wav', [(1.50, 1.75, 0.8, 0.8), (1.80, 3.0, 0.8, 0.8)])
    cc = reel.cut_check()
    plan = {'spine': [{'in': 1.80, 'out': 3.05, 'audio': str(w)}]}
    assert cc.check_edges(plan, str(tmp_path / 'plan.json'), True, 0.40) == 3
    assert 'dip' in capsys.readouterr().out and 1.75 < plan['spine'][0]['in'] <= 1.80
    assert cc.check_edges(plan, str(tmp_path / 'plan.json'), False, 0.40) == 0


def test_a_waived_edge_still_moves_off_the_word(media, tmp_path):
    """The bug: edge_exceptions on every edge let a build cut words at the transcript's times."""
    doc = edit_doc(media)
    doc['punches'] = []
    doc['spine'][1]['out_s'] = 8.9                                    # the word sounds until 9.0
    doc['edge_exceptions'] = {'K1 out': 'run-together words', 'H in': 'run-together words'}
    ep = write_edit(tmp_path / 'waived', doc)
    plan = reel.normalize(doc, ep, json.loads(media['style'].read_text()))
    g = reel.run_gates(plan, tmp_path / 'waived' / '.reel-cache')
    assert any(m.startswith('K1 out 8.91->') for m in g['moved']), g['moved']
    assert plan['spine'][1]['src_out'] / plan['fps'] >= 9.0
    assert not any(m.startswith('H in') for m in g['moved'])          # 4.0 s is quiet already
    assert g['unused_exceptions'] == ['H in', 'K1 out']
    assert plan['spine'][0]['fades'][0] == 0


def test_captions_drop_a_word_that_is_mostly_after_the_cut(media, tmp_path):
    doc = edit_doc(media)
    doc['spine'][1]['out_s'] = 8.75                                   # "juliet" runs 8.6-8.98
    plan = reel.normalize(doc, tmp_path / 'edit.json', json.loads(media['style'].read_text()))
    g = reel.graphics(plan, json.loads(media['style'].read_text()), str(media['style']), tmp_path, tmp_path / 'c')
    srt = Path(g['srt']).read_text()
    assert 'india' in srt and 'juliet' not in srt


def test_captions_have_every_heard_word_of_each_cut(media, tmp_path):
    # The hook plays again inside the story, one word starts before its cut, one runs over a join in one take.
    said = [('early', 1.0, 1.6), ('one', 1.6, 2.0), ('two', 2.0, 2.4), ('half', 2.4, 3.0), ('three', 3.0, 3.4),
            ('over', 3.4, 4.0), ('four', 4.0, 4.6)]
    words = tmp_path / 'said.json'
    words.write_text(json.dumps({'segments': [{'words': [{'word': ' ' + w, 'start': a, 'end': b} for w, a, b in said]}]}))
    style = json.loads(media['style'].read_text())
    plan = {'clips': {'C': {'words': str(words)}}, 'fps': 30, 'total': 160, 'lead_frames': 4, 'tail_frames': 3,
            'cover_text': 'Title', 'platforms': ['instagram_reels'],
            'spine': [{'clip': 'C', 'src_in': 48, 'src_out': 78},      # one two (half is cut)
                      {'clip': 'C', 'src_in': 36, 'src_out': 108},     # early one two half three (over goes on)
                      {'clip': 'C', 'src_in': 108, 'src_out': 138}]}   # over four
    g = reel.graphics(plan, style, str(media['style']), tmp_path, tmp_path / 'c', stills_only=True)
    text = ' '.join(x for x in Path(g['srt']).read_text().split('\n') if x and not x[0].isdigit())
    assert text.split() == 'one two early one two half three over four'.split()


def test_captions_of_one_clip_never_show_over_another(media, tmp_path):
    clips = {}
    for i, name in enumerate(['alpha', 'bravo', 'charlie', 'delta']):
        clips[f'C{i}'] = {'words': str(tmp_path / f'{i}.json')}
        reel.write_json(tmp_path / f'{i}.json', {'segments': [{'words': [
            {'word': f'{name}{n}', 'start': n, 'end': n + 0.6} for n in range(20)]}]})
    order = [('C0', 1), ('C1', 1), ('C2', 1), ('C3', 5), ('C0', 6)]
    plan = {'clips': clips, 'fps': 30, 'total': 300, 'lead_frames': 4, 'tail_frames': 3, 'cover_text': 'Title',
            'platforms': ['instagram_reels'],
            'spine': [{'clip': c, 'src_in': a * 30, 'src_out': a * 30 + 60} for c, a in order]}
    g = reel.graphics(plan, json.loads(media['style'].read_text()), str(media['style']), tmp_path, tmp_path / 'c', stills_only=True)
    text = ' '.join(x for x in Path(g['srt']).read_text().split('\n') if x and not x[0].isdigit())
    assert text.split() == 'alpha1 alpha2 bravo1 bravo2 charlie1 charlie2 delta5 delta6 alpha6 alpha7'.split()


def test_words_check_edge_cases(media, tmp_path, monkeypatch):
    style = json.loads(media['style'].read_text())
    video = make_clip(tmp_path / 'master.mp4', 13.0)

    def heard(plan):
        return ' '.join(w[2] for s in plan['spine'] for w in reel.load_words(str(media['words']))
                        if s['src_in'] <= (w[0] + w[1]) / 2 * plan['fps'] < s['src_out'])
    doc = edit_doc(media)
    plan = reel.normalize(doc, tmp_path / 'edit.json', style)
    whole = heard(plan)
    monkeypatch.setenv('FAKE_HEARD', '')                              # nothing heard is no proof of a cut
    assert reel.check_words(video, plan, tmp_path)['status'] == 'warn'
    monkeypatch.setenv('FAKE_HEARD', whole.replace('juliet.', 'juliette'))   # another spelling
    assert reel.check_words(video, plan, tmp_path)['status'] == 'warn'
    doc['spine'][1]['out_s'] = 8.75                                   # under half of "juliet" (8.6-8.98) kept
    cut = reel.normalize(doc, tmp_path / 'edit.json', style)
    monkeypatch.setenv('FAKE_HEARD', heard(cut))
    c = reel.check_words(video, cut, tmp_path)
    assert c['status'] == 'fail' and 'juliet' in c['detail']


def test_half_a_word_at_a_clean_edge_is_a_warning(media, tmp_path, monkeypatch):
    video = make_clip(tmp_path / 'master.mp4', 13.0)
    doc = edit_doc(media)
    doc['spine'][1]['out_s'] = 8.80                                   # 55% of "juliet" by an early transcript
    plan = reel.normalize(doc, tmp_path / 'edit.json', json.loads(media['style'].read_text()))
    monkeypatch.setenv('FAKE_HEARD', ' '.join(
        w[2] for s in plan['spine'] for w in reel.load_words(str(media['words']))
        if s['src_in'] <= (w[0] + w[1]) / 2 * plan['fps'] < s['src_out'] and 'juliet' not in w[2]))
    for cut, status in ((True, 'fail'), (False, 'warn')):             # the sound at the edge decides
        monkeypatch.setattr(reel, 'cuts_sound', lambda *a: cut)
        got = reel.check_words(video, plan, tmp_path)
        assert got['status'] == status and 'juliet' in got['detail']


def test_a_hand_set_cdl_is_not_a_passthrough():
    """display_referred "none" skips every passthrough shot, so listing a fixed CDL there dropped its grade."""
    cdl = {'slope': 0.85, 'offset': [0.006, 0.01, 0.009], 'sat': 0.68}
    plan = {'spine': [{'k': 'H', 'clip': 'C1'}], 'punches': [], 'clips': {'C1': {}}, 'probes': {}}
    gr = {'cdl': {'C1': {'slope': 1.0}}}
    assert reel.apply_cdl_overrides({'grade': {'shots': {'C1': {'items': ['H'], 'cdl': cdl}}}}, plan, gr) == []
    assert gr['cdl']['C1'] == cdl
    gr = {'cdl': {'C1': {'slope': 1.0}}}
    assert reel.apply_cdl_overrides({'grade': {'shots': {'C1': {'items': ['H'], 'cdl': 'passthrough'}}}}, plan, gr) == ['C1']


def test_a_written_back_edge_keeps_its_frame():
    fps = 30000 / 1001
    for f in range(0, 9000, 7):
        assert reel.fl(round(f / fps, 4) * fps) == f and reel.ce(round(f / fps, 4) * fps) == f


def test_missing_edge_words():
    exp = [('H', 'first', "We're"), ('H', None, 'remodeling'), ('H', 'last', 'time.'),
           ('K8', 'first', 'work'), ('K8', None, 'this'), ('K8', 'last', 'house.')]
    assert reel.missing_edge_words(exp, "We\u2019re remodeling time work this house".split()) == []
    assert reel.missing_edge_words(exp, 'remodeling time. work this out.'.split()) == [
        ('H', 'first', "We're"), ('K8', 'last', 'house.')]
    assert reel.missing_edge_words(exp, "We're remodelling time work that house".split()) == []   # inner slips pass
    assert reel.missing_edge_words([('K3', 'first', '2018-19')], ['2018', '19,']) == []


def test_qa_fails_on_a_cut_off_last_word(media, tmp_path, monkeypatch):
    plan = reel.normalize(edit_doc(media), tmp_path / 'edit.json', json.loads(media['style'].read_text()))
    video = make_clip(tmp_path / 'master.mp4', 13.0)
    whole = ' '.join(w[2] for s in plan['spine'] for w in reel.load_words(str(media['words']))
                     if s['src_in'] <= (w[0] + w[1]) / 2 * plan['fps'] < s['src_out'])
    monkeypatch.setenv('FAKE_HEARD', whole)
    assert reel.check_words(video, plan, tmp_path)['status'] == 'pass', reel.check_words(video, plan, tmp_path)
    monkeypatch.setenv('FAKE_HEARD', whole.replace('juliet', 'jewel'))
    c = reel.check_words(video, plan, tmp_path)
    assert c['status'] == 'fail' and 'K1 last word "juliet."' in c['detail']
    monkeypatch.setenv('FAKE_HEARD_LARGE', whole)                     # the second model hears it: not a fail
    assert reel.check_words(video, plan, tmp_path)['status'] == 'warn'
    doc = edit_doc(media)
    doc['spine'][1]['out_s'] = 8.9                                    # unless the cut is inside the sound
    cut = reel.normalize(doc, tmp_path / 'edit.json', json.loads(media['style'].read_text()))
    assert reel.check_words(video, cut, tmp_path)['status'] == 'fail'


# ---------------------------------------------------------------- build (FakeBackend, full pipeline)

def fake_backend(tmp_path, loud):
    import numpy as np
    tifffile = pytest.importorskip('tifffile')

    def still(path):
        y = np.linspace(0.30, 0.55, 1920)[:, None, None] * np.ones((1920, 1080, 3))
        y[600:900, 400:700] = 0.52
        y[..., 2] *= 0.97
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        tifffile.imwrite(str(path), (np.clip(y, 0, 1) * 65535).astype(np.uint16))

    be = reel.FakeBackend(still_fn=still)

    def render(path, frames):
        gfx = next(c[1] for c in reversed(be.calls) if c[0] == 'add_graphics')
        amp = 8.0 if loud['on'] and not str(path).endswith('-r2.mp4') else 0.8
        ff('-f', 'lavfi', '-i', f'testsrc2=s=1080x1920:r={FPS}', '-i', gfx['captions'], '-i', gfx['cover'],
           '-f', 'lavfi', '-i', f'sine=f=300:sample_rate=48000,volume={amp}',
           '-filter_complex', '[0][1]overlay=eof_action=pass[a];[a][2]overlay=eof_action=pass[v]',
           '-map', '[v]', '-map', '3:a', '-frames:v', frames, '-c:v', 'libx264', '-preset', 'ultrafast',
           '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-ar', '48000', '-shortest', path)

    be.render_fn = render
    return be


def run_build(ep, style, version, backend, dry=False):
    a = reel.parser().parse_args(['build', '--edit', str(ep), '--style', str(style), '--version', version]
                                 + (['--dry-run'] if dry else []))
    code = reel.cmd_build(a, backend=backend)
    return code, json.loads((ep.parent / f'build-{version}.json').read_text())


def test_build_full_with_fake_backend_caches_grade(media, tmp_path, monkeypatch):
    monkeypatch.setenv('REEL_LOCK', str(tmp_path / 'resolve.lock'))
    ep = write_edit(tmp_path / 'full', edit_doc(media))
    loud = {'on': False}

    be = fake_backend(tmp_path, loud)
    code, b = run_build(ep, media['style'], 'v1', be)
    assert code == 0, b.get('error')
    assert not (tmp_path / 'resolve.lock').exists()                 # released in finally
    assert b['resolve']['grade']['stills_cached'] is False and b['resolve']['grade']['solve_cached'] is False
    cdl = b['resolve']['grade']['cdl']
    assert set(cdl) == {'A', 'BR'} and 0.75 <= cdl['A']['slope'] <= 2.0
    master = Path(b['finish']['master'])
    assert master.exists() and Path(b['resolve']['drp']).exists()
    assert b['qa']['verdict'] in ('pass', 'warn')
    q = json.loads(Path(b['qa']['report']).read_text())
    assert q['checks']['cover.present']['status'] == 'pass'
    assert Path(b['qa']['sheet']).exists()

    # v2: caption/cover tweak -> graphics remade, stills + solve reused
    doc = json.loads(ep.read_text())
    doc['cover_text'] = 'Test cover two'
    ep.write_text(json.dumps(doc))
    be2 = fake_backend(tmp_path, loud)
    code, b2 = run_build(ep, media['style'], 'v2', be2)
    assert code == 0, b2.get('error')
    assert 'export_stills' not in [c[0] for c in be2.calls]
    assert b2['resolve']['grade']['solve_cached'] is True and b2['graphics']['cached'] is False
    assert b2['resolve']['grade']['cdl'] == cdl

    # v3: the hook moves -> what is on screen at still A1 changes -> stills + solve again.
    # The export also peaks hot -> no whole-mix re-render; finish + peak_guard hold the ceiling.
    doc['spine'][0]['in_s'] = 3.9
    doc['spine'][0]['out_s'] = 7.5
    ep.write_text(json.dumps(doc))
    loud['on'] = True
    be3 = fake_backend(tmp_path, loud)
    code, b3 = run_build(ep, media['style'], 'v3', be3)
    assert code == 0, b3.get('error')
    assert 'export_stills' in [c[0] for c in be3.calls]
    assert b3['resolve']['grade']['stills_cached'] is False
    assert b3['graphics']['cached'] is False                         # the spine moved, captions re-timed
    assert not b3['resolve'].get('rerender') and b3['resolve']['voice_gain_db'] == 4.0
    assert [c[0] for c in be3.calls].count('voice_chain') == 1
    fin = b3['finish']
    assert fin['true_peak'] is not None and fin['true_peak'] <= -1.2, fin

    # the same version again is refused without --force
    a = reel.parser().parse_args(['build', '--edit', str(ep), '--style', str(media['style']), '--version', 'v3'])
    assert reel.cmd_build(a, backend=fake_backend(tmp_path, loud)) == 2
    assert json.loads((ep.parent / 'build-v3.json').read_text())['status'] == 'ok'   # record kept


def test_resolve_backend_injects_resolve_into_resolve_ops(monkeypatch):
    from unittest import mock
    fake = mock.MagicMock(name='resolve')
    pm = fake.GetProjectManager.return_value
    pm.GetProjectListInCurrentFolder.return_value = []
    monkeypatch.setattr(reel, 'connect_resolve', lambda: fake)
    be = reel.ResolveBackend()
    be.connect()
    assert be.ops['resolve'] is fake and callable(be.ops['build_timeline'])
    assert be.open_project('Test Project') == 'created'
    pm.CreateProject.assert_called_once_with('Test Project')
    be.p.SetSetting.assert_any_call('colorScienceMode', 'davinciYRGBColorManagedv2')
    be.p.SetSetting.assert_any_call('colorSpaceOutputToneMapping', 'None')
    pm.GetProjectListInCurrentFolder.return_value = ['Test Project']
    assert be.open_project('Test Project') == 'opened'


def test_new_project_on_a_fresh_resolve(monkeypatch):
    from unittest import mock
    fake = mock.MagicMock(name='resolve')
    pm = fake.GetProjectManager.return_value
    cur = pm.GetCurrentProject.return_value
    pm.GetProjectListInCurrentFolder.return_value = ['Other']
    monkeypatch.setattr(reel, 'connect_resolve', lambda: fake)
    monkeypatch.setattr(reel.time, 'sleep', lambda s: None)
    be = reel.ResolveBackend()
    be.connect()
    cur.GetName.return_value, cur.GetTimelineCount.return_value = 'Untitled Project', 0
    root = cur.GetMediaPool.return_value.GetRootFolder.return_value
    root.GetClipList.return_value, root.GetSubFolderList.return_value = [], []
    pm.CreateProject.side_effect = [None, mock.MagicMock()]
    assert be.open_project('New') == 'created'                      # the second try, from a page
    fake.OpenPage.assert_called_once_with('media')
    pm.SaveProject.assert_not_called()
    pm.CreateProject.side_effect = [None, None]
    with pytest.raises(RuntimeError, match='gives no reason'):      # not "project exists"
        be.open_project('New')
    pm.CreateProject.side_effect = None
    root.GetSubFolderList.return_value = ['Bin']                    # work in it, or no answer: saved first
    be.open_project('New')
    root.GetSubFolderList.return_value, root.GetClipList.return_value = [], None
    be.open_project('New')
    cur.GetMediaPool.return_value = None
    be.open_project('New')
    assert pm.SaveProject.call_count == 3
    pm.CreateProject.reset_mock()
    pm.SaveProject.return_value = False                             # not saved: nothing is replaced
    with pytest.raises(RuntimeError, match='could not save'):
        be.open_project('New')
    pm.CreateProject.assert_not_called()


def test_build_refuses_when_lock_held(media, tmp_path, monkeypatch):
    monkeypatch.setenv('REEL_LOCK', str(tmp_path / 'resolve.lock'))
    reel.lock_acquire('other-session', 'busy', pid=os.getpid())
    ep = write_edit(tmp_path / 'locked', edit_doc(media))
    code, b = run_build(ep, media['style'], 'v1', reel.FakeBackend())
    assert code == 3 and b['error'].startswith('LOCKED') and 'other-session' in b['error']


# ---------------------------------------------------------------- qa

def draw_cover(path, media, text='TEST COVER'):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new('RGBA', (1080, 1920))
    ImageDraw.Draw(im).text((540, 900), text, font=ImageFont.truetype(str(media['dir'] / 'font.ttf'), 110),
                            fill=(242, 237, 224, 255), anchor='mm')
    im.save(path)
    return im


def test_cover_check_reads_the_letters_not_the_background(media, tmp_path):
    from PIL import Image
    sky = Image.new('RGB', (1080, 1920), (236, 233, 224))        # a bright sky, close to the cover color
    sky.paste((120, 90, 70), (300, 600, 780, 1300))              # a face
    cover = draw_cover(tmp_path / 'cover.png', media)
    on = sky.copy()
    on.paste(cover, mask=cover)
    other = sky.copy()
    other.paste(draw_cover(tmp_path / 'other.png', media, 'NOT THIS ONE'), mask=Image.open(tmp_path / 'other.png'))

    def check(frame):
        grabs = {}
        for n, im in ((15, frame), (40, sky)):
            grabs[n] = tmp_path / f'{n}.png'
            im.save(grabs[n])
        return reel.cover_present(tmp_path / 'captions.ass', 30, grabs)[0]
    assert check(on) == 'pass'
    assert check(sky) == 'fail'
    assert check(other) == 'fail'
    assert reel.cover_present(None, 30, {}) == ('na', None)


def test_qa_on_synthetic_video(media, tmp_path):
    work = tmp_path / 'qa'
    ep = write_edit(work, edit_doc(media))
    video = work / 'plain_v1.mp4'
    ff('-f', 'lavfi', '-i', f'testsrc2=s=1080x1920:r={FPS}', '-f', 'lavfi', '-i', 'sine=f=300:sample_rate=48000',
       '-frames:v', 392, '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
       '-shortest', video)
    ass = work / 'captions.ass'
    ass.write_text('[Script Info]\nPlayResX: 1080\nPlayResY: 1920\n\n[V4+ Styles]\n'
                   'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, '
                   'Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, '
                   'Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n'
                   'Style: Default,Arial,64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,'
                   '2,81,156,696,1\n\n[Events]\n'
                   'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
                   'Dialogue: 0,0:00:00.00,0:00:01.50,Default,,0,0,0,,gamma delta\n'
                   'Dialogue: 0,0:00:01.50,0:00:03.00,Default,,0,0,0,,echo foxtrot\n'
                   'Dialogue: 0,0:00:04.00,0:00:05.00,Default,,0,0,0,,forbiddenword here\n')
    draw_cover(work / 'cover.png', media)
    r = cli('qa', '--video', video, '--edit', ep, '--ass', ass, '--style', media['style'])
    assert r.returncode == 3, r.stdout + r.stderr                # no cover drawn, banned word in captions
    assert len(r.stdout.strip().splitlines()) <= 10
    q = json.loads((work / 'plain_v1.qa.json').read_text())
    assert q['verdict'] == 'fail'
    assert q['checks']['cover.present']['status'] == 'fail'
    assert q['checks']['text.banned_words']['status'] == 'fail'
    assert q['checks']['video.black_frames']['status'] == 'pass'
    assert q['sheet_counts'] == {'cuts': 3, 'captions': 3}        # H|K1 join, P1 in, P1 out
    from PIL import Image
    im = Image.open(work / 'plain_v1.qa-sheet.jpg')
    assert im.size[0] <= 1600 and im.size[1] < 2400
    assert len(json.dumps(q)) < 8000


# ---------------------------------------------------------------- lock

def test_lock_acquire_release_status(tmp_path):
    env = {'REEL_LOCK': str(tmp_path / 'resolve.lock')}
    assert cli('lock', 'status', env=env).stdout.strip() == 'free'
    r = cli('lock', 'acquire', '--owner', 'biz-a', '--note', 'build v1', env=env)
    assert r.returncode == 0 and r.stdout.startswith('acquired')
    info = json.loads((tmp_path / 'resolve.lock').read_text())
    assert set(info) == {'owner', 'pid', 'host', 'started_at', 'note'} and info['owner'] == 'biz-a'
    r = cli('lock', 'acquire', '--owner', 'biz-b', env=env)
    assert r.returncode == 3 and 'biz-a' in r.stdout
    assert 'held by biz-a' in cli('lock', 'status', env=env).stdout
    assert cli('lock', 'release', '--owner', 'biz-b', env=env).returncode == 3
    assert cli('lock', 'release', '--owner', 'biz-a', env=env).stdout.strip() == 'released'
    assert not (tmp_path / 'resolve.lock').exists()


def test_lock_stale_takeover(tmp_path, monkeypatch):
    monkeypatch.setenv('REEL_LOCK', str(tmp_path / 'resolve.lock'))
    dead = subprocess.Popen([sys.executable, '-c', 'pass'])
    dead.wait()
    reel.lock_acquire('crashed', pid=dead.pid)
    got, msg = reel.lock_acquire('biz-b', pid=os.getpid())
    assert got and 'stale' in msg and 'crashed' in msg
    reel.lock_release('biz-b')
    reel.lock_acquire('old', pid=0)
    info = json.loads((tmp_path / 'resolve.lock').read_text())
    info['started_at'] = time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(time.time() - 5 * 3600))
    (tmp_path / 'resolve.lock').write_text(json.dumps(info))
    got, msg = reel.lock_acquire('biz-c', pid=os.getpid())
    assert got and 'older than 4 h' in msg
    got, msg = reel.lock_acquire('biz-c', pid=os.getpid())    # same owner: re-entrant, not re-acquired
    assert got is False
    reel.lock_release('biz-c')


def test_lock_live_pid_blocks(tmp_path, monkeypatch):
    monkeypatch.setenv('REEL_LOCK', str(tmp_path / 'resolve.lock'))
    reel.lock_acquire('live', pid=os.getpid())
    with pytest.raises(reel.BackendError, match='LOCKED'):
        reel.lock_acquire('other', pid=os.getpid())
    reel.lock_release('live')


def test_help_lists_subcommands():
    r = cli('--help')
    assert r.returncode == 0 and all(s in r.stdout for s in ('prep', 'build', 'qa', 'lock'))
    r = cli('build', '--help')
    assert '"spine"' in r.stdout and '"punches"' in r.stdout


def write_style(tmp, media, **grade):
    style = json.loads(Path(media['style']).read_text())
    style['resolve']['grade'].update(grade)
    p = Path(tmp) / 'resources' / 'reel-style.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(style))
    return p, style


def load_grade_solve():
    pytest.importorskip('numpy')
    return reel.grade_solve_mod()


def test_settings_precedence_by_camera(tmp_path):
    gs = load_grade_solve()
    assert reel.GRADE_OVERRIDE_KEYS == tuple(k for k in gs.DEFAULTS if k != 'look')
    style = {
        'resolve': {'grade': {
            'camera_input': 'Canon Cinema Gamut/Canon Log 3', 'face_ire': 55, 'sat': 0.68, 'black_code': 14,
            'by_camera': {
                'Apple Log 2': {'face_ire': 62, 'sat': 0.80, 'pivot': 0.35, 'look': 'bold', 'vignette': 0.2},
                'Canon Cinema Gamut/Canon Log 3': {'black_code': 10, 'wb_target_709': [1.0, 1.0, 1.0]},
            }}},
    }
    sp = tmp_path / 'resources' / 'reel-style.json'
    sp.parent.mkdir()
    sp.write_text(json.dumps(style))
    plain = gs.settings({}, sp)
    assert plain['face_ire'] == 55 and plain['sat'] == 0.68 and plain['black_code'] == 14
    assert plain['pivot'] == 0.40 and plain['look'] is None
    apple = gs.settings({}, sp, camera='Apple Log 2')
    assert apple['face_ire'] == 62 and apple['sat'] == 0.80 and apple['pivot'] == 0.35
    assert apple['black_code'] == 14 and apple['look'] is None and 'vignette' not in apple
    canon = gs.settings({}, sp, camera='Canon Cinema Gamut/Canon Log 3')
    assert canon['black_code'] == 10 and canon['wb_target_709'] == [1.0, 1.0, 1.0]
    assert canon['face_ire'] == 55 and canon['sat'] == 0.68
    won = gs.settings({'face_ire': 50, 'sat': 0.55}, sp, camera='Apple Log 2')
    assert won['face_ire'] == 50 and won['sat'] == 0.55 and won['pivot'] == 0.35   # grade.json beats by_camera
    other = gs.settings({}, sp, camera='Rec.709 Gamma 2.4')
    assert other['face_ire'] == 55 and other['sat'] == 0.68 and other['black_code'] == 14
    bare = tmp_path / 'resources' / 'bare.json'
    bare.write_text(json.dumps({'resolve': {'grade': {'face_ire': 51, 'sat': 0.66}}}))
    assert gs.settings({}, bare) == gs.settings({}, bare, camera='Apple Log 2')    # no by_camera: unchanged


def test_shot_input_selects_override_per_shot():
    plan = {
        'clips': {'C1': {}, 'C2': {'input': 'Apple Log 2'}, 'C3': {}},
        'probes': {'C1': {'tagged_input': 'Rec.709 Gamma 2.4'}, 'C2': {'tagged_input': 'Rec.709 Gamma 2.4'},
                   'C3': {}},
        'spine': [{'k': 'H', 'clip': 'C1'}, {'k': 'K1', 'clip': 'C3'}],
        'punches': [{'k': 'P1', 'clip': 'C2'}],
    }
    shots = {'A': {'items': ['H']}, 'B': {'items': ['K1']}, 'BR': {'items': ['P1']}}
    grade = {'camera_input': 'Canon Cinema Gamut/Canon Log 3', 'by_camera': {
        'Rec.709 Gamma 2.4': {'sat': 1.0}, 'Apple Log 2': {'sat': 0.8},
        'Canon Cinema Gamut/Canon Log 3': {'sat': 0.5}}}
    cams = reel.shot_cameras(plan, shots, grade)
    assert cams['A']['input'] == 'Rec.709 Gamma 2.4' and cams['A']['override']['sat'] == 1.0   # tag beats style
    assert cams['BR']['input'] == 'Apple Log 2' and cams['BR']['override']['sat'] == 0.8       # clip input beats tag
    assert cams['B']['input'] == 'Canon Cinema Gamut/Canon Log 3' and cams['B']['override']['sat'] == 0.5
    shots['A']['items'] = ['H', 'P1']
    with pytest.raises(reel.GateError, match='mixes input'):
        reel.shot_cameras(plan, shots, grade)
    assert reel.shot_cameras(plan, shots, {'camera_input': 'Canon Cinema Gamut/Canon Log 3'})['A']['input']


def test_solve_grade_uses_each_cameras_settings(media, tmp_path):
    gs = load_grade_solve()
    pytest.importorskip('tifffile')
    sp, style = write_style(tmp_path, media, by_camera={
        'Apple Log 2': {'face_ire': 62, 'sat': 0.80},
        'Canon Cinema Gamut/Canon Log 3': {'sat': 0.50, 'black_code': 10},
    })
    doc = edit_doc(media)
    doc['clips']['C1']['input'] = 'Apple Log 2'
    doc['clips']['C2']['input'] = 'Canon Cinema Gamut/Canon Log 3'
    doc['grade']['face_ire'] = 48                                            # grade.json beats by_camera 62
    ep = write_edit(tmp_path / 'mix', doc)
    plan = reel.normalize(doc, ep, style)
    rec = reel.solve_grade(doc, plan, style, str(sp), fake_backend(tmp_path, {'on': False}),
                           tmp_path / 'mix' / '.reel-cache', False)
    assert rec['cdl']['A']['sat'] == 0.80 and rec['cdl']['BR']['sat'] == 0.50
    assert abs(rec['cdl']['A']['anchor_ire'] - 48) < 2          # grade.json face_ire, not by_camera 62
    assert rec['cameras']['A']['input'] == 'Apple Log 2' and rec['cameras']['A']['override']['face_ire'] == 62
    assert rec['cameras']['BR']['override']['sat'] == 0.50 and 'face_ire' not in rec['cameras']['BR']['override']
    assert gs.settings({'face_ire': 48}, sp, camera='Apple Log 2')['sat'] == 0.80
    assert gs.settings({'face_ire': 48}, sp, camera='Canon Cinema Gamut/Canon Log 3')['sat'] == 0.50


def test_prep_line_names_camera_overrides():
    style = {'resolve': {'grade': {
        'camera_input': 'Canon Cinema Gamut/Canon Log 3', 'voice_gain_db': 4,
        'by_camera': {'Apple Log 2': {'face_ire': 62, 'sat': 0.8},
                      'Canon Cinema Gamut/Canon Log 3': {'black_code': 10}}}}}
    clip = {'name': 'a.mp4', 'path': '/tmp/a.mp4', 'width': 1920, 'height': 1080, 'vcodec': 'hevc',
            'pix_fmt': 'yuv422p10le', 'fps': 29.97, 'duration': 4.0, 'rotation': 0, 'words': None,
            'phrases': [], 'valleys': [], 'sheet': None, 'tagged_input': 'Apple Log 2'}
    md = reel.prep_markdown({'work': '/tmp/piece', 'clips': {'C1': clip}}, style)
    line = next(ln for ln in md.splitlines() if ln.startswith('Style: camera'))
    assert 'camera `Canon Cinema Gamut/Canon Log 3`' in line
    assert 'C1 `Apple Log 2` face_ire 62, sat 0.8' in line
    bits = reel.grade_shot_bits({'cdl': {'A': {'slope': 1.1, 'anchor_ire': 48.0}, 'BR': {'slope': 0.9}},
                                 'cameras': {'A': {'input': 'Apple Log 2', 'override': {'face_ire': 62, 'sat': 0.8}},
                                             'BR': {'input': 'Canon Cinema Gamut/Canon Log 3', 'override': {}}}})
    assert 'A slope 1.1 face 48.0 [Apple Log 2: face_ire 62, sat 0.8]' in bits
    assert 'BR slope 0.9 face -' in bits and 'Canon' not in bits.split('BR', 1)[1]


def test_dry_run_post_drx_and_per_shot_override(media, tmp_path):
    drx = tmp_path / 'resources' / 'video-pipeline' / 'house.drx'
    drx.parent.mkdir(parents=True)
    drx.write_bytes(b'drx')
    sp, _style = write_style(tmp_path, media, post_drx='resources/video-pipeline/house.drx', by_camera={
        'Apple Log 2': {'face_ire': 62, 'sat': 0.8},
        'Canon Cinema Gamut/Canon Log 3': {'black_code': 10},
    })
    doc = edit_doc(media)
    doc['clips']['C1']['input'] = 'Apple Log 2'
    doc['clips']['C2']['input'] = 'Canon Cinema Gamut/Canon Log 3'
    ep = write_edit(tmp_path / 'piece', doc)
    r = cli('build', '--edit', ep, '--style', sp, '--version', 'v1', '--dry-run')
    assert r.returncode == 0, r.stdout + r.stderr
    b = json.loads((tmp_path / 'piece' / 'build-v1.json').read_text())
    ag = [c[1] for c in b['resolve_calls'] if c[0] == 'apply_grade']
    assert ag and all(c['drx'] == str(drx.resolve()) for c in ag)
    assert 'post_drx x3' in r.stdout
    cams = b['resolve']['grade']['cameras']
    assert cams['A']['input'] == 'Apple Log 2' and cams['A']['override']['face_ire'] == 62
    assert cams['BR']['input'] == 'Canon Cinema Gamut/Canon Log 3' and cams['BR']['override']['black_code'] == 10
    assert 'Apple Log 2: face_ire 62, sat 0.8' in r.stdout
    assert 'Canon Cinema Gamut/Canon Log 3: black_code 10' in r.stdout


def test_missing_post_drx_stops_before_resolve(media, tmp_path):
    sp, _style = write_style(tmp_path, media, post_drx='resources/video-pipeline/missing.drx')
    ep = write_edit(tmp_path / 'piece', edit_doc(media))
    r = cli('build', '--edit', ep, '--style', sp, '--version', 'v1', '--dry-run')
    assert r.returncode == 2, r.stdout + r.stderr
    assert 'post_drx not found' in r.stdout
    assert 'graphics:' not in r.stdout and 'connect' not in r.stdout
    b = json.loads((tmp_path / 'piece' / 'build-v1.json').read_text())
    assert b['status'] == 'gate-fail' and 'post_drx not found' in b['error'] and 'resolve' not in b
    fails = [ln for ln in r.stdout.splitlines() if ln.startswith('FAIL')]
    assert len(fails) == 1


def test_apply_grade_loads_drx_then_node1(tmp_path):
    spec = importlib.util.spec_from_file_location('resolve_ops_under_test', HERE.parent / 'resolve_ops.py')
    ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ops)
    calls = []

    class Graph:
        def ApplyGradeFromDRX(self, path, mode):
            calls.append(('drx', path, mode))
            return self.ok_drx

        def SetLUT(self, idx, lut):
            calls.append(('lut', idx, lut))
            return self.ok_lut

    class Tool:
        def SetInput(self, *a, **k):
            return None

        def ConnectInput(self, *a, **k):
            return None

    class Comp:
        def FindTool(self, name):
            return Tool()

        def AddTool(self, *a, **k):
            return Tool()

    class Item:
        def __init__(self):
            self.graph = Graph()
            self.graph.ok_drx = True
            self.graph.ok_lut = True
            self.ok_cdl = True

        def GetNodeGraph(self):
            return self.graph

        def SetCDL(self, d):
            calls.append(('cdl', d['NodeIndex']))
            return self.ok_cdl

        def AddFusionComp(self):
            calls.append(('fusion',))
            return Comp()

    cdl = {'slope': 1.2, 'offset': [0.1, 0.0, -0.1], 'sat': 0.68}
    drx = tmp_path / 'house.drx'
    drx.write_bytes(b'drx')
    item = Item()
    assert ops.apply_grade(item, cdl, 'Test/house.cube', 0.035, str(drx)) is True
    assert [c[0] for c in calls] == ['drx', 'cdl', 'lut', 'fusion']
    assert calls[0][1:] == (str(drx), 0) and calls[1][1] == '1' and calls[2][1:] == (1, 'Test/house.cube')
    missing = tmp_path / 'nope.drx'
    with pytest.raises(RuntimeError, match='post_drx missing'):
        ops.apply_grade(Item(), cdl, 'Test/house.cube', 0, str(missing))
    item.graph.ok_drx = False
    with pytest.raises(RuntimeError, match='ApplyGradeFromDRX failed'):
        ops.apply_grade(item, cdl, 'Test/house.cube', 0, str(drx))
    item.graph.ok_drx = True
    item.ok_cdl = False
    with pytest.raises(RuntimeError, match='node 1 did not take CDL/LUT'):
        ops.apply_grade(item, cdl, 'Test/house.cube', 0, str(drx))
    bare = Item()
    bare.ok_cdl = False
    assert ops.apply_grade(bare, cdl, 'Test/house.cube', 0) is False          # no DRX: still a false, not a raise


def test_lock_same_owner_other_live_pid_queues(tmp_path, monkeypatch):
    """Two parallel builds under one owner name must not both enter Resolve."""
    monkeypatch.setenv('REEL_LOCK', str(tmp_path / 'resolve.lock'))
    got, _ = reel.lock_acquire('biz', pid=os.getpid())
    assert got
    with pytest.raises(reel.BackendError, match='LOCKED'):
        reel.lock_acquire('biz', pid=os.getppid())          # another live process, same owner
    assert reel.lock_acquire('biz', pid=os.getpid())[0] is False   # same process re-enters
    assert reel.lock_acquire('biz')[0] is False                    # manual pid-less hold re-enters
    reel.lock_release('biz')


def test_pip_box_geometry_and_snap():
    """The corner box lands where the config says, shows the full width of its segment's frame,
    swaps crop top/bottom on a 90-degree flagged clip (measured in Resolve 21.1), and a pip punch a
    few frames off its segment edges snaps onto them."""
    spine = [{'k': 'S1', 'clip': 'C1', 'src_in': 100, 'src_out': 400, 'rec_in': 0, 'rec_out': 300,
              'zoom': 1.067, 'pan': 0.0, 'tilt': 0.0, 'rotation': 0.0},
             {'k': 'S2', 'clip': 'C1', 'src_in': 500, 'src_out': 700, 'rec_in': 300, 'rec_out': 500,
              'zoom': 1.387, 'pan': 0.0, 'tilt': -120.0, 'rotation': 0.0}]
    punches = [{'k': 'P1', 'at': 3, 'len': 294, 'src_in': 600, 'len_src': 588, 'pip': 'tr'},
               {'k': 'P2', 'at': 302, 'len': 195, 'src_in': 1400, 'len_src': 390, 'pip': 'tl'}]
    probes = {'C1': {'display': [2160, 4096], 'rotation': 90}}     # DCI 4K shot vertical
    cfg = dict(reel.PIP_DEFAULTS, w=324, h=432, margin=36, top=170, view_w=1080)
    pips = reel.pip_items(spine, punches, probes, cfg)
    assert [q['seg'] for q in pips] == ['S1', 'S2']
    tr, tl = pips
    assert tr['box'] == [720, 170, 1044, 602] and tl['box'] == [36, 170, 360, 602]
    assert tr['zoom'] == pytest.approx(1.067 * 324 / 1080, abs=1e-3)
    # full width shown: no side crop at zoom 1.067 on a 1012.5-wide fit; vertical crop swapped (rotation 90)
    assert tr['crop']['CropLeft'] == pytest.approx(0, abs=1) and tr['crop']['CropRight'] == pytest.approx(0, abs=1)
    unswapped = reel.pip_items(spine, punches, {'C1': {'display': [2160, 4096], 'rotation': 0}}, cfg)[0]['crop']
    assert tr['crop']['CropTop'] == unswapped['CropBottom'] and tr['crop']['CropBottom'] == unswapped['CropTop']
    plan = {'spine': spine, 'punches': punches}
    reel.snap_pip_punches(plan)
    assert (punches[0]['at'], punches[0]['at'] + punches[0]['len']) == (0, 300)
    assert punches[0]['src_in'] == 594                          # moved back 3 timeline frames at 2 src/tl
    assert (punches[1]['at'], punches[1]['at'] + punches[1]['len']) == (300, 500)


# ---------------------------------------------------------------- ffmpeg route

def ffmpeg_edit(media, tmp_path, **over):
    """H and K1 of one take, a 60 fps cutaway, a photo cutaway, a corner box."""
    fast = tmp_path / 'screen60.mp4'
    ff('-f', 'lavfi', '-i', 'testsrc2=s=1080x1920:r=60:d=4', '-c:v', 'libx264', '-preset', 'ultrafast',
       '-pix_fmt', 'yuv420p', fast)
    photo = tmp_path / 'photo.png'
    ff('-f', 'lavfi', '-i', 'gradients=s=1600x1200:c0=0x203040:c1=0xc0a070:n=2:d=1:speed=0.00001', '-frames:v', 1, photo)
    doc = edit_doc(media, **over)
    doc['clips'].update(C3={'path': str(fast)}, L1={'path': str(photo), 'focus': [0.5, 0.5]})
    doc['punches'] = [{'k': 'P1', 'clip': 'C3', 'src_in_s': 0.2, 'dur_s': 3.6, 'at_s': 0.0, 'shows': 'screen', 'pip': 'tr'},
                      {'k': 'P2', 'clip': 'L1', 'src_in_s': 0.1, 'dur_s': 1.5, 'at_s': 8.0, 'shows': 'an old photo'}]
    doc['grade'] = {'shots': {'A': {'items': ['H', 'K1'], 'look': 'none'}, 'S': {'items': ['P1', 'P2'], 'look': 'none'}}}
    return write_edit(tmp_path / 'work', doc)


def test_ffmpeg_route_builds_the_same_plan(media, tmp_path, monkeypatch):
    monkeypatch.setenv('REEL_NO_REEXEC', '1')
    ep = ffmpeg_edit(media, tmp_path)

    def build(ver):
        a = reel.parser().parse_args(['build', '--edit', str(ep), '--style', str(media['style']),
                                      '--version', ver, '--route', 'ffmpeg'])
        code = reel.cmd_build(a)
        rec = json.loads((ep.parent / f'build-{ver}.json').read_text())
        assert rec.get('master') or code in (0, 2), rec.get('error')
        return ep.parent / f'test-piece_{ver}.mp4'
    before = ep.read_text()
    v1 = build('v1')
    plan = reel.normalize(json.loads(ep.read_text()), ep)
    assert reel.load_module('ffmpeg_backend', reel.SCRIPTS / 'ffmpeg_backend.py').count_frames(v1) == plan['total']
    assert 'photo.png' in ep.read_text() and str(tmp_path) + '/work' not in before     # the plan names the photo, not its clip

    def at(frame, box):
        import numpy as np
        x0, y0, x1, y1 = box
        r = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(v1), '-vf',
                            f'select=eq(n\\,{frame}),crop={x1 - x0}:{y1 - y0}:{x0}:{y0}', '-frames:v', '1',
                            '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'], capture_output=True, check=True)
        return np.frombuffer(r.stdout, np.uint8).astype(float).reshape(-1, 3).mean(0)
    p2 = next(p for p in plan['punches'] if p['k'] == 'P2')
    top = at(p2['at'] + 10, (0, 0, 1080, 300))
    assert top[0] < 215 and top[0] > top[2] - 90 and top.max() - top.min() < 110       # the photo, not the test pattern
    # one changed cut: only its piece is drawn again
    seg = ep.parent / '.reel-cache' / 'segments'
    first = {p.name for p in seg.iterdir()}
    doc = json.loads(ep.read_text())
    doc['spine'][1]['shift_px'] = [4, 60]
    ep.write_text(json.dumps(doc))
    build('v2')
    second = {p.name for p in seg.iterdir()}
    assert first & second and second - first
    cuts = json.loads((ep.parent / 'test-piece_v2.cuts.json').read_text())
    assert [c['k'] for c in cuts['cuts']] == ['H', 'P1', 'K1', 'P2']
    assert cuts['cuts'][0]['text'] == 'echo. foxtrot golf.' or 'foxtrot' in cuts['cuts'][0]['text']


def test_ffmpeg_route_refuses_a_camera_it_does_not_know(media, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('REEL_NO_REEXEC', '1')
    ep = ffmpeg_edit(media, tmp_path)
    doc = json.loads(ep.read_text())
    doc['clips']['C1']['input'] = 'S-Gamut3.Cine/S-Log3'
    ep.write_text(json.dumps(doc))
    a = reel.parser().parse_args(['build', '--edit', str(ep), '--style', str(media['style']), '--version', 'v1',
                                  '--route', 'ffmpeg'])
    assert reel.cmd_build(a) != 0
    assert '--route resolve' in capsys.readouterr().out
    assert not (ep.parent / 'test-piece_v1.mp4').exists()


def test_resolve_route_says_so_before_the_slow_steps(media, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('REEL_NO_REEXEC', '1')
    d = reel.doctor_mod()
    monkeypatch.setattr(reel, 'doctor_mod', lambda: d)
    monkeypatch.setattr(d, 'running', lambda: False)
    monkeypatch.setattr(d, 'APP', tmp_path)
    monkeypatch.setattr(reel, 'graphics', lambda *a, **k: pytest.fail('drew graphics for nothing'), raising=False)
    ep = write_edit(tmp_path, edit_doc(media))
    args = ['build', '--edit', str(ep), '--style', str(media['style']), '--version', 'v1', '--route', 'resolve']
    assert reel.cmd_build(reel.parser().parse_args([*args, '--attended'])) == 3
    out = capsys.readouterr().out
    assert 'not open' in out and '--route ffmpeg' in out


def test_resolve_route_needs_a_person_until_it_is_proven(media, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('REEL_NO_REEXEC', '1')
    d = reel.doctor_mod()
    monkeypatch.setattr(reel, 'doctor_mod', lambda: d)
    asked = []
    monkeypatch.setattr(d, 'resolve_ready', lambda: asked.append(1) or (False, 'Resolve is not open.'))
    ep = write_edit(tmp_path, edit_doc(media))
    args = reel.parser().parse_args(['build', '--edit', str(ep), '--style', str(media['style']), '--version', 'v1',
                                     '--route', 'resolve'])
    assert reel.cmd_build(args) == 3 and not asked                     # Resolve is not even asked
    out = capsys.readouterr().out
    assert 'NOT READY' in out and '--route ffmpeg' in out and '--attended' in out
    monkeypatch.setattr(d, 'check', lambda *a, **k: [('OK', 'app', 'here', '')])
    assert reel.cmd_doctor(args) == 3 and '--attended' in capsys.readouterr().out
    monkeypatch.setattr(d, 'NOT_READY', '')
    assert reel.cmd_doctor(args) == 0
    assert reel.cmd_build(args) == 3 and asked


# ---------------------------------------------------------------- cut-by-cut review

def reviewed(media, tmp_path, **over):
    ep = write_edit(tmp_path / 'work', edit_doc(media, **over))
    doc = json.loads(ep.read_text())
    return ep, doc, reel.cut_review().plan_id(doc)


def answer(ep, plan, cuts, **over):
    f = ep.parent / 'job.json'
    f.write_text(json.dumps({'id': 'AC-01-v1', 'cuts_plan': plan, 'cuts': cuts, **over}))
    return cli('apply', '--edit', ep, '--answers', f)


THREE = [{'k': 'H', 'clip': 'C1', 'in_s': 4.0, 'out_s': 7.6, 'framing': 'wide'},
         {'k': 'K1', 'clip': 'C1', 'in_s': 0.1, 'out_s': 3.6, 'framing': 'tight', 'shift_px': [4, 30]},
         {'k': 'K2', 'clip': 'C1', 'in_s': 8.0, 'out_s': 9.6, 'framing': 'wide'}]


def test_drop_a_talking_cut_moves_the_rest_up(media, tmp_path):
    punches = [{'k': 'P1', 'clip': 'C2', 'src_in_s': 0.5, 'dur_s': 1.0, 'at_s': 5.0},          # on K1: goes with it
               {'k': 'P2', 'clip': 'C2', 'src_in_s': 1.0, 'dur_s': 2.0, 'at_s': 2.4},          # runs from H into K1: cut short
               {'k': 'P3', 'clip': 'C2', 'src_in_s': 1.0, 'dur_s': 1.0, 'at_s': 7.3}]          # on K2: moves with it
    grade = {'shots': {'A': {'items': ['H', 'K1'], 'stills': {'A1': 30, 'A2': 150}, 'faces': {'A1': [1, 2, 3, 4], 'A2': [1, 2, 3, 4]}},
                       'B': {'items': ['K2'], 'stills': {'B1': 220}}, 'C': {'items': ['P1']}}}
    ep, doc, pid = reviewed(media, tmp_path, spine=THREE, punches=punches, grade=grade,
                            edge_exceptions={'K1 end': 'ok', 'K2 start': 'ok'})
    was = reel.normalize(doc, ep)
    r = answer(ep, pid, [{'k': 'K1', 'action': 'drop'}])
    assert r.returncode == 0, r.stdout + r.stderr
    new = json.loads(ep.read_text())
    assert [s['k'] for s in new['spine']] == ['H', 'K2']
    assert [(s['framing'], s.get('shift_px')) for s in new['spine']] == [('wide', None), ('tight', [4, 30])]   # no jump at the join
    now = reel.normalize(new, ep)
    k1 = next(s for s in was['spine'] if s['k'] == 'K1')
    gone = k1['rec_out'] - k1['rec_in']
    assert now['spine'][-1]['rec_out'] == was['spine'][-1]['rec_out'] - gone
    at = lambda plan, k: next(p for p in plan['punches'] if p['k'] == k)
    assert {p['k'] for p in now['punches']} == {'P2', 'P3'}
    assert at(now, 'P3')['at'] == at(was, 'P3')['at'] - gone
    assert abs(at(now, 'P2')['at'] + at(now, 'P2')['len'] - k1['rec_in']) <= 1
    assert new['grade']['shots']['A'] == {'items': ['H'], 'stills': {'A1': 30}, 'faces': {'A1': [1, 2, 3, 4]}}
    assert new['grade']['shots']['B'] == {'items': ['K2'], 'stills': {'B1': 220 - gone}} and 'C' not in new['grade']['shots']
    assert new['edge_exceptions'] == {'K2 start': 'ok'}
    doc['grade']['shots']['B']['faces'] = {'B1': [1, 2, 3, 4]}                                # a face box is for one shot size
    ep.write_text(json.dumps(doc))
    assert answer(ep, pid, [{'k': 'K1', 'action': 'drop'}]).returncode == 0
    assert json.loads(ep.read_text())['grade']['shots']['B'] == {'items': ['K2']}
    doc['grade']['shots']['B'].pop('faces')
    assert json.loads((ep.parent / 'edit.before-AC-01-v1.json').read_text()) == doc           # the reviewed plan is safe


def applied(doc, drops):
    """apply() on a hand-made plan: spine [(k, clip, frames, framing)], punches [(k, at, len)]."""
    rec, spine = 0, []
    for i, s in enumerate(doc['spine']):
        spine.append({**s, 'src_in': i * 1000, 'src_out': i * 1000 + s['n'], 'rec_in': rec, 'rec_out': rec + s['n']})
        rec += s['n']
    plan = {'fps': 30, 'spine': spine, 'punches': [{**p, 'len_src': p['len']} for p in doc.get('punches', [])]}
    cr = reel.cut_review()
    return cr.apply(doc, plan, [{'k': k, 'action': 'drop'} for k in drops], cr.plan_id(doc))


def seg(k, clip='C1', framing='wide', n=120, **kw):
    return {'k': k, 'clip': clip, 'n': n, 'framing': framing, **kw}


def test_a_join_that_loses_its_picture_is_hidden_again():
    doc = {'spine': [seg('A'), seg('B'), seg('C', framing='tight', shift_px=[1, 2])],
           'punches': [{'k': 'P1', 'at': 90, 'len': 60}]}
    applied(doc, ['P1'])
    assert [s['framing'] for s in doc['spine']] == ['tight', 'wide', 'tight']     # the side with fewer cuts
    assert doc['spine'][0]['shift_px'] == [1, 2] and 'shift_px' not in doc['spine'][1]


def test_a_drop_leaves_the_other_camera_alone():
    doc = {'spine': [seg('A'), seg('B', framing='tight'), seg('C'), seg('D', clip='C2', shift_px=[9, 9])]}
    applied(doc, ['B'])
    assert [(s['k'], s['framing']) for s in doc['spine']] == [('A', 'wide'), ('C', 'tight'), ('D', 'wide')]
    assert doc['spine'][2]['shift_px'] == [9, 9]


def test_grade_numbers_follow_the_stills_that_stay():
    def doc(ref):
        return {'spine': [seg('A'), seg('B', framing='tight'), seg('C', clip='C2')], 'grade': {'shots': {
            'S': {'items': ['A', 'B'], 'stills': {'x': 10, 'y': 130}, 'faces': [[0, [1, 1, 2, 2]], [1, [3, 3, 4, 4]]]},
            'W': {'items': ['C'], 'match_wall': {'ref_shot': 'S', 'ref_still': ref, 'ref_box': [0, 0, 1, 1]}}}}}
    d = doc(1)
    applied(d, ['A'])
    assert d['grade']['shots']['S'] == {'items': ['B'], 'stills': {'y': 10}, 'faces': {'y': [3, 3, 4, 4]}}
    assert d['grade']['shots']['W']['match_wall']['ref_still'] == 0
    d = doc(0)
    applied(d, ['A'])
    assert 'match_wall' not in d['grade']['shots']['W']


def test_a_picture_stays_on_its_word_when_the_new_join_is_trimmed(media, tmp_path):
    spine = [{'k': 'A', 'clip': 'C1', 'in': 0, 'out': 120, 'framing': 'wide'},
             {'k': 'B', 'clip': 'C1', 'in': 240, 'out': 288, 'framing': 'tight'},
             {'k': 'C', 'clip': 'C1', 'in': 118, 'out': 230, 'framing': 'wide'}]
    punches = [{'k': 'P1', 'clip': 'C2', 'src_in': 0, 'len': 40, 'at': 198}]                  # source frame 148 of C
    ep, doc, pid = reviewed(media, tmp_path, spine=spine, hook=None, punches=punches, grade={'shots': {}})
    r = answer(ep, pid, [{'k': 'B', 'action': 'drop'}])
    assert r.returncode == 0, r.stdout + r.stderr
    new = reel.normalize(json.loads(ep.read_text()), ep)
    c, p = new['spine'][-1], new['punches'][0]
    assert c['src_in'] + p['at'] - c['rec_in'] == 148


def test_a_trimmed_join_moves_stills_and_shortens_the_picture_at_the_end(media, tmp_path):
    spine = [{'k': 'A', 'clip': 'C1', 'in': 0, 'out': 120, 'framing': 'wide'},
             {'k': 'B', 'clip': 'C1', 'in': 160, 'out': 280, 'framing': 'tight'},
             {'k': 'C', 'clip': 'C1', 'in': 118, 'out': 238, 'framing': 'wide'}]
    ep, doc, pid = reviewed(media, tmp_path, spine=spine, hook=None,
                            punches=[{'k': 'P1', 'clip': 'C2', 'src_in': 0, 'len': 90, 'at': 270}],
                            grade={'shots': {'S': {'items': ['A', 'B', 'C'], 'stills': {'x': 10, 'y': 359}}}})
    r = answer(ep, pid, [{'k': 'B', 'action': 'drop'}])
    assert r.returncode == 0, r.stdout + r.stderr
    e = json.loads(ep.read_text())
    new = reel.normalize(e, ep)
    assert new['spine'][-1]['rec_out'] == 238 and new['punches'][0]['at'] + new['punches'][0]['len'] == 238
    assert e['grade']['shots']['S']['stills'] == {'x': 10, 'y': 237}


def test_a_cut_trimmed_for_a_dropped_neighbour_keeps_its_length(media, tmp_path):
    spine = [{'k': 'A', 'clip': 'C1', 'in': 0, 'out': 122, 'framing': 'wide'},
             {'k': 'B', 'clip': 'C1', 'in': 120, 'out': 160, 'framing': 'tight'},
             {'k': 'C', 'clip': 'C1', 'in': 180, 'out': 280, 'framing': 'wide'}]
    ep, doc, pid = reviewed(media, tmp_path, spine=spine, hook=None, grade={'shots': {}},
                            punches=[{'k': 'P1', 'clip': 'C2', 'src_in': 0, 'len': 40, 'at': 200}])
    assert answer(ep, pid, [{'k': 'B', 'action': 'drop'}]).returncode == 0
    new = reel.normalize(json.loads(ep.read_text()), ep)
    assert new['spine'][0]['rec_out'] == 120 and new['punches'][0]['at'] == 160


def test_a_dry_run_leaves_the_record_of_a_real_version(media, tmp_path):
    ep, doc, _ = reviewed(media, tmp_path)
    (ep.parent / f"{doc.get('id') or ep.parent.name}_v1.mp4").write_bytes(b'x')
    (ep.parent / 'build-v1.json').write_text('{"status": "ok"}')
    cli('build', '--edit', ep, '--style', media['style'], '--version', 'v1', '--dry-run')
    assert json.loads((ep.parent / 'build-v1.json').read_text()) == {'status': 'ok'}
    assert json.loads((ep.parent / 'build-v1.dry.json').read_text())['dry_run'] is True


def test_a_speaker_who_never_shows_gives_no_color():
    plan = {'clips': {'C1': {}, 'C2': {}}, 'spine': [{'k': 'A', 'clip': 'C1', 'rec_in': 0, 'rec_out': 100},
                                                    {'k': 'B', 'clip': 'C1', 'rec_in': 100, 'rec_out': 200}],
            'punches': [{'k': 'P1', 'clip': 'C2', 'at': 0, 'len': 100}, {'k': 'P2', 'clip': 'C2', 'at': 100, 'len': 40}]}
    shots, _ = reel.grade_shots({}, plan)
    assert shots['C1']['stills'] == {'C1_1': 150}                    # not frame 50: a picture lies on it
    plan['punches'][1]['len'] = 100
    with pytest.raises(reel.GateError, match='under a picture all the time'):
        reel.grade_shots({}, plan)


def test_a_drop_that_breaks_the_plan_is_refused(media, tmp_path):
    spine = [{'k': 'A', 'clip': 'C1', 'in_s': 0.0, 'out_s': 4.0, 'framing': 'wide'},
             {'k': 'B', 'clip': 'C1', 'in_s': 8.0, 'out_s': 9.6, 'framing': 'tight'},
             {'k': 'C', 'clip': 'C1', 'in_s': 3.6, 'out_s': 7.4, 'framing': 'wide'}]
    ep, doc, pid = reviewed(media, tmp_path, spine=spine, hook=None, punches=[], grade={'shots': {}})
    before = ep.read_text()
    r = answer(ep, pid, [{'k': 'B', 'action': 'drop'}])
    assert r.returncode == 2 and 'need an editor' in r.stdout, r.stdout + r.stderr
    assert ep.read_text() == before


def test_a_snapped_corner_box_is_written_back():
    plan = {'fps': 30, 'probes': {'C2': {'fps': 60}},
            'spine': [{'k': 'A', 'src_in': 0, 'src_out': 100, 'rec_in': 0, 'rec_out': 100},
                      {'k': 'B', 'src_in': 200, 'src_out': 300, 'rec_in': 100, 'rec_out': 200}],
            'punches': [{'k': 'P1', 'clip': 'C2', 'at': 99, 'len': 101, 'src_in': 600, 'len_src': 202, 'pip': 'tr'}]}
    edit = {'spine': [{'in': 0, 'out': 100}, {'in': 200, 'out': 300}],
            'punches': [{'k': 'P1', 'clip': 'C2', 'at_s': 3.3, 'src_in_s': 10.0, 'dur_s': 3.3667, 'pip': 'tr'}]}
    reel.snap_pip_punches(plan)
    out = Path(tempfile.mkdtemp()) / 'edit.json'
    reel.write_back(edit, out, plan)
    e = json.loads(out.read_text())['punches'][0]
    assert (e['at_s'], e['src_in_s'], e['dur_s']) == (3.3333, 10.033333, 3.3333)
    # not over a neighbour
    plan['punches'] = [{'k': 'P0', 'clip': 'C2', 'at': 60, 'len': 41, 'src_in': 0, 'len_src': 82},
                       {'k': 'P1', 'clip': 'C2', 'at': 101, 'len': 99, 'src_in': 600, 'len_src': 198, 'pip': 'tr'}]
    reel.snap_pip_punches(plan)
    assert plan['punches'][1]['at'] == 101


def test_drop_a_picture_and_pass_a_note_on(media, tmp_path):
    ep, doc, pid = reviewed(media, tmp_path)
    r = answer(ep, pid, [{'k': 'P1', 'action': 'drop'}, {'k': 'K1', 'action': 'change', 'note': 'start on "beta"'}],
               note='Darker cover', comment='Darker cover\nDrop 0:08 ...')
    assert r.returncode == 0 and r'YOUR CALL K1: DATA: "start on \"beta\""' in r.stdout
    assert 'whole piece: DATA: "Darker cover"\n' in r.stdout
    new = json.loads(ep.read_text())
    assert new['punches'] == [] and new['spine'] == doc['spine'] and list(new['grade']['shots']) == ['A']
    assert reel.normalize(new, ep)['punches'] == []


def test_apply_refuses_what_does_not_fit(media, tmp_path):
    ep, doc, pid = reviewed(media, tmp_path)
    before = ep.read_text()
    for plan, cuts, say in [('other', [{'k': 'P1', 'action': 'drop'}], 'not the plan that was reviewed'),
                            (pid, [{'k': 'S9', 'action': 'drop'}], 'do not match'),
                            (pid, [{'k': 'H', 'action': 'drop'}, {'k': 'K1', 'action': 'drop'}], 'nothing is left')]:
        r = answer(ep, plan, cuts)
        assert r.returncode == 2 and say in r.stdout, r.stdout + r.stderr
        assert ep.read_text() == before
    r = answer(ep, pid, [])
    assert r.returncode == 0 and ep.read_text() == before


def test_drop_the_hook_and_unnamed_cuts(media, tmp_path):
    spine = [{k: v for k, v in s.items() if k != 'k'} for s in THREE]
    ep, doc, pid = reviewed(media, tmp_path, spine=spine, hook=None, punches=[], grade={'shots': {}})
    ks = [s['k'] for s in reel.normalize(doc, ep)['spine']]
    r = answer(ep, pid, [{'k': ks[0], 'action': 'drop'}])
    assert r.returncode == 0, r.stdout + r.stderr
    new = json.loads(ep.read_text())
    assert [s['k'] for s in new['spine']] == ks[1:]
    assert reel.normalize(new, ep)['spine'][0]['rec_in'] == 0


def test_cut_flashes_finds_one_stray_frame(tmp_path):
    # 40 grey frames, a cut at 20 (two shades), frame 19 white: the one-frame gap flash
    v = tmp_path / 'flash.mkv'
    ff('-f', 'lavfi', '-i', f'color=c=0x404040:s=108x192:r={FPS}:d=1', '-f', 'lavfi',
       '-i', f'color=c=0x585858:s=108x192:r={FPS}:d=1', '-filter_complex',
       '[0][1]concat=n=2,trim=end_frame=40,'
       "geq=lum='if(eq(N,19),255,lum(X,Y))':cb=128:cr=128", '-c:v', 'ffv1', v)
    plan = {'spine': [{'rec_in': 0}, {'rec_in': 20}], 'punches': [{'at': 30, 'len': 5}]}
    assert reel.cut_flashes(v, plan) == [19]
    clean = tmp_path / 'clean.mkv'
    ff('-i', v, '-vf', "geq=lum='if(eq(N,19),lum(X,Y)*0+64,lum(X,Y))':cb=128:cr=128", '-c:v', 'ffv1', clean)
    assert reel.cut_flashes(clean, plan) == []
