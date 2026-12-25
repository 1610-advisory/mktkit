"""Small, real ffmpeg edits. No Resolve, camera files or speech model."""
import json
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ffmpeg_backend as fb
import reel

pytestmark = pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='needs ffmpeg')
RATE = Fraction(30000, 1001)


def ff(*args):
    return subprocess.run(['ffmpeg', '-y', '-v', 'error', *map(str, args)], capture_output=True, check=True).stdout


def inspect(path):
    data = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-of', 'json', '-show_streams',
                                               '-show_packets', '-show_data_hash', 'sha256', str(path)]))
    return data['streams'], [p for p in data['packets'] if p['codec_type'] == 'video']


def delivery(path, lengths, codec='h264'):
    (v, a), packets = inspect(path)
    assert v['codec_name'] == codec and v['has_b_frames'] == 0
    assert v['pix_fmt'] == ('yuv420p10le' if codec == 'hevc' else 'yuv420p')
    assert v['color_space'] == v['color_transfer'] == v['color_primaries'] == 'bt709'
    assert v['color_range'] == 'tv' and Fraction(v['avg_frame_rate']) == RATE
    assert len(packets) == int(v['nb_frames']) == sum(lengths)
    assert abs(float(v['duration']) - float(a['duration'])) < 1 / RATE
    assert a['sample_rate'] == '48000'
    tick = 1 / RATE / Fraction(v['time_base'])
    with path.open('rb') as file:
        for i, p in enumerate(packets):
            assert p['pts'] == p['dts'] == i * tick and p['duration'] == tick
            if i not in {sum(lengths[:j]) for j in range(len(lengths))}:
                continue
            assert 'K' in p['flags']
            # A keyframe flag alone does not guarantee an independently decodable IDR.
            file.seek(int(p['pos']))
            data = file.read(int(p['size']))
            units, pos = [], 0
            while pos < len(data):
                units.append(data[pos + 4] & 31 if codec == 'h264' else data[pos + 4] >> 1 & 63)
                pos += int.from_bytes(data[pos:pos + 4], 'big') + 4
            assert 5 in units if codec == 'h264' else bool({19, 20}.intersection(units))
    return [p['data_hash'] for p in packets]


@pytest.fixture
def source(tmp_path):
    path = tmp_path / 'test.mp4'
    ff('-f', 'lavfi', '-i', f'testsrc2=s=144x256:r={RATE}:d=1.4', '-f', 'lavfi', '-i',
       'sine=f=400:sample_rate=48000:duration=1.4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', path)
    return str(path)


@pytest.fixture
def caption_font():
    if not shutil.which('fc-match'):
        pytest.skip('needs a caption font')
    font = subprocess.check_output(['fc-match', '-f', '%{file}', 'sans-serif'], text=True)
    if not font:
        pytest.skip('needs a caption font')
    return font


def test_move_change_drop_and_undo(tmp_path, source, caption_font):
    (tmp_path / 'fonts').mkdir()
    font = shutil.copy(caption_font, tmp_path / 'fonts')
    style = {'captions': {'font': font, 'min_cue_s': 0}, 'cover': {'font': font, 'seconds': 0.1},
             'resolve': {'cover_scrim': {'alpha': 0.45}}}
    style_path, words = tmp_path / 'style.json', tmp_path / 'words.json'
    reel.write_json(style_path, style)
    cache = reel.make_cache(tmp_path)
    starts, lengths = [0, 11, 25], [9, 11, 10]

    def draw(version, order, middle='second', title='Cover'):
        tokens = [{'word': text, 'start': s / float(RATE) + 0.035, 'end': (s + n - 1) / float(RATE)}
                  for s, n, text in zip(starts, lengths, ('first', middle, 'third'))]
        reel.write_json(words, {'segments': [{'words': tokens}]})
        cuts = [{'clip': 'A', 'src_in': starts[i], 'src_out': starts[i] + lengths[i]} for i in order]
        plan = {'clips': {'A': {'path': source, 'words': str(words)}}, 'fps': float(RATE), 'spine': cuts,
                'cover_text': title, 'platforms': ['instagram_reels'], 'lead_frames': 0, 'tail_frames': 0,
                'total': sum(lengths[i] for i in order)}
        gfx = reel.graphics(plan, style, style_path, tmp_path, cache, stills_only=True)
        backend = fb.FfmpegBackend(cache, style, style_path, reel.probe)
        backend.import_media([source])
        backend.build_timeline(version, [(source, c['src_in'], c['src_out']) for c in cuts], [], 1, 0)
        backend.add_graphics(gfx['ass'], gfx['cover_png'], plan['total'], gfx['cover_frames'])
        path, status = backend.render(tmp_path, version, 30)
        return Path(path), (status['pieces_drawn'], status['pieces_reused'])

    original, counts = draw('first', [0, 1, 2])
    assert counts == (3, 0)
    hashes = delivery(original, lengths)
    pieces = set((cache / 'segments').glob('*.mp4'))
    assert len({inspect(p)[0][0]['extradata_hash'] for p in pieces}) == 1
    master = tmp_path / 'master.mp4'
    result = reel.finish(original, master, style)
    assert result['delivery_video'] == 'stream copy' and abs(result['lufs'] + 16) < 1
    assert delivery(master, lengths) == hashes
    moved, counts = draw('move', [0, 2, 1])
    assert counts == (0, 3)
    assert delivery(moved, [9, 10, 11]) == hashes[:9] + hashes[20:] + hashes[9:20]
    edited, counts = draw('change', [0, 1, 2], 'new word')
    assert counts == (1, 2)
    changed = delivery(edited, lengths)
    assert changed[:9] == hashes[:9] and changed[20:] == hashes[20:] and changed[9:20] != hashes[9:20]
    dropped, counts = draw('drop', [0, 2], 'new word')
    assert counts == (0, 2) and delivery(dropped, [9, 10]) == hashes[:9] + hashes[20:]
    assert len(pieces - set((cache / 'segments').glob('*.mp4'))) == 1  # old caption aged out, not the dropped cut
    restored, counts = draw('undo', [0, 1, 2], 'new word')
    assert counts == (0, 3) and delivery(restored, lengths) == changed
    _, counts = draw('cover', [0, 1, 2], 'new word', 'New title')
    assert counts == (1, 2)


def test_hevc_joins_and_finish(tmp_path, source, monkeypatch):
    if b'libx265' not in ff('-encoders'):
        pytest.skip('needs libx265')
    # Exercise the 2x encoder and mux on a small canvas.
    monkeypatch.setattr(fb, 'W', 144)
    monkeypatch.setattr(fb, 'H', 256)
    monkeypatch.setattr(reel, 'TL_W', 144)
    size = (288, 512)
    backend = fb.FfmpegBackend(tmp_path, {}, None, reel.probe)
    backend.import_media([source])
    backend.build_timeline('two', [(source, 0, 7), (source, 18, 29)], [], 1, 0)
    path, _ = backend.render(tmp_path, 'render', 30, size=size)
    packets = delivery(Path(path), [7, 11], 'hevc')
    master = tmp_path / 'master.mp4'
    reel.finish(path, master, {}, size=size)
    assert delivery(master, [7, 11], 'hevc') == packets
    assert inspect(master)[0][0]['codec_tag_string'] == 'hvc1'


def test_untagged_render_and_shared_qa_decode(tmp_path, source):
    master = tmp_path / 'master.mp4'
    hashes = [p['data_hash'] for p in inspect(source)[1]]
    reel.finish(source, master, {}, size=(144, 256))
    (v, _), packets = inspect(master)
    assert v['color_space'] == v['color_transfer'] == v['color_primaries'] == 'bt709'
    assert [p['data_hash'] for p in packets] == hashes
    want = [n for n in range(41) if n % 5]
    frames, gray = reel.grab_frames(master, want, tmp_path)
    assert gray == ff('-i', master, '-vf', 'scale=36:64,format=gray', '-f', 'rawvideo', '-')
    assert sorted(frames) == want
    for start in range(0, len(want), 25):
        chunk = want[start:start + 25]
        expr = '+'.join(f'eq(n\\,{n})' for n in chunk)
        ff('-i', master, '-vf', f'select={expr}', '-fps_mode', 'passthrough', '-q:v', 3, tmp_path / 'old%04d.jpg')
        for i, frame in enumerate(chunk, 1):
            assert Path(frames[frame]).read_bytes() == (tmp_path / f'old{i:04d}.jpg').read_bytes()


@pytest.mark.parametrize('seconds', [6.4, 8.71])
def test_loud_peak_over_a_quiet_voice_keeps_the_length(tmp_path, seconds):
    # One loud transient makes loudnorm dynamic; that mode rounds its last timestamps up to 0.1 s.
    src, master = tmp_path / 'quiet.mp4', tmp_path / 'master.mp4'
    ff('-f', 'lavfi', '-i', f'color=s=144x256:r={RATE}:d={seconds}', '-f', 'lavfi', '-i',
       f"aevalsrc='0.03*sin(1500*t)*(1+sin(9*t))+0.9*between(t,2,2.02)*sin(3000*t)':s=48000:d={seconds}",
       '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', src)
    out = reel.finish(str(src), master, {}, size=(144, 256))
    assert out['normalization'] == 'loudnorm Dynamic' and out['delivery_video'] == 'stream copy'
    (v, a), _ = inspect(master)
    assert abs(float(v['duration']) - float(a['duration'])) < 1 / RATE


@pytest.mark.parametrize('rate', [24, 60])
def test_split_keeps_punch_frame_numbers(tmp_path, rate):
    # Each frame has its source index in every luma sample. Keep the rate converter's original phase.
    clip = tmp_path / 'numbers.nut'
    ff('-f', 'lavfi', '-i', f'nullsrc=s=32x32:r={rate}:d=0.6,geq=lum=N+16:cb=128:cr=128',
       '-c:v', 'ffv1', clip)
    backend = fb.FfmpegBackend(tmp_path, {}, None, reel.probe)
    backend.open_project('split', '30')
    backend.import_media([clip])

    def numbers(start, end):
        seek, vf = backend._source({'path': clip, 'src_in': 0}, start)
        data = ff(*seek, '-vf', vf, '-frames:v', end - start, '-pix_fmt', 'yuv420p', '-f', 'rawvideo', '-')
        return [n - 16 for n in data[::32 * 32 * 3 // 2]]

    whole = numbers(0, 14)
    assert len(whole) == 14 and whole[2] == (1 if rate == 24 else 4)
    assert numbers(0, 2) + numbers(2, 5) + numbers(5, 9) + numbers(9, 14) == whole


def test_finish_refuses_to_relabel_hdr(tmp_path):
    hdr, master = tmp_path / 'hdr.mp4', tmp_path / 'master.mp4'
    ff('-f', 'lavfi', '-i', 'testsrc2=s=144x256:r=30:d=0.5', '-f', 'lavfi', '-i', 'sine=d=0.5',
       '-vf', 'setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc',
       '-c:v', 'libx264', '-color_primaries', 'bt2020', '-color_trc', 'smpte2084', '-colorspace', 'bt2020nc', hdr)
    with pytest.raises(reel.BackendError, match=r'Rec\.709.*smpte2084'):
        reel.finish(hdr, master, {}, size=(144, 256))
    assert not master.exists()


def test_dropping_longer_photo_does_not_speed_up_short_push(tmp_path, source):
    from PIL import Image, ImageDraw
    photo = tmp_path / 'still.png'
    im = Image.new('RGB', (144, 256))
    ImageDraw.Draw(im).rectangle((8, 8, 136, 248), outline='white', width=3)
    im.save(photo)
    edit = {'clips': {'a': source, 'b': str(photo)}, 'spine': [{'clip': 'a', 'in': 0, 'out': 30}],
            'punches': [{'clip': 'b', 'at': 0, 'src_in': 0, 'len': 2},
                        {'clip': 'b', 'at': 10, 'src_in': 0, 'len': 4}]}

    def kept():
        plan = reel.normalize(edit, tmp_path / 'edit.json')
        path = reel.picture_path(plan, plan['punches'][0])
        return ff('-i', path, '-frames:v', 2, '-f', 'framemd5', '-')

    before = kept()
    edit['punches'].pop()
    assert kept() == before


def test_a_photo_over_a_cut_that_grows_has_enough_frames(tmp_path, source, monkeypatch):
    from types import SimpleNamespace
    from PIL import Image
    Image.new('RGB', (144, 256)).save(tmp_path / 'still.png')
    edit = {'cover_text': 'T', 'clips': {'a': source, 'b': str(tmp_path / 'still.png')},
            'spine': [{'k': 'K', 'clip': 'a', 'in': 11, 'out': 21}],
            'punches': [{'k': 'P', 'clip': 'b', 'at': 0, 'src_in': 0, 'len': 10}]}
    monkeypatch.setattr(reel, 'cut_check', lambda: SimpleNamespace(
        audio_maps=lambda *a: (None, None, None), check_aroll=lambda cp: 0,
        segment_edges=lambda q, l, a, b, sides, m, fps: {'in': ('silence', 1 / fps), 'out': ('silence', 32 / fps)}))
    ep = tmp_path / 'edit.json'
    plan, gates = reel.settle(reel.normalize(edit, ep), edit, ep, None, reel.make_cache(tmp_path), None)
    p, = plan['punches']
    assert p['len'] == 31 and len(gates['moved']) == 2
    assert fb.count_frames(reel.picture_path(plan, p)) >= p['src_in'] + p['len_src']
    assert reel.load_json(ep)['punches'][0]['at'] == 0


def test_graphics_and_lut_under_punctuated_paths(tmp_path, caption_font, monkeypatch):
    work = tmp_path / "Owner's kitchen, a:b"
    fonts = work / r'fonts\display'
    fonts.mkdir(parents=True)
    font = shutil.copy(caption_font, fonts)
    style = {'captions': {'font': font, 'size': 110}, 'cover': {'font': font, 'seconds': 0.04}}
    reel.write_json(work / 'style.json', style)
    words = work / 'words.json'
    reel.write_json(words, {'segments': [{'words': [{'word': 'Visible', 'start': 0, 'end': 0.06}]}]})
    plan = {'clips': {'a': {'words': str(words)}}, 'spine': [{'clip': 'a', 'src_in': 0, 'src_out': 2}],
            'total': 2, 'fps': float(RATE), 'lead_frames': 0, 'tail_frames': 0,
            'cover_text': 'Title', 'platforms': ['instagram_reels']}
    cache = reel.make_cache(work)
    gfx = reel.graphics(plan, style, work / 'style.json', work, cache)
    monkeypatch.setattr(fb, 'W', 144)
    monkeypatch.setattr(fb, 'H', 256)
    monkeypatch.setattr(fb, 'GRID', 2)
    clip = work / 'black.mp4'
    ff('-f', 'lavfi', '-i', f'color=black:s=144x256:r={RATE}:d=0.1', '-f', 'lavfi', '-i', 'sine=d=0.1', clip)
    backend = fb.FfmpegBackend(cache, style, work / 'style.json', reel.probe)
    backend.import_media([clip])
    backend.set_clip_input(clip, 'sRGB')   # forces a lut3d filter
    backend.build_timeline('text', [(clip, 0, 2)], [], 1, 0)
    backend.add_graphics(gfx['ass'], gfx['cover_png'], 2, 0)
    out, _ = backend.render(work, 'caption', 30, size=(144, 256))
    pixels = ff('-i', out, '-frames:v', 1, '-pix_fmt', 'gray', '-f', 'rawvideo', '-')
    assert pixels[0] < 10 and max(pixels) > 180


def test_long_cover_text_wraps_inside_the_frame(tmp_path, caption_font):
    import numpy as np
    from PIL import Image
    style = {'captions': {'font': caption_font}, 'cover': {'font': caption_font, 'size': 80}, 'resolve': {'cover_shadow': False}}
    reel.write_json(tmp_path / 'style.json', style)
    reel.write_json(tmp_path / 'words.json', {'segments': [{'words': [{'word': 'Hi', 'start': 0, 'end': 0.06}]}]})
    plan = {'clips': {'a': {'words': str(tmp_path / 'words.json')}}, 'spine': [{'clip': 'a', 'src_in': 0, 'src_out': 2}],
            'total': 2, 'fps': float(RATE), 'lead_frames': 0, 'tail_frames': 0, 'platforms': ['instagram_reels']}

    def ink(text):
        gfx = reel.graphics({**plan, 'cover_text': text}, style, tmp_path / 'style.json', tmp_path,
                            reel.make_cache(tmp_path), stills_only=True)
        rows, cols = np.nonzero(np.asarray(Image.open(gfx['cover_png']))[..., 3])
        return cols.min(), cols.max(), rows.max() - rows.min()

    one = ink('Short title')
    left, right, height = ink('Seven careful ways to plan one small kitchen')
    assert left > 60 and right < 1020 and height > 1.5 * one[2]
    with pytest.raises(reel.GateError, match='wider than the frame'):
        ink('Kitchen' * 8)
