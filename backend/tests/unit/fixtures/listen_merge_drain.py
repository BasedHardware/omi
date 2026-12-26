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
        'serving': ['new'],
        'registered': ['new'],
        'legacy': ['old'],
        'terminated': ['old'],
        'unknown_writers': 0,
        'open_holds': 0,
        'unresolved_uploads': 0,
        'private': {'old': {'submitted': 1, 'terminal': 1}},
        'regional': {'old': {'submitted': 0, 'terminal': 0}},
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
