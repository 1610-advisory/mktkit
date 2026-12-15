"""Stand-in for transcribe.py in the tests: "hears" the words in $FAKE_HEARD (or, for the large
model, $FAKE_HEARD_LARGE) and writes the same word JSON."""
import json
import os
import sys
from pathlib import Path

a = sys.argv[1:]
out = Path(a[a.index('--out') + 1])
heard = os.environ.get('FAKE_HEARD', '')
if a[a.index('--model') + 1] == 'large-v3':
    heard = os.environ.get('FAKE_HEARD_LARGE', heard)
words = [{'word': ' ' + w, 'start': i * 0.5, 'end': i * 0.5 + 0.4} for i, w in enumerate(heard.split())]
out.write_text(heard)
out.with_suffix('.json').write_text(json.dumps({'text': heard, 'segments': [{'words': words}]}))
