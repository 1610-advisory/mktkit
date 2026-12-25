"""Cut the sound, not the word times. Short synthetic WAVs only."""
import importlib.util
import json
import os
import shutil
import types
import wave
from pathlib import Path

import numpy as np
import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('reel', SCRIPTS / 'reel.py')
reel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reel)
needs_ffmpeg = pytest.mark.skipif(shutil.which('ffmpeg') is None, reason='needs ffmpeg')


def test_edge_before_a_short_word_is_settled_on_the_first_build():
    cc = reel.cut_check()
    db = np.zeros(310)
    db[:200] = db[210:220] = 40
    uneven = db.copy()
    uneven[200:205] = 10                 # room tone that changes, but silent by both bands
    rising = db.copy()
    rising[207:210] = 10
    for raw in (db, uneven, rising):
        # What a real file gives: smoothed power, so the 100 ms pause looks 80 ms long.
        smooth = 10 * np.log10(np.convolve(np.pad(10 ** (raw / 10), 1, mode='edge'), np.ones(3) / 3, 'valid'))
        for level in (raw, smooth):
            for t in (1.8, 2.0):
                edges = cc.segment_edges(raw < 12, level, 1, t, ['out'], 0.40, 30)
                assert edges['out'] == ('silence', 2.0)


def test_puff_can_be_identified_past_the_limit_but_the_cut_cannot_go_there():
    cc = reel.cut_check()
    level = np.zeros(310)
    level[:200], level[205:213] = 40, 23
    # The first walk reaches the end of the puff, not the 60 ms after it.
    for t in (1.75, 1.9):
        edges = cc.segment_edges(level < 10, level, 1, t, ['out'], 0.40, 24)
        assert edges['out'] == ('silence', 2.13)
    edges = cc.segment_edges(level < 10, level, 1, 1.7, ['out'], 0.40, 30)
    assert edges['out'][1] <= 2.1


def test_frame_round_trip_stays_put_and_never_crosses_a_word():
    cc = reel.cut_check()
    rng, again = np.random.default_rng(453), 0
    for trial in range(200):
        # Alternate words and gaps, including short puffs and noisy dips.
        lengths = rng.integers(2, 36, 18)
        loud = np.arange(len(lengths)) % 2 == 0
        db = np.where(loud, 40, rng.choice([2, 15, 23], len(lengths)))
        spread = 1 if trial < 100 else 3
        level = np.repeat(db, lengths) + rng.uniform(-spread, spread, lengths.sum())
        quiet = level < 10
        ends = np.cumsum(lengths)
        words = [(lo, hi) for lo, hi, sound in zip(ends - lengths, ends, loud) if sound and hi - lo > cc.BURST]
        fps = (24, 30, 30000 / 1001)[trial % 3]
        for key, sign, snap in [('in', -1, reel.fl), ('out', 1, reel.ce)]:
            def place(frame):
                t = frame / fps
                a, b = (t, len(level) * cc.WIN) if sign < 0 else (0, t)
                _, target = cc.segment_edges(quiet, level, a, b, [key], 0.4, fps)[key]
                assert 0 <= (target - t) * sign <= 0.400001
                for lo, hi in words:
                    if sign > 0 and t < lo * cc.WIN:
                        assert target < hi * cc.WIN
                    if sign < 0 and t > hi * cc.WIN:
                        assert target > lo * cc.WIN
                return snap(target * fps)

            for frame in rng.integers(2, int(len(level) * cc.WIN * fps) - 2, 5):
                first = place(int(frame))
                again += place(first) != first
    # Random noise can sit exactly on a threshold. Real plans moved 1 edge of 5,334, by one frame,
    # and a change round does not search an edge the owner has seen.
    assert again <= 4


def speech(path, words, noise=0.006):
    """Room tone rises well above the whole-file floor during the take."""
    sr = 48000
    t = np.arange(4 * sr) / sr
    a = np.random.default_rng(71).normal(size=len(t)) * np.where((t > 0.6) & (t < 3.6), noise, 0.0004)
    for start, end, amp, hz in words:
        section = slice(round(start * sr), round(end * sr))
        a[section] += amp * np.sin(2 * np.pi * hz * t[section])
    with wave.open(str(path), 'wb') as f:
        f.setparams((1, 2, sr, len(a), 'NONE', ''))
        f.writeframes((a * 32767).astype('<i2').tobytes())
    return path


def edit(path, start=1.22, end=2.04):
    return {'clips': {'A': str(path)}, 'min_aroll_s': 0,
            'spine': [{'k': 'K', 'clip': 'A', 'in_s': start, 'out_s': end}]}


def gate(doc, tmp_path):
    plan = reel.normalize(doc, tmp_path / 'edit.json', probes={'A': {}})
    record = reel.run_gates(plan, tmp_path / '.reel-cache')
    return plan, record


@needs_ffmpeg
def test_room_noise_and_a_soft_final_s_survive_write_back(tmp_path):
    # The 50 ms gap at the start is narrower than the silence gate. The soft high
    # burst after a closure belongs to the word, but not the loud word beyond it.
    src = speech(tmp_path / 'voice.wav', [(0.65, 1.05, 0.3, 300), (1.1, 2.1, 0.3, 300),
                                         (2.15, 2.25, 0.035, 5000), (2.36, 3.2, 0.3, 300)])
    doc = edit(src, end=2.12)           # already in the closure, not at the end of the word
    ep = tmp_path / 'edit.json'
    for i in range(3):
        plan, g = gate(doc, tmp_path)
        s = plan['spine'][0]
        frames = s['src_in'], s['src_out']
        assert 1.05 < frames[0] / plan['fps'] <= 1.1
        assert 2.25 <= frames[1] / plan['fps'] < 2.36
        assert s['fades'] == [1, 1]
        assert g['edge_counts'] == {'silence': 0, 'dip': 2, 'waived': 0}
        if i == 0:
            first = frames
        else:
            assert frames == first and not g['moved']
        reel.write_back(doc, ep, plan)
        doc = json.loads(ep.read_text())
    doc['spine'][0]['fades'] = [0, 3]
    doc['edge_exceptions'] = {'K out': 'old room noise waiver'}
    plan, g = gate(doc, tmp_path)
    assert plan['spine'][0]['fades'] == [0, 3]
    assert g['unused_exceptions'] == ['K out'] and 'K out' in g['edges']


@needs_ffmpeg
def test_rebuild_does_not_chase_quieter_wind_or_cross_a_short_word(tmp_path):
    # A fresh search from the dip could see silence past the original 400 ms or
    # mistake a short word (now with silence visible after it) for a released t.
    for name, tail in [('wind', []), ('word', [(2.20, 2.30, 0.3, 300)])]:
        src = speech(tmp_path / f'{name}.wav', [(1, 2, 0.3, 300), (2, 2.36, 0.012, 700), *tail], noise=0.0004)
        doc = edit(src, start=0.4, end=1.83)
        for i in range(3):
            plan, g = gate(doc, tmp_path)
            assert 2 <= plan['spine'][0]['src_out'] / plan['fps'] < 2.2
            assert g['edge_counts']['dip'] == 1
            if i:
                assert not g['moved']
            reel.write_back(doc, tmp_path / 'edit.json', plan)


@needs_ffmpeg
def test_only_the_run_together_edge_needs_a_waiver(tmp_path):
    # A 6 dB drop is not a clean break. On a waiver, still finish the first word.
    src = speech(tmp_path / 'joined.wav', [(1, 2.16, 0.3, 300), (2.16, 2.25, 0.15, 300),
                                          (2.25, 3.4, 0.3, 300)])
    doc = edit(src, start=0.4)
    doc['edge_exceptions'] = {'K in': 'wrong edge'}
    with pytest.raises(reel.GateError, match='K out: .*edge_exceptions'):
        gate(doc, tmp_path)
    doc['edge_exceptions']['K out'] = 'words run together'
    for i in range(3):
        plan, g = gate(doc, tmp_path)
        s = plan['spine'][0]
        assert s['fades'] == [0, 1]
        assert 2.16 <= s['src_out'] / plan['fps'] < 2.25
        assert g['edge_counts'] == {'silence': 1, 'dip': 0, 'waived': 1}
        assert g['unused_exceptions'] == ['K in']
        if i:
            assert not g['moved']
        reel.write_back(doc, tmp_path / 'edit.json', plan)


@needs_ffmpeg
def test_widening_both_edges_cannot_replay_audio(tmp_path):
    src = speech(tmp_path / 'join.wav', [(1, 2, 0.3, 300), (2.05, 3, 0.3, 300)])
    doc = edit(src, start=0.4, end=1.9)
    doc['fps'] = 24                      # outward rounding puts both cuts on the same frame
    doc['spine'].append({'k': 'J', 'clip': 'A', 'in_s': 2.15, 'out_s': 3.7, 'framing': 'tight'})
    for i in range(2):                   # one breath between them: the take runs on, and stays so
        plan, g = gate(doc, tmp_path)
        k, j = plan['spine']
        assert k['src_out'] == j['src_in'] and k['fades'][1] == j['fades'][0] == 0
        assert {'K out', 'J in'} <= plan['continuous'] and sum(g['edge_counts'].values()) == 2
        assert any('meet' in m for m in g['moved']) == (i == 0)
        reel.write_back(doc, tmp_path / 'edit.json', plan)
    # A longer gap can hold a word that was cut on purpose.
    doc['spine'][0]['out_s'], doc['spine'][1]['in_s'] = 1.75, 2.15
    with pytest.raises(reel.GateError, match='K/J overlap'):
        gate(doc, tmp_path)


@needs_ffmpeg
def test_prep_build_and_qa_share_maps_and_disk_cache_recovers(tmp_path, monkeypatch):
    src = speech(tmp_path / 'take.wav', [(1, 2.2, 0.3, 300)])
    cache = tmp_path / '.reel-cache'
    cc = reel.cut_check()
    decode = cc.decode
    calls = []

    def counted(path):
        calls.append(path)
        return decode(path)

    monkeypatch.setattr(cc, 'decode', counted)
    valleys = reel.valleys(src, cache=cache)
    plan, _ = gate(edit(src), tmp_path)
    assert not reel.cuts_sound(plan, plan['spine'][0], 'last')
    assert len(calls) == 1
    # A cold process can reconstruct the same valley endpoints and dB from disk.
    cc._MAPS.clear()
    assert reel.valleys(src, cache=cache) == valleys and len(calls) == 1
    cc._MAPS.clear()
    next(cache.glob('edges-*.npz')).write_bytes(b'interrupted')
    assert reel.valleys(src, cache=cache) == valleys and len(calls) == 2
    old = src.stat()
    speech(src, [(1, 2.2, 0.3, 300)], noise=0.0004)
    os.utime(src, ns=(old.st_atime_ns, old.st_mtime_ns + 1_000_000_000))
    assert reel.valleys(src, cache=cache) != valleys and len(calls) == 3


@needs_ffmpeg
def test_a_clean_edge_is_not_a_cut_word_when_the_transcript_is_early(tmp_path):
    # Room tone rises after the pause, so the quietest point is further out, but the edge is in silence.
    src = speech(tmp_path / 'take.wav', [(1, 2, 0.3, 300), (2.12, 2.3, 0.0015, 700), (2.5, 3.4, 0.3, 300)], noise=0.0004)
    plan, g = gate(edit(src, start=0.4, end=2.05), tmp_path)
    assert g['edge_counts']['silence'] == 2
    assert not reel.cuts_sound(plan, plan['spine'][0], 'first and last')


@needs_ffmpeg
def test_a_picture_that_fills_a_cut_still_fills_it_when_the_edges_move(tmp_path):
    src = speech(tmp_path / 'take.wav', [(1, 2, 0.3, 300), (2.5, 3.4, 0.3, 300)], noise=0.0004)
    doc = edit(src, start=1.05, end=1.9)
    doc['fps'] = 30
    doc['clips']['B'] = str(src)
    doc['spine'].append({'k': 'J', 'clip': 'A', 'in_s': 2.55, 'out_s': 3.35, 'framing': 'tight'})
    doc['punches'] = [{'k': 'P', 'clip': 'B', 'at': 0, 'len': 26, 'src_in': 40},     # all of K, a word of J
                      {'k': 'Q', 'clip': 'B', 'at': 26, 'len': 10, 'src_in': 70}]
    for _ in range(2):
        plan, _g = gate(doc, tmp_path)
        (k, j), (p, q) = plan['spine'], plan['punches']
        assert (p['at'], p['at'] + p['len']) == (0, k['rec_out']) and p['len_src'] == p['len']
        assert q['at'] == j['rec_in'] and j['src_in'] + q['at'] + q['len'] - j['rec_in'] == 86
        reel.write_back(doc, tmp_path / 'edit.json', plan)


def test_a_click_just_inside_the_cut_does_not_hide_the_silence_before_it():
    cc = reel.cut_check()
    level = np.zeros(400)
    level[215:] = 40
    level[200] = 18
    assert cc.segment_edges(level < 10, level, 2.0, 3.5, ['in'], 0.4, 30)['in'] == ('silence', 2.0)


@needs_ffmpeg
def test_pictures_that_meet_next_to_a_cut_do_not_overlap_when_it_moves(tmp_path):
    src = speech(tmp_path / 'take.wav', [(1, 2, 0.3, 300), (2.5, 3.4, 0.3, 300)], noise=0.0004)
    doc = edit(src, start=1.05, end=1.9)
    doc['fps'] = 30
    doc['clips']['B'] = str(src)
    doc['spine'].append({'k': 'J', 'clip': 'A', 'in_s': 2.55, 'out_s': 3.35, 'framing': 'tight'})
    doc['punches'] = [{'k': 'P', 'clip': 'B', 'at': 0, 'len': 24, 'src_in': 40},     # K ends at 26
                      {'k': 'Q', 'clip': 'B', 'at': 24, 'len': 12, 'src_in': 70}]
    plan, _g = gate(doc, tmp_path)
    p, q = plan['punches']
    assert p['at'] + p['len'] == q['at'] == plan['spine'][0]['rec_out'] - 2
    reel.write_back(doc, tmp_path / 'edit.json', plan)
    reel.normalize(doc, tmp_path / 'edit.json')                                      # refuses an overlap


def moved_picture(tmp_path, monkeypatch, punch, fps_b, moves, more=()):
    """One picture over K; the gate moves K's edges out by `moves` frames. The plan has to read back the same."""
    monkeypatch.setattr(reel, 'cut_check', lambda: types.SimpleNamespace(
        audio_maps=lambda *a: (None, None, None), check_aroll=lambda cp: 0,
        segment_edges=lambda q, l, a, b, sides, m, fps: {
            s: ('silence', a - moves[0] / fps if s == 'in' and a == 4 else b + moves[1] / fps if s == 'out' and b == 5
                else a if s == 'in' else b) for s in sides}))
    doc = {'cover_text': 'Title', 'clips': {'A': 'a.mp4', 'B': 'b.mp4'}, 'edge_exceptions': {},
           'spine': [{'k': 'K', 'clip': 'A', 'in_s': 4, 'out_s': 5}, {'k': 'J', 'clip': 'A', 'in_s': 8, 'out_s': 12}],
           'punches': [{'k': 'P', 'clip': 'B', 'at': 0, **punch}, *more]}
    probes = {'A': {'fps': 30, 'duration': 60}, 'B': {'fps': fps_b, 'duration': 60}}
    doc['fps'] = 30
    plan = reel.normalize(doc, tmp_path / 'edit.json', probes=probes)
    reel.run_gates(plan, tmp_path)
    p = dict(plan['punches'][0])
    reel.write_back(doc, tmp_path / 'edit.json', plan)
    back = reel.normalize(doc, tmp_path / 'edit.json', probes=probes)['punches'][0]
    assert all(back[k] == p[k] for k in ('at', 'len', 'src_in', 'len_src'))
    return plan, p


@pytest.mark.parametrize('grow', range(1, 10))
@pytest.mark.parametrize('fps_b', [23.976, 24, 25, 29.97, 59.94])
def test_a_stretched_picture_reads_back_the_same(tmp_path, monkeypatch, grow, fps_b):
    n = round(fps_b)
    plan, p = moved_picture(tmp_path, monkeypatch, {'len': n, 'src_in': 60}, fps_b, (0, grow),
                            [{'k': 'Q', 'clip': 'B', 'at': 30, 'len': n, 'src_in': 200}])
    assert p['len'] == 30 + grow == plan['punches'][1]['at']
    assert p['src_in'] == 60                                 # the start did not move: no earlier frames show


def test_a_picture_takes_earlier_frames_only_for_the_start_that_moved(tmp_path, monkeypatch):
    _plan, p = moved_picture(tmp_path, monkeypatch, {'len': 30, 'src_in': 60}, 30, (4, 7))
    assert (p['src_in'], p['len_src']) == (56, 41)
