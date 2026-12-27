"""Write the conversations-count cases (SCA-9191): GET /v1/conversations/count and
/v1/conversations/hidden-noise-counts on the stored shapes of the integrator's recorder seeds
(go-flip/conv/COUNT-RECORDER-SEEDS.md). The documents are the raw rows Go's own count test seeds
(internal/adapters/conversationviews/count_test.go: seedDetail, seedMany), so the Go replay seeds
exactly what Python was recorded on. Values are invented; nothing comes from production.

Run from backend/:
  PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens.count_cases
then record with `python -m parity.port_goldens record --unit conversations-count`.
"""

from __future__ import annotations

import base64
import gzip
import json
import sys
from datetime import datetime, timedelta, timezone

from .app import TEST_ADMIN_KEY
from .conv_taps import value
from .snapshot import canonical, corpus_dir

UNIT = 'conversations-count'
UID = 'uid-test-owner'  # Go's ownerID in the conversationviews tests
NOW = datetime(2026, 3, 1, 10, 0, 0, tzinfo=timezone.utc)
CREATED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
CONVERSATIONS = f'users/{UID}/conversations'


def detail_row(ident: str, **fields) -> dict:
    """seedDetail: id, created_at and a structured title, then the row's own fields."""
    return {'id': ident, 'created_at': CREATED, 'structured': {'title': 'Synthetic note'}, **fields}


def count_shape() -> dict:
    """Shape A: one row of every kind count_hidden handles."""
    live = {'expires_at': float(NOW.timestamp() + 60)}
    rows = {
        'v1': {}, 'v2': {}, 'v3': {},
        'd1': {'deleted': True},
        'd2': {'deleted': True, 'discarded': True},  # a donor redirect
        'x1': {'discarded': True},
        'r1': {'recording': True, 'status': 'in_progress'},
        'h1': {'home_hidden': True},
        'hr': {'home_hidden': True, 'recording': True, 'status': 'in_progress'},
        'dup': {'dream_duplicate_of': 'v1'},
        'dd': {'dream_duplicate_of': 'v2', 'deleted': True},
        'p1': {'sync_bridge_pending': live},
        'p2': {'sync_bridge_pending': live, 'has_photos': 1},
        'p3': {'sync_bridge_pending': {'expires_at': int(NOW.timestamp()) - 60}},
        'm1': {},
        's1': {'sync_merged_into': 'v1'},
    }  # fmt: skip
    docs = {
        f'{CONVERSATIONS}/{ident}': detail_row(
            ident, **{'discarded': False, 'status': 'completed', 'source': 'omi', **f}
        )
        for ident, f in rows.items()
    }
    docs[f'users/{UID}/deleted_conversations/m1'] = {'reason': 'fixture'}
    return docs


def many(prefix: str, n: int, **fields) -> dict:
    """seedMany: prefix-NNNNN, created_at one minute apart ending one minute before now."""
    return {
        f'{CONVERSATIONS}/{prefix}-{i:05d}': {
            'created_at': NOW - timedelta(minutes=i + 1),
            'discarded': False,
            **fields,
        }
        for i in range(n)
    }


def noise_tombstones() -> dict:
    """Shape D: discarded noise, two counted and two excluded by truthiness, each tombstoned."""
    docs = {}
    for ident, f in {'n1': {}, 'n2': {}, 'n3': {'deleted': 1}, 'n4': {'sync_relevance_user_kept': 'yes'}}.items():
        docs[f'{CONVERSATIONS}/{ident}'] = detail_row(
            ident, **{'discarded': True, 'content_kind': 'noise', 'status': 'completed', **f}
        )
        docs[f'users/{UID}/deleted_conversations/{ident}'] = {'reason': 'fixture'}
    return docs


def given(docs: dict, packed: bool) -> dict:
    documents = {path: {'fields': value(fields)['mapValue']['fields']} for path, fields in docs.items()}
    out = {'clock': '2026-03-01T10:00:00Z', 'id_seed': 1, 'env': {}, 'redis': {}}
    if packed:
        raw = json.dumps(documents, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        out['firestore_packed'] = {
            'count': len(documents),
            'encoding': 'gzip+base64',
            'data': base64.b64encode(gzip.compress(raw, mtime=0)).decode('ascii'),
        }
    else:
        out['firestore'] = documents
    return out


def case(name: str, seed: str, path: str, query: list, docs: dict, note: str) -> dict:
    return {
        'schema': 'parity-case/v1',
        'unit': UNIT,
        'id': f'{UNIT}-{name}',
        'rules': ['SCA-9191'],
        'note': f'{seed}: {note}',
        'normalize': ['server-timestamp-in-window'],
        'given': given(docs, packed=len(docs) > 100),
        'when': {
            'method': 'GET',
            'path': path,
            'query': query,
            'headers': [['Authorization', f'Bearer {TEST_ADMIN_KEY}{UID}']],
            'json': None,
        },
    }


COUNT = '/v1/conversations/count'
NOISE = '/v1/conversations/hidden-noise-counts'


def cases() -> list[dict]:
    a = count_shape()
    completed = many('row', 2050, status='completed')
    recordings = many('rec', 10001, recording=True, status='in_progress')
    noise = noise_tombstones()
    window = [['start_date', '2026-01-01T00:00:00Z'], ['end_date', '2026-01-31T00:00:00Z']]
    return [
        case('shape-default', 'A1', COUNT, [], a, 'unfiltered'),
        case('shape-completed', 'A2', COUNT, [['statuses', 'completed']], a, 'statuses=completed'),
        case('shape-source', 'A3', COUNT, [['sources', 'omi']], a, 'sources=omi, echoed'),
        case('shape-archive', 'A4', COUNT, [['include_discarded', 'true']], a, 'include_discarded'),
        case('shape-empty-folder', 'A5', COUNT, [['folder_id', '']], a, 'folder_id present and empty'),
        case('shape-aware-start', 'A6', COUNT, [['start_date', '2026-01-01T00:00:00Z']], a, 'an aware bound'),
        case('shape-naive-start', 'A7', COUNT, [['start_date', '2026-01-01']], a, 'a naive bound'),
        case(
            'shape-sources-statuses', 'A8', COUNT, [['sources', 'omi,phone'], ['statuses', 'completed,processing']],
            a, 'many sources with many statuses',
        ),
        case('2050-completed', 'B1', COUNT, [['statuses', 'completed']], completed, '2,050 completed rows'),
        case('10001-recordings', 'C1', COUNT, [], recordings, '10,001 recordings, unfiltered'),
        case(
            '10001-recordings-completed', 'C2', COUNT, [['statuses', 'completed']], recordings,
            '10,001 recordings, filtered',
        ),
        case('noise-tombstones', 'D1', NOISE, window, noise, 'tombstoned noise'),
        case(
            'noise-tombstones-fractional', 'D2', NOISE,
            [['start_date', '2026-01-01T00:00:00.12Z'], ['end_date', '2026-01-31T00:00:00Z']], noise,
            'a fractional bound, echoed',
        ),
        case(
            'noise-truncated', 'E1', NOISE,
            [['start_date', '2026-02-01T00:00:00Z'], ['end_date', '2026-03-01T12:00:00Z']],
            many('noise', 1001, discarded=True, content_kind='noise', status='completed'),
            '1,001 noise rows past the 1,000 cap',
        ),
    ]  # fmt: skip


def main() -> int:
    out = corpus_dir(UNIT)
    out.mkdir(parents=True, exist_ok=True)
    recorded = {}
    for path in out.glob(f'{UNIT}-*.json'):
        data = json.loads(path.read_text(encoding='utf-8'))
        recorded[data['id']] = data
    seen = set()
    for item in cases():
        seen.add(item['id'])
        previous = recorded.get(item['id']) or {}
        # A recording is kept only for the request it answered.
        if previous.get('given') == item['given'] and previous.get('when') == item['when']:
            for field in ('then', 'python', 'expect_go'):
                if field in previous:
                    item[field] = previous[field]
        (out / f'{item["id"]}.json').write_text(canonical(item), encoding='utf-8')
    for path in out.glob(f'{UNIT}-*.json'):
        if path.stem not in seen:
            path.unlink()
    print(f'count_cases: wrote {len(seen)} cases to {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
