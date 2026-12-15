"""The detail read's count of reads that enrich a deferred row (SCA-9191 class D)."""

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from routers import conversations as conversations_router
from utils.conversations import enrichment_owed_log


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    monkeypatch.setattr(enrichment_owed_log, '_LOGS', {False: [0.0, 0], True: [0.0, 0]})


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if 'detail_enrichment_owed' in r.getMessage()]


def test_one_line_a_second_carries_every_read(caplog):
    caplog.set_level(logging.WARNING, logger=enrichment_owed_log.logger.name)
    log = enrichment_owed_log.note
    log(False, now=100.0)
    log(False, now=100.2)
    log(False, now=100.9)
    log(True, now=100.9)
    log(False, now=101.0)
    assert _lines(caplog) == [
        'event=detail_enrichment_owed explicit_open=0 reads=1',
        'event=detail_enrichment_owed explicit_open=1 reads=1',
        'event=detail_enrichment_owed explicit_open=0 reads=3',
    ]
    assert all(r.levelno == logging.WARNING for r in caplog.records if 'detail_enrichment_owed' in r.getMessage())


def _read(monkeypatch, row, *, header=None, query=None):
    enrich = MagicMock(side_effect=lambda _uid, conversation, **_: conversation)
    monkeypatch.setattr(conversations_router, '_enrich_deferred_conversation', enrich)
    monkeypatch.setattr(conversations_router, '_get_valid_conversation_by_id', lambda *a, **k: dict(row))
    monkeypatch.setattr(conversations_router, 'live_recap_enabled', lambda _uid: False)
    monkeypatch.setattr(conversations_router.v3_first_open, 'note', lambda *a, **k: None)
    monkeypatch.setattr(conversations_router, 'background_outline_flex_enabled', lambda: False)
    monkeypatch.setattr(conversations_router.transcribing_hold, 'read_admissions', lambda *a, **k: {})
    monkeypatch.setattr(conversations_router, '_assert_detail_visible', lambda *a, **k: None)
    monkeypatch.setattr(conversations_router.transcribing_hold, 'project', lambda conversation, **_: conversation)
    monkeypatch.setattr(conversations_router.historical_projection, 'project', lambda conversation: conversation)
    monkeypatch.setattr(conversations_router, 'present_generated_note_sections', lambda conversation: conversation)
    request = SimpleNamespace(headers=header or {}, query_params=query or {})
    conversations_router.get_conversation_by_id(
        row['id'], source=None, include_discarded=None, uid='uid', include_translations=False, request=request
    )
    return enrich.call_count


@pytest.mark.parametrize(
    'row,header,query,logged',
    [
        ({'deferred': True}, None, None, 'explicit_open=0'),
        ({'deferred': True, 'idle_backlog': True}, {'X-Omi-Recording-Detail': '1'}, None, 'explicit_open=1'),
        ({'deferred': True, 'idle_backlog': True}, None, None, None),
        ({'deferred': True, 'processing_deferred': True}, None, None, None),
        ({'deferred': True}, None, {'status_poll': '1'}, None),
        ({}, None, None, None),
    ],
)
def test_logged_exactly_when_python_enriches(monkeypatch, caplog, row, header, query, logged):
    caplog.set_level(logging.WARNING, logger=enrichment_owed_log.logger.name)
    row = dict(row, id='c1', status='completed')
    enriched = _read(monkeypatch, row, header=header, query=query)
    lines = _lines(caplog)
    assert enriched == (1 if logged else 0)
    assert lines == ([f'event=detail_enrichment_owed {logged} reads=1'] if logged else [])
    assert all('uid' not in line and 'c1' not in line for line in lines)
