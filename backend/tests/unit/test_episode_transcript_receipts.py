"""Projection receipts stay import-pure and never retain transcript payloads."""

from collections import OrderedDict
from pathlib import Path

import pytest

from utils.episodes import transcript_receipts as receipts

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def queue(monkeypatch):
    monkeypatch.setattr(receipts, '_pending', OrderedDict())
    monkeypatch.setattr(receipts, '_dropped', 0)


def test_receipts_coalesce_ids_and_rollovers_without_retaining_content():
    client = object()
    assert receipts.enqueue('u', {'id': 'a', 'transcript_segments': object()}, firestore_client=client)
    assert receipts.enqueue(
        'u', {'id': 'a', '_sync_size_rollover_rows': [({'id': 'b'}, None)]}, firestore_client=client
    )
    assert len(receipts._pending) == 2
    assert receipts.take(1) == [('u', 'a', client)]
    assert receipts.take() == [('u', 'b', client)]
    assert receipts.take() == []


def test_receipt_overflow_is_bounded_and_observable(monkeypatch, caplog):
    monkeypatch.setattr(receipts, 'MAX_PENDING', 1)
    assert receipts.enqueue('u', {'id': 'a'})
    assert not receipts.enqueue('u', {'id': 'b'})
    assert receipts.enqueue('u', {'id': 'a'})
    assert receipts.take() == [('u', 'a', None)]
    assert receipts.take_dropped() == 1
    assert receipts.take_dropped() == 0
    assert 'capacity_full' in caplog.text
