"""The detail read's count of reads that enrich a deferred row (SCA-9191 class D)."""

import logging

import pytest

from utils.conversations import enrichment_owed_log


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    monkeypatch.setattr(enrichment_owed_log, '_MINUTE', [0.0, 0])


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if 'detail_enrichment_owed' in r.getMessage()]


def test_one_line_per_read_up_to_the_minute_cap(caplog):
    caplog.set_level(logging.WARNING, logger=enrichment_owed_log.logger.name)
    note = enrichment_owed_log.note
    note(False, now=100.0)
    note(False, now=100.1)
    note(True, now=100.2)
    assert _lines(caplog) == [
        'event=detail_enrichment_owed explicit_open=0',
        'event=detail_enrichment_owed explicit_open=0',
        'event=detail_enrichment_owed explicit_open=1',
    ]
    for _ in range(enrichment_owed_log.LIMIT):
        note(False, now=120.0)
    assert len(_lines(caplog)) == enrichment_owed_log.LIMIT
    note(False, now=160.0)
    assert len(_lines(caplog)) == enrichment_owed_log.LIMIT + 1
    assert all(r.levelno == logging.WARNING for r in caplog.records if 'detail_enrichment_owed' in r.getMessage())
