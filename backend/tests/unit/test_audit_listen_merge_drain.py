"""Only offline inventory records, no storage or credentials."""

import json
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest

from scripts.audit_listen_merge_drain import audit


@pytest.mark.parametrize(
    'route, obj, finding',
    [
        (dict(bucket='private', path='raw-live/u/cid/pack/media'), None, 'private-route 1'),
        (
            None,
            dict(
                bucket='private',
                name='audio-outbox/u/cid/pack/manifest',
                metadata={'format': 'audio-custody-manifest-v1'},
            ),
            'private-manifest 1',
        ),
    ],
    ids=['empty-reservation', 'orphan-manifest'],
)
def test_private_gap_without_any_media_fails_audit(tmp_path, route, obj, finding):
    script = Path(__file__).resolve().parents[2] / 'scripts' / 'audit_listen_merge_drain.py'
    routes, objects = tmp_path / 'routes.jsonl', tmp_path / 'objects.jsonl'
    for path, row in [(routes, route), (objects, obj)]:
        path.write_text(json.dumps(row) + '\n' if row else '', encoding='utf-8')
    result = subprocess.run(
        [
            sys.executable,
            script,
            '--routes',
            routes,
            '--objects',
            objects,
            '--private-bucket',
            'private',
            '--regional-bucket',
            'regional',
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)['private'] == {'examined': 1, 'matched': 0}
    assert result.stderr.strip() == finding


def test_regional_audit_includes_unmarked_legacy_reservations():
    base = dict(bucket='regional', conversation_id='cid', path='raw-live/u/cid/pack/a.bin')
    published = dict(
        base, published_for='cid', receipt=dict(base, generation='1', manifest_path='manifest', manifest_generation='2')
    )
    rows = [
        dict(base, bucket='private'),
        base,
        dict(base, pending_for='cid'),
        published,
        dict(published, published_for='other'),
    ]
    gaps = StringIO()
    assert audit(rows, [], 'private', 'regional', gaps) == {
        'regional': {'examined': 4, 'matched': 1},
        'private': {'examined': 1, 'matched': 0},
    }
    assert gaps.getvalue().splitlines() == ['regional 2', 'regional 3', 'regional 5', 'private-route 1']
    with pytest.raises(ValueError, match='unknown route bucket'):
        audit([dict(base, bucket='unknown')], [], 'private', 'regional', gaps)


def test_private_reservation_requires_exact_media_path_in_pack():
    paths = ['raw-live/u/cid/a/missing', 'raw-live/u/cid/b/media', 'raw-live/u/cid/b/media.enc']
    routes = [dict(bucket='private', path=path) for path in paths]
    objects = [
        dict(bucket='private', name=paths[2]),
        dict(bucket='private', name='audio-outbox/u/cid/b/other.enc', metadata={'format': 'audio-custody-manifest-v1'}),
    ]
    gaps = StringIO()
    assert audit(routes, objects, 'private', 'regional', gaps)['private'] == {'examined': 5, 'matched': 3}
    assert gaps.getvalue().splitlines() == ['private-route 1', 'private-route 2']
    with pytest.raises(ValueError, match='sorted'):
        audit(reversed(routes), objects, 'private', 'regional', gaps)


def test_private_audit_requires_unique_manifest_and_exact_framed_name():
    def raw(name, **metadata):
        return dict(bucket='private', name='raw-live/u/cid/' + name, metadata=metadata)

    def manifest(name):
        return dict(
            bucket='private', name='audio-outbox/u/cid/' + name, metadata={'format': 'audio-custody-manifest-v1'}
        )

    rows = [
        raw('a/media'),
        manifest('a/different-digest'),
        raw('b/media'),
        manifest('c/manifest'),
        raw('d/media', custody_manifest_path='audio-outbox/u/cid/d/media'),
        manifest('d/other'),
        raw('e/media'),
        manifest('e/first'),
        manifest('e/second'),
        raw('f/media.enc', custody_manifest_path='audio-outbox/u/cid/f/media.enc'),
        manifest('f/media.enc'),
        raw('g/media', frame_schema='audio_frames_v1'),
        manifest('g/other'),
    ]
    gaps = StringIO()
    assert audit([], rows, 'private', 'regional', gaps)['private'] == {'examined': 13, 'matched': 4}
    assert gaps.getvalue().splitlines() == [
        'private-media 3',
        'private-manifest 4',
        'private-media 5',
        'private-manifest 6',
        'private-media 7',
        'private-manifest 8',
        'private-manifest 9',
        'private-media 12',
        'private-manifest 13',
    ]
    with pytest.raises(ValueError, match='sorted'):
        audit([], reversed(rows), 'private', 'regional', gaps)
