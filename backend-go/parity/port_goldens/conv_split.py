"""Copy each component's recorded taps beside the Go package that must match them (SCA-9191).

    python3 backend-go/parity/port_goldens/conv_split.py [--check]

Reads `backend-go/parity/corpus/conversations-read/*.json` (`then.taps`, packed by `record`) and
writes `backend-go/internal/adapters/conversationviews/readmodel/<component>/testdata/goldens/taps.json.gz`:
one gzipped JSON array of that component's taps across all cases, in case order (`gunzip -c` to read one), each
`{case, component, oracle, input, output | error}` (readmodel.Tap; replay with readmodel/readmodeltest).
A derived case (`derived` set: its Python answer is not the Go target) is left out, and so are the
`cut` cases: Python cuts the deleted parts inside the read that detailread's taps stop at, Go after
it (readmodel/disclosure, with an oracle of its own), so the handler replays them whole. `--check`
writes nothing and fails when a file would change. Pure file work: no backend import.
"""

from __future__ import annotations

import base64
import gzip
import json
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
CORPUS = REPO / 'backend-go' / 'parity' / 'corpus' / 'conversations-read'
VIEWS = REPO / 'backend-go' / 'internal' / 'adapters' / 'conversationviews' / 'readmodel'
COMPONENTS = [
    'storedcodec',
    'rowprep',
    'rowfacts',
    'rowvisible',
    'pagecursor',
    'pagefill',
    'convstore',
    'homemode',
    'homeproject',
    'detailread',
    'convwire',
]


def canonical(taps: list) -> bytes:
    """A JSON array, one compact tap per line, gzipped with mtime 0: plain JSON is 25 MB."""
    lines = [json.dumps(tap, sort_keys=True, separators=(',', ':'), ensure_ascii=False) for tap in taps]
    return gzip.compress(('[\n' + ',\n'.join(lines) + '\n]\n').encode('utf-8'), mtime=0)


def unpack(packed: dict) -> list:
    """conv_taps.pack, reversed (kept here so this script imports nothing from the backend)."""
    if packed.get('encoding') != 'gzip+base64':
        raise ValueError(f'then.taps: unknown encoding {packed.get("encoding")!r}')
    return json.loads(gzip.decompress(base64.b64decode(packed['data'])))


def planned() -> dict[Path, bytes]:
    grouped = defaultdict(list)
    for path in sorted(CORPUS.glob('conversations-read-*.json')):
        if '-cut-' in path.stem:
            continue
        case = json.loads(path.read_text(encoding='utf-8'))
        if case.get('derived') or not (case.get('then') or {}).get('taps'):
            continue
        for tap in unpack(case['then']['taps']):
            if tap['component'] in COMPONENTS:
                grouped[tap['component']].append({'case': case['id'], **tap})
    # One file per component: a file per case made the PR too many files for GitHub's compare.
    return {VIEWS / c / 'testdata' / 'goldens' / 'taps.json.gz': canonical(taps) for c, taps in grouped.items()}


def main(argv: list[str]) -> int:
    check = '--check' in argv
    files = planned()
    stale = [p for c in COMPONENTS for p in (VIEWS / c / 'testdata' / 'goldens').glob('*.json*') if p not in files]
    changed = [p for p, data in files.items() if not p.exists() or p.read_bytes() != data]
    if check:
        for p in changed + stale:
            print(f'DIFFERS {p.relative_to(REPO)}', file=sys.stderr)
        return 1 if changed or stale else 0
    for p in stale:
        p.unlink()
    for p, data in files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    counts = {p.parent.parent.parent.name: len(json.loads(gzip.decompress(data))) for p, data in files.items()}
    print('conv_split: taps ' + ' '.join(f'{c}={counts.get(c, 0)}' for c in COMPONENTS))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
