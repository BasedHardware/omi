"""SCA-9435: a copy saved outside its recording's own times must belong to no other recording, kept or deleted."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from database import recording_time_owner as owner

T0 = 1_760_000_000.0
FILE = dict(capture_start=T0 + 600, sample_count=16000 * 60, sample_rate=16000)


def at(seconds):
    return datetime.fromtimestamp(T0 + seconds, timezone.utc)


def read_rows(monkeypatch, rows, uid):
    """Answer the module's two queries from a dict of Firestore rows. The emulator test runs the real queries."""

    def recordings(client, account, session_id, start, end, options):
        return [
            path[3]
            for path, row in rows.items()
            if path[:3] == ('users', account, 'conversations')
            and len(path) == 4
            and (row.get('external_data') or {}).get('recording_origin_id') == session_id
            and row.get('started_at')
            and row['started_at'] <= end
            and row['finished_at'] >= start
        ]

    def deletions(client, account, since, options):
        found = [row for path, row in rows.items() if path[:3] == ('users', account, 'deleted_conversations')]
        return [row for row in found if row.get('deleted_at') and row['deleted_at'] >= since]

    monkeypatch.setattr(owner, '_session_recordings', recordings)
    monkeypatch.setattr(owner, '_deletions', deletions)


def held(monkeypatch, *, recordings=(), deletions=()):
    monkeypatch.setattr(owner, '_session_recordings', lambda *_: list(recordings))
    monkeypatch.setattr(owner, '_deletions', lambda *_: list(deletions))
    view = SimpleNamespace(client=None, transaction=None, read_budget=SimpleNamespace(timeout=lambda most: most))
    return owner.held_by_another(view, 'user', 'mine', 'session', [FILE], since=T0)


def test_time_no_other_recording_holds_is_free(monkeypatch):
    assert not held(monkeypatch)
    assert not held(monkeypatch, recordings=['mine'])
    assert held(monkeypatch, recordings=['mine', 'neighbor'])


@pytest.mark.parametrize(
    'deletion, blocks',
    [
        (dict(started_at=at(300)), True),
        (dict(started_at=at(-60)), True),  # clocks may differ by five minutes
        (dict(started_at=at(-600)), False),  # it came before the earlier recording ended
        (dict(started_at=at(660 + 301)), False),  # it started after the file
        (dict(started_at=at(660 + 299)), True),
        (dict(created_at=at(660 + 3599)), True),  # an old record: creation may trail the start by up to an hour
        (dict(created_at=at(660 + 3601)), False),
        (dict(started_at=at(-9000), has_merged_sources=True), True),
        (dict(), True),
        (dict(started_at='yesterday'), True),
    ],
)
def test_a_deleted_recording_blocks_unless_its_record_rules_it_out(monkeypatch, deletion, blocks):
    assert held(monkeypatch, deletions=[deletion]) is blocks


def test_too_many_deletions_to_check_blocks(monkeypatch):
    harmless = dict(started_at=at(-600))
    assert not held(monkeypatch, deletions=[harmless] * owner.MAX_DELETIONS)
    assert held(monkeypatch, deletions=[harmless] * (owner.MAX_DELETIONS + 1))


def test_an_upload_spans_its_files():
    later = dict(FILE, capture_start=T0 + 900)
    assert owner.span([later, FILE]) == (T0 + 600, T0 + 960)
    assert timedelta(seconds=owner.span([FILE])[1] - T0) == timedelta(seconds=660)
