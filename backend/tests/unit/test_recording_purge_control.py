"""The sweep cannot gain authority from the shared pause or a partial plan."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from google.api_core.exceptions import PreconditionFailed

from config import conversations_v3 as flags
from database import recording_purge_control as control, audio_purge, legal_holds
from database.recording_purge_proof import MAX_OBJECTS, Refused
from utils.conversations.v3 import purge_plan


def test_separate_emergency_kill(monkeypatch):
    monkeypatch.delenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', raising=False)
    key = 'CONVERSATIONS_V3_AUDIO_PURGE_CONTROLLED_RESUME'
    monkeypatch.delenv(key, raising=False)
    assert flags.released_audio_purge_paused()
    assert flags.controlled_recording_purge()
    monkeypatch.setenv(key, 'false')
    assert not flags.controlled_recording_purge() and flags.released_audio_purge_paused()


@pytest.mark.parametrize(
    'raw', [None, '', '{}', '[]', 'null', '["invalid"]', '[42]', '["gs://bucket/"]', '["users/a/conversations/b",null]']
)
def test_exclusions_fail_closed(tmp_path, raw, capsys):
    filename = tmp_path / 'deny'
    if raw is not None:
        filename.write_text(raw)
    with pytest.raises(Refused, match='exclusions'):
        purge_plan.exclusions(filename)
    assert capsys.readouterr() == ('', '')


def test_recording_collection_planning_budgets():
    manifest = Path(__file__).resolve().parents[3] / '.github' / 'firestore-collection-budgets.json'
    with manifest.open() as stream:
        budgets = {item['collection']: item for item in json.load(stream)['budgets']}
    total = 0
    for name, reads in (
        ('rollout_controls', MAX_OBJECTS + 80),
        ('recording_purge_receipts', 80),
        ('batch_pipeline_prod_intakes', 80 * 9 * 6),
        ('batch_pipeline_dev_intakes', 80 * 9 * 6),
    ):
        assert budgets[name]['reads_per_unit_budget'] == reads
        daily = budgets[name]['reads_per_day_budget']
        assert daily == reads * control.MAX_DAILY + 48000
        total += daily
    assert total < 10_000_000


def test_utc_allowances_cannot_refund_pilot():
    before = datetime(2030, 1, 1, 23, 59, tzinfo=timezone.utc)
    row = dict(mode='pilot', pilot=49, daily=4, half_hour=2, day=0, period=0, day_used=0, period_used=0)
    assert control.allowance(row, before) == 1
    row.update(pilot=50, day_used=4, period_used=2)
    assert control.allowance(row.copy(), before + timedelta(minutes=2)) == 0
    row['mode'] = 'daily'
    assert control.allowance(row, before) == 0
    assert control.allowance(row, before + timedelta(minutes=2)) == 2
    row.update(day_used=4)
    assert control.allowance(row, before + timedelta(minutes=32)) == 0


@pytest.mark.parametrize(
    'outcomes,stop',
    [
        ([1], False),
        ([1, 1], True),
        ([1] + [0] * 18, False),
        ([1] + [0] * 19, True),
        ([0] * 100 + [1, 0] * 4, False),
        ([0] * 100 + [1, 0] * 4 + [1], True),
    ],
)
def test_daily_window_survives_restart(outcomes, stop):
    row: dict = dict(epoch=1, stopped=False, mode='daily', window=[])
    for result in outcomes:
        control.outcome(row, bool(result))
        row = dict(row)
    assert row['stopped'] is stop and len(row['window']) <= 100


def test_conditional_delete_has_no_storage_retry(monkeypatch):
    calls = []
    blob = SimpleNamespace(
        name='chunks/a/b/file', bucket=SimpleNamespace(name='b'), generation=4, delete=lambda **kw: calls.append(kw)
    )
    item = dict(bucket='b', path=blob.name, generation=4, metageneration=7)
    monkeypatch.setattr(legal_holds, 'begin_controlled_erasure', lambda *a: None)
    monkeypatch.setattr(legal_holds, 'mark_remote_erasure', lambda *a, **kw: None)
    audio_purge.delete_controlled_generation(None, 'a', 'token', blob, item, lambda: None)
    assert len(calls) == 1 and calls[0]['if_generation_match'] == 4 and calls[0]['if_metageneration_match'] == 7
    assert calls[0]['retry'] is None


@pytest.mark.parametrize('field', ['generation', 'metageneration'])
def test_changed_version_rejects_conditional_mutation(monkeypatch, field):
    # Emulate the service checking the version after the last local fence.
    current = dict(generation=4, metageneration=7)

    def delete(**conditions):
        if any(conditions['if_' + k + '_match'] != v for k, v in current.items()):
            raise PreconditionFailed('changed')
        current.clear()

    blob = SimpleNamespace(name='chunks/a/b/file', bucket=SimpleNamespace(name='b'), generation=4, delete=delete)
    item = dict(bucket='b', path=blob.name, **current)
    monkeypatch.setattr(legal_holds, 'begin_controlled_erasure', lambda *a: None)
    monkeypatch.setattr(legal_holds, 'mark_remote_erasure', lambda *a, **kw: None)
    with pytest.raises(PreconditionFailed):
        audio_purge.delete_controlled_generation(None, 'a', 'token', blob, item, lambda: current.update({field: 8}))
    assert current[field] == 8
