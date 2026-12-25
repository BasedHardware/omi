"""How a repair compares stored audio with the saved list, and what it refuses to decide."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import record_projection_rebuild as jobs
from utils.batch_pipeline import record_projection_rebuild as rebuilds


def part(*stamps, spans=None, seconds=60.0):
    spans = [(stamp, stamp + seconds) for stamp in stamps] if spans is None else spans
    return {'chunk_timestamps': list(stamps), 'chunk_spans': [{'start': a, 'end': b} for a, b in spans]}


@pytest.mark.parametrize(
    'stored,saved,missing',
    [
        ([part(0, 60)], [part(0, 60)], 0),
        ([part(0, 60)], [], 120),
        ([part(0, 60, 120)], [part(0, 60)], 60),
        ([part(0, 60, 120)], [part(0, 120)], 60),
        ([part(5, spans=[(5, 55)])], [part(0, 60)], 0),
        ([part(0, 60)], [part(0.0004, 60)], 0),
        ([part(0, 60)], [part(0, 60, spans=[])], 0),
        ([part(0, 60, spans=[])], [part(0)], float('inf')),
    ],
)
def test_missing_seconds(stored, saved, missing):
    assert rebuilds.missing_seconds(stored, saved) == pytest.approx(missing, abs=0.01)


def _piece(start, end, reason='invalid'):
    return {'reason': reason, 'start': str(start), 'end': str(end)}


@pytest.mark.parametrize(
    'listed,skipped,expected',
    [
        ((0, 60), _piece(60, 90), ('complete', {'invalid'})),
        ((0, 60), _piece(10, 20), ('complete', set())),
        ((0, 60), _piece(10, 20, 'arrival_clock'), ('complete', {'arrival_clock'})),
        ((0, 60), {'reason': 'bounds', 'start': None, 'end': None}, ('complete', {'bounds'})),
        (None, _piece(0, 30, 'missing_manifest'), ('empty', {'missing_manifest'})),
    ],
)
def test_a_skipped_piece_counts_unless_its_time_is_listed(monkeypatch, listed, skipped, expected):
    chunks = []
    if listed:
        start, end = listed
        span = {'start': start, 'samples': (end - start) * 16000, 'sample_rate': 16000}
        chunks = [{'timestamp': start, 'path': 'chunk', 'span': span}]
    files = [part(listed[0])] if listed else []
    monkeypatch.setattr(rebuilds.audio_archive, 'admitted', lambda *_: True)
    monkeypatch.setattr(rebuilds.storage, 'get_private_cloud_sync_bucket', lambda: None)
    monkeypatch.setattr(rebuilds.storage, 'list_audio_chunks', lambda *_, **__: chunks)
    monkeypatch.setattr(
        rebuilds.storage, 'list_packs', lambda *_, skipped, **__: skipped.append(piece) or [], raising=False
    )
    monkeypatch.setattr(
        rebuilds.conversations_db, 'get_conversation_raw_snapshot', lambda *_, **__: {'audio_files': files}
    )
    monkeypatch.setattr(
        rebuilds.conversations_db,
        'create_audio_files_from_chunks',
        lambda *_, **__: [SimpleNamespace(model_dump=lambda f=f: f) for f in files],
    )
    piece, unreadable = skipped, set()
    assert (rebuilds.classify('u', 'c', unreadable=unreadable), unreadable) == expected


def test_nothing_is_decided_while_raw_pieces_are_not_served(monkeypatch):
    monkeypatch.setattr(rebuilds.audio_archive, 'admitted', lambda *_: False)
    assert rebuilds.classify('u', 'c') == 'deferred'


def test_rebuild_refuses_to_shorten_a_list(monkeypatch):
    monkeypatch.setattr(rebuilds, 'projection_owner_gone', lambda *_: False)
    monkeypatch.setattr(jobs, 'preflight_projection', lambda *_: True)
    stored = SimpleNamespace(model_dump=lambda: part(0))
    monkeypatch.setattr(rebuilds, 'discover', lambda *_, **__: ([part(0, 60)], [1], [stored], True))
    apply = MagicMock()
    monkeypatch.setattr(jobs, 'apply_projection', apply)
    assert rebuilds.rebuild('u', 'c', repair=True) == 'would_shorten'
    apply.assert_not_called()
