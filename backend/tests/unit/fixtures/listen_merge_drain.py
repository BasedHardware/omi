"""Synthetic Release inventory for a single data plane."""

import json
from itertools import count

import pytest

from config import listen_merge_drain

DATABASE = 'projects/test/databases/(default)'


def receipt():
    return {
        'database': DATABASE,
        'inventory_ref': 'test-inventory',
        'termination_ref': 'test-terminations',
        'uploads_ref': 'test-storage-audit',
        'storage_drain_ref': 'test-storage-drain',
        'last_exit_at': '2026-12-25T09:00:00Z',
        'storage_settled_at': '2026-12-25T10:00:00Z',
        'serving': ['listen:new', 'pusher:new'],
        'registered': ['listen:new', 'pusher:new'],
        'legacy': ['old'],
        'terminated': ['old'],
        'unknown_writers': 0,
        'open_holds': 0,
        'unresolved_uploads': 0,
        'private': {
            'scope': 'all_private_reservations_media_manifests',
            'complete': True,
            'started_at': '2026-12-26T01:00:00Z',
            'examined': 3,
            'matched': 2,
            'recovered': 1,
            'explained': 0,
            'dispositions_ref': 'test-private-repair',
        },
        'regional': {
            'scope': 'all_regional_routes',
            'complete': True,
            'started_at': '2026-12-26T02:00:00Z',
            'examined': 5,
            'matched': 4,
            'recovered': 0,
            'explained': 1,
            'dispositions_ref': 'test-regional-review',
        },
    }


@pytest.fixture
def drain(tmp_path, monkeypatch):
    revision = count()

    def install(data):
        path = tmp_path / f'drain-{next(revision)}.json'
        path.write_text(json.dumps(data))
        monkeypatch.setattr(listen_merge_drain, 'RECEIPT', path)

    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', 'true')
    install(receipt())
    return install
