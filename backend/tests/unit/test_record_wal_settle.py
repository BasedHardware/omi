"""Phase 2 WAL handoff settlement: decoder-independent coverage, custody and capacity contracts."""

import io
import json
import math
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from config import batch_pipeline_record_wal_handoff as config
from database import record_wal_capacity as capacity
from database import record_wal_handoff as database
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from models.sync_job_status import SyncJobStatusResponse
from utils.batch_pipeline import record_wal_handoff as handoff
from utils.batch_pipeline import record_wal_settle as settle
from utils.batch_pipeline.intake import durable_status
from utils.other import storage

# The phase 1 synthetic world: exact originals, strict Firestore, local bucket.
from tests.unit.test_record_wal_handoff import NS, ROW_PATH, UID, world  # noqa: F401

RATE = 16000


def wav(samples):
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(RATE)
        stream.writeframes(np.asarray(samples, dtype='<i2').tobytes())
    return buffer.getvalue()


def tone(seconds, amplitude=8000.0, freq=220.0, phase=0.0):
    t = np.arange(int(seconds * RATE)) / RATE
    return amplitude * np.sin(2 * math.pi * freq * t + phase)


def silence(seconds):
    return np.zeros(int(seconds * RATE))


class Artifacts:
    def __init__(self, audio):
        self.audio, self.fetches = audio, []

    def fetch_audio(self, item):
        self.fetches.append(item.segment_id)
        return self.audio[item.segment_id]


def job(segment, capture_at, seconds):
    return {
        'segment_id': segment,
        'owner_id': UID,
        'capture_at': capture_at,
        'audio_uri': f'synthetic://{segment}',
        'duration_seconds': seconds,
        'priority': 1,
    }


def unit(samples, capture_at):
    return SimpleNamespace(wav=wav(samples), capture_at=capture_at, duration_seconds=len(samples) / RATE)


def test_same_speech_decoded_differently_and_slightly_offset_is_covered():
    # The record heard the same tone at a different gain and phase, 120 ms late:
    # a byte comparison fails, the envelope check does not.
    phone = np.concatenate([silence(0.5), tone(2.0), silence(0.5)])
    record = np.concatenate([silence(0.62), tone(2.0, amplitude=5000.0, phase=1.0), silence(0.38)])
    artifacts = Artifacts({'r1': wav(record)})
    outcome, speech = settle.envelope_coverage([unit(phone, 1000.0)], [job('r1', 1000.0, 3.0)], artifacts)
    assert outcome == settle.COVERED
    assert speech == pytest.approx(2.0, abs=0.2)


def test_speech_where_the_record_has_no_unit_stays_held():
    phone = np.concatenate([tone(1.0), silence(1.0), tone(1.0)])
    artifacts = Artifacts({'r1': wav(tone(1.0))})
    outcome, _ = settle.envelope_coverage([unit(phone, 1000.0)], [job('r1', 1000.0, 1.0)], artifacts)
    assert outcome == settle.OUTSIDE


def test_speech_the_record_only_heard_as_silence_stays_held():
    phone = tone(2.0)
    artifacts = Artifacts({'r1': wav(np.concatenate([tone(1.0), silence(1.0)]))})
    outcome, _ = settle.envelope_coverage([unit(phone, 1000.0)], [job('r1', 1000.0, 2.0)], artifacts)
    assert outcome == settle.QUIET


def test_isolated_record_clicks_near_each_speech_window_do_not_cover_it():
    # Review F2: the record missed the speech but has a 10 ms click every 100 ms.
    phone = tone(2.0)
    record = silence(2.0)
    for start in range(0, len(record), 1600):
        record[start : start + 160] = 20000.0
    artifacts = Artifacts({'r1': wav(record)})
    outcome, _ = settle.envelope_coverage([unit(phone, 1000.0)], [job('r1', 1000.0, 2.0)], artifacts)
    assert outcome == settle.QUIET


def test_quiet_phone_audio_needs_no_record_audio():
    artifacts = Artifacts({})
    outcome, speech = settle.envelope_coverage([unit(silence(3.0) + 3.0, 1000.0)], [job('r1', 0.0, 1.0)], artifacts)
    assert (outcome, speech) == (settle.COVERED, 0.0)
    assert artifacts.fetches == []  # nothing loud to check, nothing fetched


def test_no_record_units_never_settle_speech():
    outcome, _ = settle.envelope_coverage([unit(tone(1.0), 1000.0)], [], Artifacts({}))
    assert outcome == settle.NO_RECORD


def test_each_record_unit_is_fetched_once_across_windows_and_units():
    record = {'r1': wav(tone(2.0)), 'r2': wav(tone(2.0))}
    artifacts = Artifacts(record)
    units = [unit(tone(2.0), 1000.0), unit(tone(2.0), 1002.0)]
    outcome, _ = settle.envelope_coverage(units, [job('r1', 1000.0, 2.0), job('r2', 1002.0, 2.0)], artifacts)
    assert outcome == settle.COVERED
    assert sorted(artifacts.fetches) == ['r1', 'r2']


def test_settlement_is_on_by_default_and_has_a_kill_switch(monkeypatch):
    monkeypatch.delenv('RECORD_WAL_HANDOFF_ENABLED', raising=False)
    monkeypatch.delenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', raising=False)
    assert config.handoff_enabled() is True and config.settle_enabled() is True
    for off in ('false', '0', 'off', 'no', ' OFF '):
        monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', off)
        monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', off)
        assert config.handoff_enabled() is False and config.settle_enabled() is False
    # ops_kill: an unrecognised value keeps the default (on).
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'garbled')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'garbled')
    assert config.handoff_enabled() is True and config.settle_enabled() is True


# --- integration with phase 1 custody -------------------------------------------------------


def _with_record_units(world):
    from config.record_audio import record_identity

    intake = 'bp_' + record_identity(UID, ROW_PATH[-1])[0]
    world.client.rows[(f'{NS}_intakes', intake)] = {'segment_ids': ['segment']}
    world.client.rows[(f'{NS}_jobs', 'segment')] = {**job('segment', 1700000000.0, 60.0), 'state': 'committed'}


@pytest.fixture
def covered(world, monkeypatch):  # noqa: F811
    _with_record_units(world)
    outcome = {'value': (settle.COVERED, 4.0)}
    check = AsyncMock(side_effect=lambda *args: outcome['value'])
    monkeypatch.setattr(handoff, 'coverage', check)
    world.outcome, world.check = outcome, check
    return world


async def test_covered_upload_settles_releases_capacity_and_polls_completed(covered):
    response = await covered.upload()
    assert response.status_code == 200
    assert json.loads(response.body)['outcome'] == 'success'
    bundle = next(iter(covered.rows('wal_handoffs').values()))
    assert bundle['state'] == 'accepted' and bundle['settlement'] == handoff.SETTLEMENT_METHOD
    # The exact originals stay retained; only their pending accounting ends.
    assert len(covered.bucket.rows) == len(covered.rows('wal_files')) == 2
    for row in covered.rows('wal_files').values():
        assert row['obligation']['state'] == 'settled'
        assert 'wal_pending_since' not in row and 'outbox' not in row and 'quota_bytes' not in row
    assert capacity.sample(covered.client) == {'bytes': 0, 'files': 0}
    status = durable_status(covered.store, UID, bundle['job_id'])
    SyncJobStatusResponse(**status)
    assert status['status'] == 'completed' and status['reason_code'] == database.SETTLED_REASON
    # A lost response replays as the same release, with no second check.
    covered.check.reset_mock()
    assert (await covered.upload()).status_code == 200


async def test_uncovered_upload_for_a_closed_record_is_held_like_phase_1(covered):
    covered.outcome['value'] = (settle.OUTSIDE, 0.0)
    response = await covered.upload()
    assert response.status_code == 202
    assert json.loads(response.body)['status'] == 'processing'
    assert all(row['state'] == 'pending' for row in covered.rows('wal_obligations').values())
    assert capacity.sample(covered.client)['files'] == 2


async def test_uncovered_upload_for_an_open_record_keeps_phone_custody_without_holding(covered, monkeypatch):
    from utils.batch_pipeline import live_upload

    covered.client.rows[ROW_PATH] = {**covered.client.rows[ROW_PATH], 'record_audio_closed': False}
    covered.outcome['value'] = (settle.QUIET, 0.0)
    monkeypatch.setattr(handoff, 'handoff', AsyncMock(side_effect=AssertionError('held an open record')))
    monkeypatch.setattr(live_upload, '_covered', lambda *args: False)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    from utils.batch_pipeline import record_lease_append

    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'rearm_partial', AsyncMock())
    response = await covered.upload()
    assert response.status_code == 503
    assert not covered.rows('wal_handoffs') and not covered.bucket.rows


async def test_covered_upload_for_an_open_record_never_settles(covered, monkeypatch):
    # Review F1: an open record's units can trail or still fail, so even a
    # covered answer keeps phone custody until the record closes.
    from utils.batch_pipeline import live_upload, record_lease_append

    covered.client.rows[ROW_PATH] = {**covered.client.rows[ROW_PATH], 'record_audio_closed': False}
    monkeypatch.setattr(handoff, 'handoff', AsyncMock(side_effect=AssertionError('held an open record')))
    monkeypatch.setattr(live_upload, '_covered', lambda *args: False)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'rearm_partial', AsyncMock())
    response = await covered.upload()
    assert response.status_code == 503
    covered.check.assert_not_awaited()
    assert not covered.rows('wal_handoffs') and not covered.bucket.rows


async def test_closed_record_with_an_uncommitted_unit_keeps_phone_custody_then_settles(covered, monkeypatch):
    # Review F1/F5: a closed record's unit can still fail until it commits, and a
    # held receipt is only polled. Keep the retry answer; the retry settles.
    from utils.batch_pipeline import live_upload, record_lease_append

    covered.client.rows[(f'{NS}_jobs', 'segment')]['state'] = 'queued'
    real_handoff = handoff.handoff
    monkeypatch.setattr(handoff, 'handoff', AsyncMock(side_effect=AssertionError('held before commit')))
    monkeypatch.setattr(live_upload, '_covered', lambda *args: False)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'rearm_partial', AsyncMock())
    assert (await covered.upload()).status_code == 503
    covered.check.assert_not_awaited()
    assert not covered.rows('wal_handoffs') and not covered.bucket.rows
    covered.client.rows[(f'{NS}_jobs', 'segment')]['state'] = 'committed'
    monkeypatch.setattr(handoff, 'handoff', real_handoff)
    assert (await covered.upload()).status_code == 200
    assert capacity.sample(covered.client) == {'bytes': 0, 'files': 0}


async def test_record_with_a_prior_handoff_and_an_uncommitted_unit_answers_retry_then_settles(covered, monkeypatch):
    # Review F5 re-check: with a prior handoff the legacy path must not run, and a
    # new hold would only be polled; answer the retry wait so a later upload settles.
    covered.client.rows[ROW_PATH] = {**covered.client.rows[ROW_PATH], 'record_wal_handoff_present': True}
    covered.client.rows[(f'{NS}_jobs', 'segment')]['state'] = 'leased'
    real_handoff = handoff.handoff
    monkeypatch.setattr(handoff, 'handoff', AsyncMock(side_effect=AssertionError('held before commit')))
    response = await covered.upload()
    assert response.status_code == 503
    assert json.loads(response.body)['code'] == 'record_capture_pending'
    covered.check.assert_not_awaited()
    covered.client.rows[(f'{NS}_jobs', 'segment')]['state'] = 'committed'
    monkeypatch.setattr(handoff, 'handoff', real_handoff)
    assert (await covered.upload()).status_code == 200


def test_a_partially_covered_bundle_is_not_covered():
    # Design review: one heard unit cannot release a bundle whose other unit the record missed.
    artifacts = Artifacts({'r1': wav(tone(2.0))})
    units = [unit(tone(2.0), 1000.0), unit(tone(2.0), 1010.0)]
    outcome, _ = settle.envelope_coverage(units, [job('r1', 1000.0, 2.0)], artifacts)
    assert outcome == settle.OUTSIDE


def test_envelope_never_stands_in_for_a_source_position_proof():
    from utils.batch_pipeline.live_upload import _envelope_settlement_allowed

    class Measured(dict):
        measured: dict = {}

    unpositioned = Measured()
    assert _envelope_settlement_allowed(False, 'settle', unpositioned)
    # An active position cohort: only the position proof may release the copy.
    assert not _envelope_settlement_allowed(True, 'settle', unpositioned)
    measured = Measured()
    measured.measured = {('drain', 'matched'): 3.0, ('drain', 'unknown'): 1.0}
    assert _envelope_settlement_allowed(True, 'measure', measured)
    measured.measured = {('drain', 'matched'): 3.0, ('drain', 'conflict'): 0.02}
    assert not _envelope_settlement_allowed(True, 'measure', measured)


async def test_failed_position_proof_keeps_phone_custody_without_an_envelope_check(covered, monkeypatch):
    from utils.batch_pipeline import live_upload, record_lease_append

    monkeypatch.setattr(live_upload, '_envelope_settlement_allowed', lambda *args: False)
    monkeypatch.setattr(handoff, 'handoff', AsyncMock(side_effect=AssertionError('held a failed proof')))
    monkeypatch.setattr(live_upload, '_covered', lambda *args: False)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'rearm_partial', AsyncMock())
    response = await covered.upload()
    assert response.status_code == 503
    covered.check.assert_not_awaited()
    assert not covered.rows('wal_handoffs') and not covered.bucket.rows


async def test_settlement_kill_switch_restores_phase_1(covered, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'false')
    response = await covered.upload()
    assert response.status_code == 202
    covered.check.assert_not_awaited()
    assert capacity.sample(covered.client)['files'] == 2


async def test_privacy_change_before_settlement_keeps_files_held(covered, monkeypatch):
    real = database.settle

    def blocked(*args, **kwargs):
        raise BatchPrivacyBlocked('synthetic generation change')

    monkeypatch.setattr(database, 'settle', blocked)
    response = await covered.upload()
    assert response.status_code == 202
    assert all(row['state'] == 'pending' for row in covered.rows('wal_obligations').values())
    monkeypatch.setattr(database, 'settle', real)


async def test_settle_is_idempotent_and_later_erasure_releases_nothing_twice(covered):
    assert (await covered.upload()).status_code == 200
    bundle = next(iter(covered.rows('wal_handoffs').values()))
    again = database.settle(covered.client, NS, UID, bundle['job_id'], 'other')
    assert again['settlement'] == handoff.SETTLEMENT_METHOD
    file_id = next(iter(covered.rows('wal_files')))
    reference = covered.client.collection(NS + '_intakes').document(file_id)
    storage.delete_record_wal_original(UID, covered.rows('wal_files')[file_id]['receipt'])
    capacity.erase_file(covered.client, reference, UID)
    assert capacity.sample(covered.client) == {'bytes': 0, 'files': 0}
    assert len(covered.rows('wal_files')) == 1


async def test_settle_refuses_another_owner_and_unaccepted_bundles(covered):
    covered.outcome['value'] = (settle.OUTSIDE, 0.0)
    assert (await covered.upload()).status_code == 202
    bundle = next(iter(covered.rows('wal_handoffs').values()))
    with pytest.raises(database.HandoffConflict):
        database.settle(covered.client, NS, 'someone-else', bundle['job_id'], 'x')
    with pytest.raises(database.HandoffConflict):
        database.settle(covered.client, NS, UID, database.JOB_PREFIX + 'missing', 'x')
