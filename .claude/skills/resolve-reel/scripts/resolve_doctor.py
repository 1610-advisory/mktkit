"""Is Resolve ready for a build? Read-only checks behind `reel.py doctor`. Never opens Resolve.

Before this, a closed Resolve showed up as a 30 s connection timeout, or as a failed build after the
gates and the captions had already run.
"""
import json
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

APP = Path('/Applications/DaVinci Resolve/DaVinci Resolve.app')
LUT_DIR = Path('/Library/Application Support/Blackmagic Design/DaVinci Resolve/LUT')
PREFS = Path.home() / 'Library/Preferences/Blackmagic Design/DaVinci Resolve/config.dat'
HERE = Path(__file__).resolve().parent
# Set to '' after one good build with a person at the screen: then the route is open to everyone again.
NOT_READY = ('NOT READY to run on its own: this version has not finished a build in Resolve yet '
             '(it can stop answering in the middle, and only a person at the screen sees why).')

PING = '''
import json, sys
sys.path.insert(0, sys.argv[1])
import reel
try:
    r = reel.connect_resolve()
    p = r.GetProjectManager().GetCurrentProject()
    print(json.dumps({"product": r.GetProductName(), "version": r.GetVersionString(),
                      "project": p.GetName() if p else None, "rendering": bool(p and p.IsRenderingInProgress())}))
except reel.BackendError as e:
    print(json.dumps({"error": str(e)}))
'''


def running():
    return subprocess.run(['pgrep', '-f', str(APP / 'Contents/MacOS/Resolve')], capture_output=True).returncode == 0


def ping(timeout=12):
    """Ask Resolve its name in a child process: an open dialog blocks its API with no error."""
    try:
        r = subprocess.run([sys.executable, '-c', PING, str(HERE)], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {'error': f'no answer in {timeout} s', 'hung': True}
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {'error': (r.stderr.strip().splitlines() or ['no answer'])[-1][:200]}


def resolve_ready():
    """(ready, one sentence that says what to do)."""
    if not APP.exists():
        return False, 'DaVinci Resolve is not on this machine.'
    if not running():
        return False, 'Resolve is not open. Open it and wait for the Project Manager.'
    a = ping()
    if a.get('hung'):
        return False, 'Resolve is open but does not answer. Close any dialog on its screen.'
    if a.get('error'):
        return False, f"Resolve is open but scripting fails: {a['error']}."
    if 'Studio' not in (a.get('product') or ''):
        return False, 'This is the free Resolve. Scripts need DaVinci Resolve Studio.'
    return True, ''


def check(style_path=None, lock=None):
    """[(status, name, detail, fix)], status OK, WARN or FAIL."""
    rows = []

    def add(status, name, detail, fix=''):
        rows.append((status, name, detail, fix))

    if not APP.exists():
        add('FAIL', 'app', f'not found: {APP}', 'install DaVinci Resolve Studio, or use --route ffmpeg')
        return rows
    ver = plistlib.loads((APP / 'Contents/Info.plist').read_bytes()).get('CFBundleShortVersionString', '?')
    add('OK', 'app', f'DaVinci Resolve {ver}')
    try:
        mode = next((ln.split('=')[1].strip() for ln in PREFS.read_text(errors='replace').splitlines()
                     if ln.startswith('System.Scripting.Mode')), None)
    except OSError:
        mode = None
    if mode == '0':
        add('FAIL', 'scripting switch', 'External scripting is off',
            'Resolve > Preferences > System > General > External scripting using = Local, then restart Resolve')
    elif mode is None:
        add('WARN', 'scripting switch', 'cannot read the preference file; the live answer below decides')
    else:
        add('OK', 'scripting switch', 'on')
    if not running():
        add('FAIL', 'open', 'Resolve is not open', 'open DaVinci Resolve and wait for the Project Manager')
    else:
        a = ping()
        if a.get('hung'):
            add('FAIL', 'answer', 'Resolve is open but does not answer', 'close any dialog on its screen; else restart Resolve')
        elif a.get('error'):
            add('FAIL', 'answer', a['error'], 'check the scripting switch, then restart Resolve')
        elif 'Studio' not in (a.get('product') or ''):
            add('FAIL', 'answer', f"{a.get('product')} (scripts need Studio)", 'install DaVinci Resolve Studio')
        else:
            add('OK', 'answer', f"{a['product']} {a['version']}, project {a['project']!r}")
            if a.get('rendering'):
                add('WARN', 'busy', 'a render is running', 'wait for it to finish')
    if lock:
        add('WARN', 'build lock', f"held by {lock.get('owner')} since {lock.get('started_at') or '?'}",
            'wait, or build with --wait-lock 5400; reel.py lock status')
    free = shutil.disk_usage(Path.home()).free / 1e9
    add('OK' if free > 20 else 'WARN', 'disk', f'{free:.0f} GB free', '' if free > 20 else 'free some space before a render')
    if style_path:
        rows += [(*r, '')[:4] for r in check_style(Path(style_path).resolve())]
    return rows


def cube_table(path):
    """The numbers of a .cube, without its title and comments."""
    return [ln for ln in path.read_text().splitlines() if ln[:1] in '-.0123456789' and ln.strip()]


def check_style(sp):
    rows, style, root = [], json.loads(sp.read_text()), sp.parents[1]
    g = (style.get('resolve') or {}).get('grade') or {}
    lut = g.get('lut_resolve')
    if not lut:
        rows.append(('FAIL', 'look LUT', 'resolve.grade.lut_resolve is not set', 'make one: dwg_look.py write (SKILL.md step 0)'))
    elif not (LUT_DIR / lut).is_file():
        rows.append(('FAIL', 'look LUT', f'{lut} is not in the Resolve LUT folder', f'copy it to {LUT_DIR / lut}'))
    else:
        prof = root / g['look_profile'] if g.get('look_profile') else None
        rel = json.loads(prof.read_text()).get('lut') if prof and prof.exists() else None
        if rel and (root / rel).exists() and cube_table(root / rel) != cube_table(LUT_DIR / lut):
            rows.append(('WARN', 'look LUT', f'{lut} in Resolve differs from {rel}', 'copy the one you want over the other'))
        else:
            rows.append(('OK', 'look LUT', lut))
    if not g.get('camera_input'):
        rows.append(('WARN', 'camera input', 'resolve.grade.camera_input is not set', 'set it from the clip metadata'))
    if g.get('post_drx') and not (root / g['post_drx']).is_file():
        rows.append(('FAIL', 'node template', f"{g['post_drx']} not found", 'restore the .drx or remove post_drx'))
    for part in ('captions', 'cover'):
        f = (style.get(part) or {}).get('font')
        if not f or not Path(f).is_file():
            rows.append(('FAIL', f'{part} font', f or 'not set', f'set {part}.font to a font file in reel-style.json'))
    return rows
