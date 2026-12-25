"""The ffmpeg twin of reel.py's ResolveBackend: same edit.json, same calls, no Resolve.

reel.py makes every decision (gates, captions, grade solve, QA) and calls a backend to draw it.
This one draws with ffmpeg, so a piece can be built headless, in a batch, or while Resolve is busy.

Color is the same math Resolve runs, not a look-alike: clip input space -> DaVinci Wide Gamut /
Intermediate -> vignette (scene-linear gain) -> per-shot CDL -> the business's look LUT -> Rec.709
Gamma 2.4. Each step is baked into a 65-point LUT from dwg_look.py. Checked against Resolve 21.1 on
one Canon Log 3 piece: the input step matches a Resolve still to 0.0003 (mean) and the graded picture
matches the Resolve render to about 2 of 255.

Not drawn here (Resolve only): `post_drx` nodes (halation, grain), the Dialogue Leveler, a project
file. Input spaces that were never checked against Resolve are refused, not guessed.

Every timeline item is one cached file in <cache>/segments, so a rebuild after a dropped cut draws
only what changed.
"""
import contextlib
import fcntl
import hashlib
import json
import math
import os
import subprocess
import tempfile
import time
from fractions import Fraction
from pathlib import Path

import numpy as np

import dwg_look as dl

W, H = 1080, 1920
GRID = 65
SR = 48000
RESOLVE_LUTS = Path('/Library/Application Support/Blackmagic Design/DaVinci Resolve/LUT')
RENDER_LOCK = Path.home() / '.cache' / 'reel-factory' / 'render.lock'      # shared with cut-video
SOFT_SIGMA = 0.20            # Fusion SoftEdge 0.45 as a gaussian, in image widths (fitted on a render)
LUMA = np.array([0.2126, 0.7152, 0.0722])
DRAW_CODE = hashlib.sha256(Path(__file__).read_bytes() + Path(dl.__file__).read_bytes()).hexdigest()[:16]


class FfmpegError(RuntimeError):
    """A drawing problem: reel.py reports it and exits 3."""


# ---------------------------------------------------------------- color

def _clog3(y):
    return np.where(y < 0.097465473, -(10 ** ((0.12783901 - y) / 0.36726845) - 1) / 14.98325,
                    np.where(y <= 0.15277891, (y - 0.12512219) / 1.9754798,
                             (10 ** ((y - 0.12240537) / 0.36726845) - 1) / 14.98325))


def _srgb(y):
    return np.where(y <= 0.04045, y / 12.92, ((y + 0.055) / 1.055) ** 2.4)


_CANON_XYZ = dl.rgb_to_xyz_matrix([(0.7400, 0.2700), (0.1700, 1.1400), (0.0800, -0.1000)])
SPACES = {'Canon Cinema Gamut/Canon Log 3': (_clog3, _CANON_XYZ),
          'Rec.709 Gamma 2.4': (lambda y: y ** 2.4, dl.R709_XYZ),
          'sRGB': (_srgb, dl.R709_XYZ)}


def to_di(rgb, space):
    """Camera RGB (0-1, full range) -> DWG/DI, what Resolve's color management does on the way in."""
    decode, xyz = SPACES[space]
    return dl.di_encode(decode(np.asarray(rgb, float)) @ (dl.XYZ_DWG @ xyz).T)


def read_cube(path):
    n, rows = 0, []
    for line in Path(path).read_text().splitlines():
        t = line.split()
        if t and t[0] == 'LUT_3D_SIZE':
            n = int(t[1])
        elif len(t) == 3 and t[0][0] in '-.0123456789':
            rows.append([float(x) for x in t])
    if n < 2 or len(rows) != n ** 3:
        raise FfmpegError(f'not a 3D .cube: {path}')
    return np.array(rows).reshape(n, n, n, 3)                  # [b, g, r]


def apply_cube(cube, x):
    n = cube.shape[0]
    p = np.clip(x, 0, 1) * (n - 1)
    i = np.minimum(p.astype(int), n - 2)
    f, out = p - i, 0
    for dr in (0, 1):
        for dg in (0, 1):
            for db in (0, 1):
                w = np.ones(f.shape[:-1])
                for ch, d in ((0, dr), (1, dg), (2, db)):
                    w = w * (f[..., ch] if d else 1 - f[..., ch])
                out = out + cube[i[..., 2] + db, i[..., 1] + dg, i[..., 0] + dr] * w[..., None]
    return out


def grade(di, cdl, cube):
    """Node 1 (CDL, then the look LUT) and the output transform, as grade_solve.py models them."""
    x = np.clip(di * cdl['slope'] + np.array(cdl['offset'], float), 0, 1)
    luma = (x @ LUMA)[..., None]
    x = np.clip(luma + cdl['sat'] * (x - luma), 0, 1)
    return dl.to_display(apply_cube(cube, x))


def find_lut(name, style_path, style):
    """The .cube Resolve would load. Its own LUT folder first, else the copy in the business repo."""
    g = (style.get('resolve') or {}).get('grade') or {}
    cands = [RESOLVE_LUTS / name]
    if g.get('look_profile'):
        root = Path(style_path).resolve().parents[1]
        prof = root / g['look_profile']
        if prof.exists() and json.loads(prof.read_text()).get('lut'):
            cands.append(root / json.loads(prof.read_text())['lut'])
    hit = next((c for c in cands if c.is_file()), None)
    if hit is None:
        raise FfmpegError('look LUT not found: ' + ' or '.join(map(str, cands)))
    return hit


# ---------------------------------------------------------------- backend

def _sha(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def filter_path(path):
    """ffmpeg unescapes the graph first, then the individual option. No shell in between."""
    option = ''.join(('\\' if c in "\\':" else '') + c for c in str(path))
    return ''.join(('\\' if c in "\\'[],;" else '') + c for c in option)


def _ff(args, **kw):
    if 'input' not in kw:
        kw['stdin'] = subprocess.DEVNULL
    r = subprocess.run(['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error', *map(str, args)],
                       capture_output=True, **kw)
    if r.returncode:
        raise FfmpegError('ffmpeg: ' + r.stderr.decode(errors='replace').strip()[-600:])
    return r.stdout


@contextlib.contextmanager
def render_lock(path=RENDER_LOCK):
    """One encode at a time on this machine; cut-video's render-reel.py waits on the same file.
    Yields the seconds it waited."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        start = time.monotonic()
        fcntl.flock(fd, fcntl.LOCK_EX)
        waited = time.monotonic() - start
        os.ftruncate(fd, 0)
        os.pwrite(fd, f'{os.getpid()} reel.py\n'.encode(), 0)
        yield waited
    finally:
        os.close(fd)


class FfmpegBackend:
    route = 'ffmpeg'

    def __init__(self, cache, style, style_path, probe):
        self.cache, self.style, self.style_path, self.probe = Path(cache), style, style_path, probe
        self.fps = 30000 / 1001
        self.items, self.space, self.info = {1: [], 2: [], 3: []}, {}, {}
        self.frames, self.graphics = 0, None
        self.luts, self.cubes = {}, {}
        self.audio, self.voice_gain = {}, 0.0
        self.skipped = []
        self.drawn = self.reused = 0
        self.seconds = {}
        self.encoder = None

    # -- setup, in the order reel.py calls it
    def connect(self):
        self.encoder = subprocess.run(['ffmpeg', '-version'], capture_output=True, text=True).stdout
        return self.encoder.split('\n')[0][:40]

    def open_project(self, name, fps_str='29.97'):
        self.fps = 30000 / 1001 if fps_str == '29.97' else float(fps_str)
        return 'no project'

    def import_media(self, paths):
        for p in paths:
            self.info[p] = self.probe(p)
        return {p: p for p in paths}

    def set_clip_input(self, item, space):
        if space not in SPACES:
            raise FfmpegError(f'input space {space!r} is not checked on the ffmpeg route ({", ".join(SPACES)}): '
                              f'build {Path(item).name} with --route resolve')
        self.space[item] = space
        return space

    def build_timeline(self, name, spine, punches, zoom, rotation, pips=()):
        def item(path, src_in, at, n):
            return {'path': path, 'src_in': src_in, 'at': at, 'len': n, 'zoom': zoom, 'pan': 0.0, 'tilt': 0.0,
                    'rotation': rotation, 'cdl': None, 'lut': None, 'vig': None, 'box': None}
        rec = 0
        for path, a, b in spine:
            self.items[1].append(item(path, a, rec, b - a))
            rec += b - a
        self.items[2] = [item(p, a, at, n) for p, a, _n_src, at, n in punches]
        self.items[3] = [item(p, a, at, n) for p, a, _n_src, at, n in pips]
        self.frames = rec
        return rec

    def set_transform(self, track, idx, zoom, pan, tilt, rotation):
        self.items[track][idx].update(zoom=zoom, pan=pan, tilt=tilt, rotation=rotation)
        return True

    def set_pip(self, idx, zoom, pan, tilt, rotation, crop, box=None):
        self.set_transform(3, idx, zoom, pan, tilt, rotation)
        self.items[3][idx]['box'] = box
        return True

    def apply_grade(self, track, idx, cdl, lut, vignette, geom, drx=None):
        it = self.items[track][idx]
        if vignette and geom.get('mode', 'gain') != 'gain':
            raise FfmpegError(f"vignette_mode {geom['mode']!r} is not drawn on the ffmpeg route: use --route resolve")
        if drx and 'post_drx' not in self.skipped:
            self.skipped.append('post_drx')
        it.update(cdl={k: cdl[k] for k in ('slope', 'offset', 'sat')}, lut=lut)
        if vignette:
            iw = self._size(it)[0]
            it['vig'] = {'gain': 2 ** -((vignette / cdl['slope']) / dl.C), 'a': geom['w'] * iw / 2,
                         'b': geom['h'] * iw / 2, 'sigma': SOFT_SIGMA * iw * geom['w'] / 1.35}
        return True

    def add_graphics(self, captions, cover, frames, cover_frames, first_track=3):
        """House cues are static. Key the frames they paint, not their position in the full ASS."""
        def frame(t):
            h, m, sec = t.split(':')
            return math.ceil((int(h) * 3600 + int(m) * 60 + float(sec)) * self.fps - 1e-6)

        header, events = [], []
        for line in Path(captions).read_text().splitlines():
            if line.startswith('Dialogue:'):
                layer, start, end, text = line.split(',', 3)
                events.append((frame(start), frame(end), layer, text))
            else:
                header.append(line)
        font = Path(self.style['captions']['font'])
        style = _sha(header, self.style['captions'], hashlib.sha256(font.read_bytes()).hexdigest())
        art = hashlib.sha256(Path(cover).read_bytes()).hexdigest() if cover_frames else None
        self.graphics = (captions, font.parent, style, events, cover, cover_frames, art)

    def voice_chain(self, gain_db):
        self.voice_gain, self.audio = gain_db, {}

    def set_audio(self, idx, gain_db=None, fades=None):
        self.audio[idx] = (gain_db, fades or [0, 0])
        return True

    def export_drp(self, path):
        return None

    def close(self):
        pass

    # -- geometry: Resolve's "scale to fit", then zoom, pan and tilt in its units
    def _size(self, it):
        dw, dh = self.info[it['path']]['display']
        if abs(it['rotation']) % 180 == 90:                 # fitted as landscape, then turned
            fit = min(W / dw, H / dh)
            return dh * fit * it['zoom'], dw * fit * it['zoom']
        fit = min(W / dw, H / dh)
        return dw * fit * it['zoom'], dh * fit * it['zoom']

    def _picture(self, it, scale=1):
        """Filters from a decoded frame to the item's place in the frame, still in camera color (16-bit RGB)."""
        p = self.info[it['path']]
        if it['rotation'] % 90:
            raise FfmpegError(f"rotation {it['rotation']} needs --route resolve (only quarter turns here)")
        dw, dh = p['display']
        fit = min(W / dw, H / dh)
        iw, ih = self._size(it)
        cx, cy = W / 2 + it['pan'] * dw * fit / W, H / 2 - it['tilt'] * dh * fit / H
        x0, y0, x1, y1 = it['box'] or (0, 0, W, H)
        sw, sh = max(2, round(iw * scale)), max(2, round(ih * scale))
        left, top = round((x0 - cx + iw / 2) * scale), round((y0 - cy + ih / 2) * scale)
        fw, fh = round((x1 - x0) * scale), round((y1 - y0) * scale)
        cl, ct = max(0, left), max(0, top)
        cr, cb = min(sw, left + fw), min(sh, top + fh)
        if cr <= cl or cb <= ct:
            raise FfmpegError(f"{Path(it['path']).name}: pan, tilt or zoom moves the picture out of the frame")
        turn = {0: '', 90: 'transpose=2,', 180: 'hflip,vflip,', 270: 'transpose=1,'}[int(it['rotation']) % 360]
        rng = 'pc' if p.get('color_range') == 'pc' else 'tv'
        mtx = {'bt2020nc': 'bt2020', 'smpte170m': 'smpte170m', 'bt470bg': 'bt470bg'}.get(p.get('color_space'), 'bt709')
        f = (f'{turn}scale={sw}:{sh}:flags=bicubic+accurate_rnd+full_chroma_int:in_color_matrix={mtx}:in_range={rng}'
             f':out_range=pc,format=gbrp16le,crop={cr - cl}:{cb - ct}:{cl}:{ct}')
        if (cr - cl, cb - ct) != (fw, fh):
            f += f',pad={fw}:{fh}:{cl - left}:{ct - top}:black'
        return f

    def _source(self, it, skip=0):
        """Start the rate converter at the punch's in-point, not at each split inside it."""
        cfps = self.info[it['path']]['fps'] or self.fps
        first = it['src_in']
        retime = 'setpts=PTS-STARTPTS'
        if abs(cfps - self.fps) < 0.01:
            first += skip
        else:
            retime += f',fps={self._rate()}:start_time=0'
            if skip:
                retime += f',trim=start_frame={skip},setpts=PTS-STARTPTS'
        return ['-ss', f'{max(0.0, (first - 0.5) / cfps):.6f}', '-i', it['path']], retime

    def _rate(self):
        return '30000/1001' if abs(self.fps - 30000 / 1001) < 1e-3 else f'{self.fps:.5f}'

    # -- LUTs
    def _cube_file(self, key, fn):
        f = self.cache / 'luts' / f'{_sha(DRAW_CODE, key)}.cube'
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            g = np.linspace(0, 1, GRID)
            b, gg, r = np.meshgrid(g, g, g, indexing='ij')
            out = np.clip(fn(np.stack([r, gg, b], -1).reshape(-1, 3)), 0, 1)
            tmp = f.with_suffix('.tmp')
            with open(tmp, 'w') as fh:
                fh.write(f'LUT_3D_SIZE {GRID}\n')
                np.savetxt(fh, out, fmt='%.6f')
            tmp.replace(f)
        return f'lut3d=file={filter_path(f)}:interp=tetrahedral'

    def _lut(self, name):
        """A cache hit needs the LUT identity, not a parsed 3D grid."""
        if name not in self.luts:
            path = find_lut(name, self.style_path, self.style)
            self.luts[name] = (hashlib.sha256(path.read_bytes()).hexdigest()[:16], path)
        return self.luts[name]

    def _color(self, it):
        """(input -> DI, DI with the full vignette, DI -> graded Rec.709) filters; None where not needed."""
        sp = self.space.get(it['path'])
        if it['cdl'] is None:                               # no grade at all (screen recordings, photos)
            if sp == 'sRGB':
                return self._cube_file(_sha('srgb'), lambda x: _srgb(x) ** (1 / 2.4)), None, None
            if sp not in (None, 'Rec.709 Gamma 2.4'):
                raise FfmpegError(f"{Path(it['path']).name} is {sp} with look none: give it a grade, or use --route resolve")
            return None, None, None
        if sp is None:
            raise FfmpegError(f"{Path(it['path']).name} has no input color space (style resolve.grade.camera_input)")
        to = self._cube_file(_sha('in', sp), lambda x: to_di(x, sp))
        lut_id, path = self._lut(it['lut'])

        def apply(x):
            if lut_id not in self.cubes:
                self.cubes[lut_id] = read_cube(path)
            return grade(x, it['cdl'], self.cubes[lut_id])

        look = self._cube_file(_sha('look', it['cdl'], lut_id), apply)
        dark = None
        if it['vig']:
            g = it['vig']['gain']
            dark = self._cube_file(_sha('dark', g), lambda x: dl.di_encode(dl.di_decode(x) * g))
        return to, dark, look

    def _mask(self, vig, scale):
        """The vignette's soft ellipse as a 16-bit picture: 0 in the middle, full at the edge."""
        key = _sha(DRAW_CODE, {k: v for k, v in vig.items() if k != 'gain'}, scale)
        f = self.cache / 'luts' / f'mask-{key}.tif'
        if not f.exists():
            import cv2
            import tifffile
            f.parent.mkdir(parents=True, exist_ok=True)
            q = 4                                           # drawn at quarter size: it is a blur
            pad = int(3 * vig['sigma'] / q)
            y, x = np.mgrid[0:H // q + 2 * pad, 0:W // q + 2 * pad]
            inside = (((x - pad + .5) * q - W / 2) / vig['a']) ** 2 + (((y - pad + .5) * q - H / 2) / vig['b']) ** 2 <= 1
            m = 1 - cv2.GaussianBlur(inside.astype(np.float32), (0, 0), vig['sigma'] / q)[pad:-pad, pad:-pad]
            m = cv2.resize(m, (W * scale, H * scale), interpolation=cv2.INTER_CUBIC)
            m = (np.clip(m, 0, 1) * 65535).round().astype(np.uint16)
            tmp = f.with_name(f'{f.stem}.part.tif')
            tifffile.imwrite(str(tmp), np.repeat(m[..., None], 3, -1), photometric='rgb')
            tmp.replace(f)
        return f

    # -- stills for the grade solver
    def item_at(self, f):
        for track in (2, 1):
            for it in self.items[track]:
                if it['at'] <= f < it['at'] + it['len']:
                    return it
        raise FfmpegError(f'frame {f} is outside the timeline')

    def export_stills(self, frames, out_dir):
        import tifffile
        ok = {}
        for name, f in frames.items():
            it = self.item_at(f)
            sp = self.space.get(it['path'])
            if sp is None:
                raise FfmpegError(f"{Path(it['path']).name} has no input color space (style resolve.grade.camera_input)")
            seek, retime = self._source(it, f - it['at'])
            raw = _ff([*seek, '-frames:v', '1', '-vf', f'{retime},{self._picture(it)},format=rgb48le',
                       '-f', 'rawvideo', '-'])
            if len(raw) != W * H * 6:
                raise FfmpegError(f"no frame at {f} in {Path(it['path']).name}")
            rgb = np.frombuffer(raw, np.uint16).reshape(H, W, 3) / 65535
            di = np.clip(to_di(rgb, sp), 0, 1)
            di[rgb.max(-1) == 0] = 0                        # outside the picture stays 0, for the bars check
            tmp = Path(out_dir) / f'di_{name}.part.tif'
            tifffile.imwrite(str(tmp), (di * 65535).round().astype(np.uint16), photometric='rgb')
            tmp.replace(Path(out_dir) / f'di_{name}.tif')
            ok[name] = True
        return ok

    # -- drawing
    def _pieces(self):
        """The timeline as [start, end, item on top, corner box or None], split wherever any of them changes."""
        edges = {0, self.frames}
        for t in (1, 2, 3):
            for it in self.items[t]:
                edges |= {it['at'], it['at'] + it['len']}
        edges = sorted(e for e in edges if 0 <= e <= self.frames)
        for a, b in zip(edges, edges[1:]):
            box = next((it for it in self.items[3] if it['at'] <= a < it['at'] + it['len']), None)
            yield a, b, self.item_at(a), box

    def _encode(self, scale):
        """Identical closed-GOP streams; decoding and presentation order are the same."""
        if scale == 1:
            codec = ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '15', '-maxrate', '25M',
                     '-bufsize', '30M', '-pix_fmt', 'yuv420p', '-x264-params', 'open-gop=0']
        else:
            mb = float((self.style.get('output') or {}).get('video_bitrate_mbps', 65))
            codec = ['-c:v', 'libx265', '-preset', 'veryfast', '-b:v', f'{mb:g}M', '-maxrate', f'{int(mb * 1.3)}M',
                     '-bufsize', f'{int(mb * 2)}M', '-pix_fmt', 'yuv420p10le', '-tag:v', 'hvc1',
                     '-x265-params', 'open-gop=0:log-level=error']
        return [*codec, '-bf', 0, '-g', 60, '-chroma_sample_location', 'left', '-map_metadata', '-1',
                '-color_range', 'tv', '-colorspace', 'bt709', '-color_trc', 'bt709',
                '-color_primaries', 'bt709', '-video_track_timescale', self.clock, '-movie_timescale', self.clock]

    def _draw(self, a, b, top, box, scale):
        """Only cache delivery packets. Regrading a changed caption costs one piece, not a second cache."""
        def look(it):
            if it is None:
                return None
            st, p = os.stat(it['path']), self.info[it['path']]
            return [it['path'], st.st_size, st.st_mtime_ns, p.get('fps'), p.get('color_range'), p.get('color_space'),
                    p.get('display'), it['src_in'], a - it['at'], it['zoom'], it['pan'], it['tilt'], it['rotation'],
                    it['box'], it['cdl'], it['vig'], self.space.get(it['path']),
                    self._lut(it['lut'])[0] if it['cdl'] is not None else None]
        cues, hold = [], 0
        if self.graphics:
            ass, fonts, style, events, cover, end, art = self.graphics
            cues = [(max(0, s - a), min(b, e) - a, layer, text)
                    for s, e, layer, text in events if s < b and e > a]
            hold = max(0, min(b, end) - a)
        key = _sha(self.draw_key, look(top), look(box), b - a, (style, cues) if cues else None,
                   (art, hold) if hold else None)
        out = self.cache / 'segments' / f'{key}.mp4'
        if out.exists():
            self.reused += 1
            return out
        inputs, graph = [], []

        def layer(it, tag):
            n = sum(1 for x in inputs if x == '-i')
            seek, retime = self._source(it, a - it['at'])
            inputs.extend(seek)
            to, dark, look_lut = self._color(it)
            base = f'[{n}:v:0]{retime},{self._picture(it, scale)}'
            if to is None:
                graph.append(f'{base}[{tag}]')
            elif look_lut is None:
                graph.append(f'{base},{to}[{tag}]')
            elif dark is None:
                graph.append(f'{base},{to},{look_lut}[{tag}]')
            else:
                inputs.extend(['-loop', '1', '-framerate', self._rate(), '-i', self._mask(it['vig'], scale)])
                graph.append(f'{base},{to},split[{tag}a][{tag}b];[{tag}b]{dark}[{tag}d];'
                             f'[{n + 1}:v]format=gbrp16le,setpts=PTS-STARTPTS[{tag}m];'
                             f'[{tag}a][{tag}d][{tag}m]maskedmerge,{look_lut}[{tag}]')
        layer(top, 't')
        last = 't'
        if box is not None:
            layer(box, 'p')
            x, y = box['box'][0] * scale, box['box'][1] * scale
            graph.append(f'[t][p]overlay={x}:{y}:format=gbrp:eof_action=repeat[o]')
            last = 'o'
        # Pad before compositing: even a held last frame must follow the caption clock.
        base = f'[{last}]tpad=stop_mode=clone:stop=3,setsar=1,settb=1/({self._rate()}),setpts=N'
        if cues:
            # Paint against the global clock, then return to the piece's zero-based timestamps.
            base += f'+{a},format=gbrp,subtitles={filter_path(ass)}:fontsdir={filter_path(fonts)},setpts=N'
        if hold:
            i = inputs.count('-i')
            inputs.extend(['-i', cover])
            base += f"[base];[base][{i}:v]overlay=format=gbrp:enable='lt(n,{hold})'"
        fmt = 'yuv420p' if scale == 1 else 'yuv420p10le'
        graph.append(base + ',scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,'
                     f'format={fmt},setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv[v]')
        tmp = out.with_suffix('.part.mp4')
        try:
            # One piece per turn, so a small change does not wait for all of another reel.
            with render_lock() as waited:
                self.waited += waited
                _ff([*inputs, '-filter_complex', ';'.join(graph), '-map', '[v]', '-frames:v', b - a, '-r', self._rate(),
                     *self._encode(scale), '-an', tmp])
            time.sleep(0.1)                                 # let a waiting reel take the lock
            got = count_frames(tmp)
            if got != b - a:
                raise FfmpegError(f"{Path(top['path']).name}: drew {got} of {b - a} frames at {a / self.fps:.2f} s "
                                  '(does the clip end early?)')
            tmp.replace(out)
        finally:
            tmp.unlink(missing_ok=True)
        self.drawn += 1
        return out

    def _sound(self, audio):
        """V1 clips' own audio, joined to the sample, with per-clip gain and frame fades."""
        mix = np.empty((round(self.frames / self.fps * SR), 2), np.float32)
        for i, it in enumerate(self.items[1]):
            a, b = (round(f / self.fps * SR) for f in (it['at'], it['at'] + it['len']))
            t, n = it['src_in'] / self.fps, b - a
            raw = _ff(['-ss', f'{t:.6f}', '-i', it['path'], '-t', f'{n / SR + 0.1:.6f}', '-vn', '-ac', '2',
                       '-ar', SR, '-f', 'f32le', '-'])
            src = np.frombuffer(raw, np.float32).reshape(-1, 2)[:n]
            x = mix[a:b]
            x[:len(src)] = src
            x[len(src):] = 0
            gain, fades = self.audio.get(i, (None, [0, 0]))
            x *= 10 ** ((self.voice_gain if gain is None else gain) / 20)
            for side, fr in enumerate(fades):
                k = min(n, round(fr / self.fps * SR))
                if k:
                    ramp = np.linspace(0, 1, k, dtype=np.float32)[:, None]
                    if side == 0:
                        x[:k] *= ramp
                    else:
                        x[-k:] *= ramp[::-1]
        mix.tofile(audio)

    def render(self, target_dir, name, timeout_s, size=(W, H)):
        scale = size[0] // W
        out = Path(target_dir) / f'{name}.mp4'
        if self.encoder is None:
            self.connect()
        rate = Fraction(self._rate())
        factor = 1000 if rate.numerator < 1000 else 1
        self.clock, tick = rate.numerator * factor, rate.denominator * factor
        self.draw_key = _sha(DRAW_CODE, self.encoder, self._encode(scale), size, self._rate())
        parts = self.cache / 'segments'
        parts.mkdir(parents=True, exist_ok=True)
        # Two builds of one reel share the pieces: the second waits here and then reuses them.
        with render_lock(parts / 'lock') as busy, tempfile.TemporaryDirectory(dir=parts) as td:
            start = time.monotonic()
            self.waited = 0.0
            segs = [self._draw(a, b, top, box, scale) for a, b, top, box in self._pieces()]
            drawn = time.monotonic()
            audio = Path(td) / 'voice.f32'
            self._sound(audio)
            mixed = time.monotonic()
            listing = parts / 'list.txt'
            names = [s.name for s in segs]
            listing.write_text(''.join(f"file '{name}'\n" for name in names))
            tmp = Path(td) / 'render.mp4'
            # concat rounds duration offsets to microseconds. Reclock from packet number instead.
            _ff(['-f', 'concat', '-auto_convert', '0', '-i', listing, '-f', 'f32le', '-ar', SR, '-ac', 2, '-i', audio,
                 '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-bsf:v', f'setts=ts=N*{tick}:duration={tick}',
                 '-video_track_timescale', self.clock, '-movie_timescale', self.clock,
                 '-c:a', 'aac', '-b:a', '320k', '-movflags', '+faststart', tmp])
            got = count_frames(tmp)
            if got != self.frames:
                raise FfmpegError(f'the render has {got} of {self.frames} frames')
            tmp.replace(out)
            # Publish the new generation only after a complete mux. A gain retry is not another edit.
            index = parts / 'generations.json'
            current, previous = json.loads(index.read_text()) if index.exists() else ([], [])
            if names != current:
                current, previous = names, current
                staged = Path(td) / index.name
                staged.write_text(json.dumps([current, previous]))
                staged.replace(index)
            keep = set(current + previous)
            for old in parts.iterdir():
                if old.suffix in ('.mkv', '.mp4') and old.name not in keep:
                    old.unlink()
            for k, secs in [('wait', busy + self.waited), ('draw', drawn - start - self.waited), ('mix', mixed - drawn), ('join', time.monotonic() - mixed)]:
                self.seconds[k] = round(self.seconds.get(k, 0) + secs, 3)
        return str(out), {'JobStatus': 'Complete', 'pieces_drawn': self.drawn, 'pieces_reused': self.reused,
                          'seconds': self.seconds}


def count_frames(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_packets', '-show_entries',
                        'stream=nb_read_packets', '-of', 'csv=p=0', str(path)], capture_output=True, text=True)
    return int(r.stdout.strip().strip(',') or 0)
