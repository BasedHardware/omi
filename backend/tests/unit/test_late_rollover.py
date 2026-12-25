"""Late audio of a recording that silence has split, through the upload route and the real Go admission.

Faked: the Go service (its log of pieces and receipts), the storage bucket, the clock and the speech detector.
"""

import base64
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import wave

import numpy as np
from google.api_core.exceptions import NotFound, ServiceUnavailable
import pytest
import yaml

from config import reliability_experiments
from database import audio_purge, late_rollover_reads, sync_record_wait_cache
from database.batch_engine_pin import EnginePin
from database.missing_target_placement_reads import ROW_FIELDS
from routers import sync as router
from tests.unit import test_record_wal_handoff as storage_fake
from tests.unit.test_record_wal_handoff import NS, UID, world  # noqa: F401
from tests.unit.test_record_wal_packet_diff import _stage_record_job
from tests.unit.test_record_wal_rollover import (
    CID,
    INTAKE,
    ORIGIN,
    OWNER,
    UNIT,
    client,  # noqa: F401
    rollover,  # noqa: F401
)
from tests.unit.test_record_wal_settle import RATE, voice
from tests.unit.test_refused_speech import give_units_sound, ledger_path, packed
from utils.batch_pipeline import (
    go_session,
    go_session_intake,
    intake,
    late_rollover,
    live_upload,
    recording_coverage,
    refused_speech,
)
from utils.batch_pipeline.artifacts import InvalidRetainedManifest
from utils.conversations.v3 import triggers
from utils.other import storage
from utils.sync.capture_manifest import issue_capture_manifest

PHONE = 'ios_12345678'
DAY = 86400
ROWS = ('users', UID, 'conversations')
TARGET, FIRST = (*ROWS, CID), (*ROWS, ORIGIN)


def at(value):
    return datetime.fromtimestamp(value, timezone.utc)


def pcm16(samples):
    pcm = np.asarray(samples, dtype='<i2').tobytes()
    return pcm + bytes(-len(pcm) % 320)


class Go:
    """The Go service's own log: what it was sent, and what it says about it."""

    def __init__(self, rows):
        self.rows, self.pieces, self.receipts, self.sent, self.asked = rows, [], {}, [], []
        self.down = False

    def __call__(self, method, path, uid, payload=None, **options):
        assert uid == UID
        body = json.loads(payload)
        if path == '/internal/batch/session-receipt':
            return {'version': 1, **body, 'receipt': self.receipts.get(body['content_id'])}
        if path == go_session.PIECES_PATH:
            self.asked.append(body)
            return None if self.down else {'version': 1, 'pieces': self.answer(body)}
        assert path == go_session.ADMISSION_PATH
        return self.admit(body, options)

    def answer(self, body):
        near = [p for p in self.pieces if p['device'] in (body['client_device_id'], '')]
        return [
            {
                'key': p['key'],
                'start': p['start'],
                'end': p['end'],
                'state': p['state'] if p['conversation'] in (body['conversation_id'], '') else 'unknown',
            }
            for p in near
            if p['start'] < body['end'] and p['end'] > body['start']
        ]

    def admit(self, body, options):
        chunks = []
        for chunk in body['chunks']:
            raw = base64.b64decode(chunk['wav'])
            with wave.open(io.BytesIO(raw)) as audio:
                pcm = audio.readframes(audio.getnframes())
            key = go_session.chunk_key(UID.encode(), raw, chunk['capture_at'])
            chunks.append(SimpleNamespace(key=key, at=chunk['capture_at'], pcm=pcm, meta=chunk['meta']))
        capture = json.loads(options.get('capture') or b'{}')
        self.sent.append(SimpleNamespace(chunks=chunks, grant=options.get('grant'), capture=capture, body=body))
        conversation = 'bss_' + chunks[0].key
        for chunk in chunks:
            end = chunk.at + len(chunk.pcm) / 2 / RATE
            self.pieces.append(
                dict(key=chunk.key, start=chunk.at, end=end, state='working', device=PHONE, conversation=conversation)
            )
        handle = go_session.upload_handle(body['chunk_keys'])
        self.receipts[body['content_id']] = dict(
            job_id=handle, status='processing', total_files=1, total_segments=1, poll_after_ms=1000, lane='fresh'
        )
        return {'version': 1, 'disposition': 'accepted', 'upload_id': handle}

    def hear(self, state='text'):
        """Go has listened to everything it was sent, and has made its conversation."""
        for piece in self.pieces:
            piece['state'] = state
            self.rows[(*ROWS, piece['conversation'])] = dict(
                id=piece['conversation'],
                sync_batch_session_id=piece['conversation'],
                source='omi',
                client_device_id=PHONE,
                private_cloud_sync_enabled=True,
                recording=True,
                status='completed',
                created_at=at(piece['start']),
                started_at=at(piece['start']),
                finished_at=at(piece['end']),
            )


@pytest.fixture
def late(rollover, client, world, monkeypatch, tmp_path):  # noqa: F811
    case = SimpleNamespace(
        rows=world.client.rows, on=True, v3=True, minutes=True, claims=set(), start=0, manifest=False
    )
    case.go = go = Go(case.rows)
    case.bucket, case.live, case.accounts, case.tmp = world.bucket, [], {}, tmp_path
    give_units_sound(case, monkeypatch)

    async def pin(*args, **kwargs):
        return EnginePin('to_go', 3)

    monkeypatch.setattr(go_session, '_call', go)
    for module in (router, intake, go_session_intake):
        monkeypatch.setattr(module, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda *a, **kw: True)
    monkeypatch.setattr(go_session_intake, 'admission_pin', pin)
    monkeypatch.setattr(go_session_intake, 'record_upload_pin', pin)
    monkeypatch.setattr(go_session_intake, 'external_record_enabled', lambda *a, **kw: True)
    monkeypatch.setattr(go_session_intake, 'record_wal_enabled', lambda *a, **kw: False)
    monkeypatch.setattr(triggers, 'admits_new', lambda *a, **kw: case.v3)
    monkeypatch.setattr(refused_speech, 'launch', lambda **kw: None)
    case.branches, conflict = [], live_upload._custody_conflict

    def refuse(branch):
        case.branches.append(branch)
        return conflict(branch)

    monkeypatch.setattr(live_upload, '_custody_conflict', refuse)
    monkeypatch.setenv('RECORD_WAL_DEVICE_SHADOW_ENABLED', 'false')
    monkeypatch.setenv('SYNC_BACKFILL_MAX_AGE_SECONDS', str(60 * DAY))  # as in deploy/runtime_env/prod.overlay.yaml
    case.rows[OWNER] = dict(batch_engine='to_go', batch_engine_epoch=3)

    ordinary = reliability_experiments.enabled
    monkeypatch.setattr(
        reliability_experiments,
        'enabled',
        lambda key, uid: case.on if key == 'late_rollover_upload' else ordinary(key, uid),
    )

    def allowance(*args, **kwargs):
        return SimpleNamespace(
            managed=case.minutes,
            reason='paid' if case.minutes else 'plan_allowance_exhausted',
            remaining_seconds=None,
            go_published_seconds=0,
        )

    monkeypatch.setattr(router, 'has_transcription_credits', lambda *a, **kw: case.minutes)
    monkeypatch.setattr(router, 'resolve_transcription_allowance', allowance)

    def owned(table):
        return [dict(row, id=path[-1]) for path, row in case.rows.items() if path[:-1] == ('users', UID, table)]

    def touching(store, uid, start, end):
        rows = [r for r in owned('conversations') if r['finished_at'] >= start and r['started_at'] <= end]
        return [{key: row[key] for key in (*ROW_FIELDS, 'id') if key in row} for row in rows]

    monkeypatch.setattr(late_rollover, 'rows_touching', touching)
    monkeypatch.setattr(
        late_rollover,
        'deletions_since',
        lambda store, uid, since: [r for r in owned('deleted_conversations') if r['deleted_at'] >= since],
    )

    def claim(file_ids):
        new = not case.claims & set(file_ids)
        case.claims.update(file_ids)
        return new

    def loud(pcm):
        samples = np.frombuffer(pcm, dtype='<i2')
        found = len(samples) and np.abs(samples.astype(int)).max() > 500
        return [{'start': 0.0, 'end': len(samples) / RATE}] if found else []

    def claim_account(uid):
        return None if uid in case.accounts else case.accounts.setdefault(uid, 'token')

    def release_account(uid, token):
        assert case.accounts.pop(uid) == token

    monkeypatch.setattr(late_rollover, 'claim_late_rollover_files', claim)
    monkeypatch.setattr(late_rollover, 'claim_late_rollover_account', claim_account)
    monkeypatch.setattr(late_rollover, 'release_late_rollover_account', release_account)
    monkeypatch.setattr(late_rollover, 'offline_pcm_speech_segments', loud)

    account = lambda uid: case.rows[('users', UID)].get('private_cloud_sync_enabled') is True  # noqa: E731
    monkeypatch.setattr(storage.users_db, 'get_user_private_cloud_sync_enabled', account)
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: 'standard')
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: False)

    def patch(blob, **kwargs):
        blob.bucket.rows[blob.name]['metadata'] = deepcopy(blob.metadata)

    def list_blobs(prefix, **kwargs):
        assert prefix.startswith(f'raw-live/{UID}/')
        found = [piece for piece in case.live if piece.name.startswith(prefix)]
        return iter(found)

    monkeypatch.setattr(storage_fake.Blob, 'patch', patch, raising=False)
    case.bucket.list_blobs = list_blobs

    def place(age, *, unit=(0.0, 4.0), ended=None):
        """A split recording ``age`` seconds old. Its later part has one finished unit, in seconds from the file."""
        case.start = start = int(time() - age)
        for path, sid, begin, end in (
            (FIRST, ORIGIN, start - 3000, start - 1500),
            (TARGET, 'second', start + min(unit[0], 0), start + (unit[1] if ended is None else ended)),
        ):
            case.rows[path].update(
                client_device_id=PHONE,
                recording=True,
                created_at=at(begin),
                started_at=at(begin),
                finished_at=at(end),
                external_data=dict(recording_origin_id=ORIGIN, recording_session_id=sid),
            )
        case.rows[UNIT].update(capture_at=start + unit[0], duration_seconds=unit[1] - unit[0], state='committed')

    def post(*audio, skew=0.0, sid=ORIGIN, device='12345678', platform='ios', name='audio_omi_pcm16_16000_1_fs160'):
        """One upload. ``audio`` is ``(seconds after the start, samples)`` for each file."""
        case.files = []
        for offset, samples in audio or [(0, voice(30, seed=3))]:
            case.files.append((f'{name}_{case.start + offset}.bin', packed(np.frombuffer(pcm16(samples), '<i2'))))
        arrival = time()
        monkeypatch.setattr(router, 'started_at', MagicMock(get=lambda: arrival))
        return client.post(
            '/v2/sync-local-files',
            params=dict(conversation_id=CID, recording_session_id=sid),
            headers={
                **({} if skew is None else {'X-Request-Start-Time': str(arrival + skew)}),
                'X-App-Platform': platform,
                'X-Device-Id-Hash': device,
                **(manifest(case.files) if case.manifest else {}),
            },
            files=[('files', (name, body, 'application/octet-stream')) for name, body in case.files],
        )

    def manifest(files):
        claims = [dict(name=name, sha256=hashlib.sha256(body).hexdigest()) for name, body in files]
        return {'X-Omi-Sync-Capture-Manifest': issue_capture_manifest(UID, PHONE, CID, claims)}

    def provenance(*args, snapshot_out, **kwargs):
        snapshot_out.update(case.rows[TARGET])
        return True

    monkeypatch.setattr(router, '_capture_matches_server_conversation', provenance)

    def outcome():
        found = {
            sample.labels['outcome']: sample.value - case.before.get(sample.labels['outcome'], 0)
            for sample in next(iter(late_rollover.uploads.collect())).samples
            if sample.name.endswith('_total')
        }
        case.before = {key: value + case.before.get(key, 0) for key, value in found.items()}
        return [key for key, value in found.items() for _ in range(int(value))]

    def kinds():
        return {
            sample.labels['kind']: sample.value
            for sample in next(iter(late_rollover.seconds.collect())).samples
            if sample.name.endswith('_total')
        }

    def send(*audio, **kwargs):
        before = kinds()
        case.response = post(*audio, **kwargs)
        added = {kind: round(value - before[kind], 2) for kind, value in kinds().items()}
        case.seconds = {kind: value for kind, value in added.items() if value}
        found = outcome()
        assert len(found) == 1, found
        # Whatever the answer is, nothing blocks the next upload.
        assert not case.accounts and late_rollover._slots._value == 2
        return found[0]

    case.before = {}
    outcome()
    case.place, case.post, case.send, case.outcome = place, post, send, outcome
    case.originals = lambda: {
        path: row for path, row in case.bucket.rows.items() if path.startswith(('raw-sync/', 'raw-mobile-batch/'))
    }
    place(7200)
    return case


def refused(case, outcome, *audio, **kwargs):
    """Today's answer, byte for byte, with nothing sent to Go."""
    sent = len(case.go.sent)
    case.branches.clear()
    assert case.send(*audio, **kwargs) == outcome
    assert case.branches == [live_upload._ConflictBranch.SESSION_MISMATCH]
    assert case.response.status_code == 409
    assert case.response.json() == {
        'code': 'record_capture_conflict',
        'detail': 'Retain local audio',
        'retryable': False,
    }
    assert len(case.go.sent) == sent


def stored(case):
    """Every file of the last upload is stored exactly as it arrived."""
    originals = case.originals()
    for name, body in case.files:
        (path,) = [path for path in originals if f'/{name}/' in path]
        assert originals[path]['raw'] == body
    return originals


@pytest.mark.parametrize('manifest', [False, True])
def test_only_the_missing_part_is_sent_at_its_own_time(late, manifest):
    late.manifest = manifest  # with it the route knows the recording at once, without it only at admission
    late.rows[('legal_holds', UID)] = {'status': 'active'}  # a hold stops deletion, never an upload
    target, unit = deepcopy(late.rows[TARGET]), deepcopy(late.rows[UNIT])
    assert late.send() == 'sent'
    assert late.response.status_code == 202
    (upload,) = late.go.sent
    (chunk,) = upload.chunks
    assert chunk.at == late.start + 4
    assert chunk.pcm == pcm16(voice(30, seed=3))[4 * RATE * 2 :]
    # A conversation of its own, under the ordinary allowance claim.
    assert chunk.meta['conversation_id'] == '' and chunk.meta['client_device_id'] == PHONE
    assert upload.grant[0] == 'funded' and upload.capture['v3'] is True
    assert late.seconds == {'covered': 4.0, 'sent': 26.0}
    assert late.rows[TARGET] == target and late.rows[UNIT] == unit
    # Deleting either conversation must erase the file, or the one that follows if the new one closes in between.
    (original,) = stored(late).values()
    own = 'bss_' + chunk.key
    assert json.loads(original['metadata']['conversation_ids']) == sorted([CID, own, go_session.successor_id(own)])


@pytest.mark.parametrize('manifest', [False, True])
def test_a_switched_off_account_gets_the_same_answer_with_no_added_read(late, monkeypatch, manifest):
    late.manifest = manifest
    unwanted = MagicMock(side_effect=AssertionError('work for a switched-off account'))
    for name in (
        'compare',
        'claim_late_rollover_account',
        'claim_late_rollover_files',
        'archive_upload_originals',
        '_decode',
        'phone_clock_ahead',
    ):
        monkeypatch.setattr(late_rollover, name, unwanted)
    late.on = False
    off = late.post()

    async def before(**kwargs):
        return None

    monkeypatch.setattr(late_rollover, 'accept', before)
    today = late.post()
    assert (off.status_code, off.content, dict(off.headers)) == (409, today.content, dict(today.headers))
    assert not late.go.asked and not late.go.sent and not late.originals() and not late.outcome()


def test_a_python_account_is_not_touched(late, monkeypatch):
    async def pin(*args, **kwargs):
        return EnginePin('to_python', 4)

    monkeypatch.setattr(go_session_intake, 'admission_pin', pin)
    monkeypatch.setattr(go_session_intake, 'record_upload_pin', pin)
    late.post()
    assert not late.go.sent and not late.outcome()


@pytest.mark.parametrize(
    'unit, samples, outcome, seconds',
    [
        ((-5.0, 40.0), voice(30, seed=3), 'covered', {'covered': 30.0}),
        # At most ten seconds, and no more than what is there.
        ((0.0, 24.0), voice(30, seed=3), 'leftover', {'covered': 24.0, 'leftover': 6.0}),
        ((0.0, 4.0), np.zeros(30 * RATE), 'silent', {'covered': 4.0, 'silent': 26.0}),
    ],
)
def test_nothing_worth_transcribing_is_stored_and_answered(late, unit, samples, outcome, seconds):
    late.place(7200, unit=unit)
    assert late.send((0, samples)) == outcome
    assert late.response.status_code == 200 and late.response.json()['outcome'] == 'success'
    # No admission: no card, no notes call and no minutes.
    assert not late.go.sent
    assert late.seconds == seconds
    stored(late)


def test_a_file_the_server_has_nothing_of_is_sent_whole(late):
    late.place(7200, unit=(-300.0, -290.0))
    assert late.send() == 'sent'
    assert late.seconds == {'sent': 30.0}
    assert late.go.sent[0].chunks[0].at == late.start


def test_more_missing_than_there_is_sent_even_when_short(late):
    late.place(7200, unit=(0.0, 2.0))
    assert late.send((0, voice(8, seed=3))) == 'sent'
    assert late.seconds == {'covered': 2.0, 'sent': 6.0}


def another(case, **changes):
    """A second conversation of the person, recorded at the same time, with a finished unit for all of it."""
    row = dict(case.rows[TARGET], id='other', external_data=dict(recording_origin_id='another recording'))
    row.update(started_at=at(case.start), finished_at=at(case.start + 40), **changes)
    case.rows[(*ROWS, 'other')] = row
    content, segment = late_rollover.record_identity(UID, 'other')
    case.rows[(NS + '_intakes', 'bp_' + content)] = dict(segment_ids=[segment])
    case.rows[(NS + '_jobs', segment)] = dict(
        case.rows[UNIT],
        segment_id=segment,
        audio_uri='gs://another',
        capture_at=float(case.start),
        duration_seconds=40.0,
        state='committed',
    )


def test_another_conversation_of_the_same_iphone_counts(late):
    another(late)
    assert late.send() == 'covered'


def test_another_phone_neither_covers_nor_doubles(late):
    another(late, client_device_id='ios_87654321')
    refused(late, 'other_conversation')


def test_an_android_id_proves_nothing_about_another_conversation(late):
    another(late, client_device_id='android_12345678')
    late.rows[TARGET]['client_device_id'] = 'android_12345678'
    refused(late, 'other_conversation', platform='android')


@pytest.mark.parametrize(
    'path, change, outcome',
    [
        (TARGET, {'is_locked': True}, 'restricted'),
        (TARGET, {'discarded': True}, 'restricted'),
        (TARGET, {'sync_merged_from': ['x']}, 'restricted'),
        (TARGET, {'smart_merge': {'role': 'source'}}, 'restricted'),
        (TARGET, {'record_audio_removal_pending': True}, 'restricted'),
        (TARGET, {'v3_audio_erased': True}, 'restricted'),
        (TARGET, {'deleted_spans': [{'start': 0, 'end': 1}]}, 'deleted'),
        (TARGET, {'record_audio_closed': False}, 'not_this_recording'),
        (TARGET, {'external_data': {'recording_origin_id': 'another recording'}}, 'not_this_recording'),
        (UNIT, {'state': 'claimed'}, 'unfinished'),
        (UNIT, {'state': 'failed'}, 'unfinished'),
        # Finished, but its words never reached the conversation.
        (UNIT, {'recovery_state': 'held'}, 'unfinished'),
        (UNIT, {'recovery_state': 'failed_held'}, 'unfinished'),
        (UNIT, {'live_receipt_overlap_samples': [0, 16000]}, 'unit_holes'),
        (INTAKE, {'segment_ids': []}, 'no_units'),  # 45 days after the recording its units expire
        ((*ROWS[:2], 'deleted_conversations', 'gone'), {'deleted_at': True, 'started_at': True}, 'deleted'),
        ((*ROWS[:2], 'deleted_conversations', 'gone'), {'deleted_at': True, 'created_at': True}, 'deleted'),
        # What went into a merged conversation may have been recorded at any time.
        (
            (*ROWS[:2], 'deleted_conversations', 'gone'),
            {'deleted_at': True, 'started_at': 9 * DAY, 'has_merged_sources': True},
            'deleted',
        ),
    ],
)
def test_every_doubt_about_the_recording_keeps_the_refusal(late, path, change, outcome):
    if 'deleted_conversations' in path:
        times = {'deleted_at': 60, 'started_at': 5, 'created_at': 5}
        times.update({key: value for key, value in change.items() if value is not True})
        change = {key: at(late.start + times[key]) if key in times and key.endswith('_at') else True for key in change}
    late.rows.setdefault(path, {}).update(change)
    refused(late, outcome)
    assert not late.originals()


@pytest.mark.parametrize(
    'path, change',
    [
        (TARGET, {'deleted': True}),
        (TARGET, {'sync_merged_into': 'x'}),
        (TARGET, {'client_device_id': 'ios_87654321'}),
        (('users', UID), {'private_cloud_sync_enabled': False}),
        (TARGET, {'private_cloud_sync_enabled': False}),
    ],
)
def test_other_owners_and_removed_recordings_stay_out(late, path, change):
    late.rows[path].update(change)
    response = late.post()
    assert response.status_code >= 400
    assert not late.go.sent and not late.originals()


def test_without_minutes_the_audio_waits_in_go(late):
    late.minutes = False
    assert late.send() == 'sent'
    (upload,) = late.go.sent
    assert upload.grant[0] == 0 and upload.chunks[0].meta['is_locked'] is True


def test_the_same_upload_twice_is_sent_once(late):
    assert late.send() == 'sent'
    first = late.response.json()
    assert late.send() == 'repeated'
    assert late.response.status_code == 202 and late.response.json()['job_id'] == first['job_id']
    assert len(late.go.sent) == 1


def test_the_same_audio_in_another_bundle_is_not_sent_again(late):
    parts = [(0, voice(12, seed=3)), (12, voice(12, seed=4))]
    late.place(7200, unit=(-300.0, -290.0))
    assert late.send(*parts) == 'sent'
    late.claims.clear()
    refused(late, 'go_unfinished', parts[1])  # Go has not listened yet, so nothing is known
    late.claims.clear()
    late.go.hear()
    assert late.send(parts[1]) == 'covered'
    late.claims.clear()
    # Only what comes after it is new.
    assert late.send(parts[1], (24, voice(12, seed=5))) == 'sent'
    assert late.go.sent[-1].chunks[0].at == late.start + 24
    assert len(late.go.sent) == 2


@pytest.mark.parametrize('state', ['failed', 'unknown'])
def test_audio_go_could_not_hear_is_not_called_there(late, state):
    late.send()
    late.claims.clear()
    late.go.hear(state)
    refused(late, 'go_unfinished', (10, voice(15, seed=3)))


def test_two_requests_at_once_do_not_both_send(late):
    late.claims.update(late_rollover.compute_sync_content_ids(UID, [])[1])
    late.send()
    late.go.receipts.clear()  # the second request looked before the first one was accepted
    late.go.pieces.clear()
    refused(late, 'busy')


def test_an_unreachable_go_service_keeps_the_refusal(late):
    late.go.down = True
    refused(late, 'go_unavailable')


@pytest.mark.parametrize(
    'change, outcome',
    [
        (lambda case: case.rows[TARGET].update(is_locked=True), 'restricted'),
        (lambda case: case.rows[TARGET].update(deleted=True), 'deleted'),
        (lambda case: case.rows[OWNER].update(batch_engine_epoch=4), 'changed'),
        (lambda case: setattr(case, 'on', False), 'changed'),
        (lambda case: another(case), 'changed'),
        (lambda case: another_unit(case, 4, 26), 'changed'),  # it has the speech by now
        (lambda case: heard_live(case, (10, 12)), 'has_words'),
        (lambda case: made_by_go(case, 31, 60), 'changed'),  # the files are not linked to this one
    ],
)
def test_everything_is_checked_again_right_before_sending(late, monkeypatch, change, outcome):
    archive = late_rollover.archive_upload_originals

    def race(*args):
        done = archive(*args)
        change(late)
        return done

    monkeypatch.setattr(late_rollover, 'archive_upload_originals', race)
    refused(late, outcome)


@pytest.mark.parametrize(
    'change, outcome',
    [
        (lambda case: case.rows[TARGET].update(is_locked=True), 'restricted'),
        (lambda case: case.rows[('users', UID)].update(private_cloud_sync_enabled=False), 'deleted'),
        (lambda case: case.rows[UNIT].update(recovery_state='held'), 'unfinished'),
        (lambda case: setattr(case, 'on', False), 'changed'),
        (lambda case: made_by_go(case, 29, 60), 'changed'),
    ],
)
@pytest.mark.parametrize(
    'unit, samples',
    [((-5.0, 40.0), voice(30, seed=3)), ((0.0, 24.0), voice(30, seed=3)), ((0.0, 4.0), [0] * 30 * RATE)],
)
def test_everything_is_checked_again_before_the_phone_may_delete(late, monkeypatch, unit, samples, change, outcome):
    late.place(7200, unit=unit)
    archive = late_rollover.archive_upload_originals

    def race(*args):
        done = archive(*args)
        change(late)
        return done

    monkeypatch.setattr(late_rollover, 'archive_upload_originals', race)
    refused(late, outcome, (0, samples))


def another_unit(case, start, length):
    """One more finished unit of the later conversation."""
    case.rows[INTAKE]['segment_ids'] = [*case.rows[INTAKE]['segment_ids'], 'another-unit']
    case.rows[(UNIT[0], 'another-unit')] = dict(
        case.rows[UNIT],
        segment_id='another-unit',
        audio_uri='gs://another-unit',
        capture_at=float(case.start + start),
        duration_seconds=float(length),
    )


def test_overlapping_units_have_no_hole_between_them(late):
    late.place(7200, unit=(-5.0, 40.0))
    another_unit(late, 5, 10)  # inside the first one
    assert late.send() == 'covered'
    assert late.seconds == {'covered': 30.0}


def test_a_recording_that_go_holds_proves_nothing(late):
    another(late)
    late.rows[ledger_path(late_rollover.record_identity(UID, 'other')[0])] = dict(engine='go', kind='native_record')
    refused(late, 'go_held')


def test_a_file_of_any_name_is_stored(late):
    names = ['audio_omimobilebatch_pcm16_16000_1_fs160', 'audio_omi_pcm16_16000_1_fs160']
    late.place(7200, unit=(-5.0, 90.0))
    for name in names:
        assert late.send(name=name) == 'covered'
        stored(late)
    assert {path.split('/')[0] for path in late.originals()} == {'raw-mobile-batch', 'raw-sync'}


def skipped(case, monkeypatch):
    write = storage_fake.Blob.upload_from_string

    def skip(blob, raw, **kwargs):
        if '_omi_' not in blob.name:
            write(blob, raw, **kwargs)

    monkeypatch.setattr(storage_fake.Blob, 'upload_from_string', skip)


@pytest.mark.parametrize('unit', [(-5.0, 40.0), (0.0, 4.0)])
@pytest.mark.parametrize(
    'fault, outcome',
    [
        (skipped, 'failed'),  # one file name is left out and nothing says so
        (lambda case, monkeypatch: setattr(case.bucket, 'size_delta', -1), 'not_stored'),
        (lambda case, monkeypatch: setattr(case.bucket, 'bad_checksum', True), 'not_stored'),
        (lambda case, monkeypatch: setattr(case.bucket, 'fail_at', 1), 'failed'),
    ],
)
def test_nothing_is_accepted_unless_every_original_was_read_back(late, monkeypatch, unit, fault, outcome):
    late.place(7200, unit=unit)
    fault(late, monkeypatch)
    refused(late, outcome)


@pytest.mark.parametrize('skew', [None, 1.4, -1.4, 6.0, 900.0])
def test_a_wrong_or_unknown_phone_clock_keeps_the_refusal(late, skew):
    refused(late, 'clock', skew=skew)


@pytest.mark.parametrize('skew', [0.9, -0.9])
def test_a_phone_less_than_a_second_off_is_accepted(late, skew):
    assert late.send(skew=skew) == 'sent'
    assert late.go.sent[0].chunks[0].at == late.start + 4


def test_the_ordinary_retry_succeeds_once_the_file_is_an_hour_old(late, monkeypatch, capsys):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'off')
    monkeypatch.setattr(router, 'archive_mobile_batch_raw_files', lambda *a, **kw: [])
    late.place(1800)
    monkeypatch.setattr(live_upload, '_covered', lambda *a, **kw: False)
    monkeypatch.setattr(live_upload, 'coverage_wait_memo_enabled', lambda: False)
    waits = {}
    monkeypatch.setattr(live_upload, 'cached_record_wait', lambda uid, cid: waits.get(cid))
    monkeypatch.setattr(live_upload, 'remember_record_wait', lambda uid, cid, reason: waits.update({cid: reason}))
    monkeypatch.setattr(live_upload.record_wal_sample, 'observe', AsyncMock())
    assert late.post().status_code == 503
    assert '"reason":"audio_coverage_unproven"' in capsys.readouterr().out
    assert not late.go.sent and not late.outcome()
    now = time() + 7200
    monkeypatch.setattr(live_upload, 'time', lambda: now)
    assert late.send() == 'sent'
    assert late.response.status_code == 202


def test_speech_inside_a_closed_recording_waits_for_its_own_change(late):
    late.place(7200, ended=300)
    refused(late, 'inside_recording')
    assert late.seconds == {'refused': 30.0, 'inside_recording': 26.0}


@pytest.mark.parametrize(
    'age, v3, outcome',
    [
        (DAY - 600, False, 'sent'),  # under a day an ordinary card, for anyone
        (DAY + 600, True, 'wait_for_quiet'),
        (3 * DAY - 600, True, 'wait_for_quiet'),
        (3 * DAY + 600, False, 'not_v3'),
        (3 * DAY + 600, True, 'sent'),
        (59 * DAY, True, 'sent'),
    ],
)
def test_old_audio_is_sent_only_where_go_makes_it_quiet(late, age, v3, outcome):
    late.place(age)
    late.v3 = v3
    if outcome == 'sent':
        assert late.send() == 'sent'
        assert late.go.sent[0].capture.get('v3', False) is v3
    else:
        refused(late, outcome)


def made_by_go(case, start, end, name='bss_neighbour', **changes):
    """A finished conversation that Go made from another upload of this phone."""
    case.rows[(*ROWS, name)] = dict(
        dict(case.rows[TARGET], id=name, sync_batch_session_id=name, external_data=None, record_lane_owner=None),
        started_at=at(case.start + start),
        finished_at=at(case.start + end),
        **changes,
    )
    return name


def heard_live(case, words, **changes):
    """Words the live recognizer wrote, which no finished unit has replaced."""
    row = case.rows[TARGET]
    shift = case.start - row['started_at'].timestamp()
    row['transcript_segments'] = [
        {
            'id': 'live',
            'text': 'x',
            'start': shift + words[0],
            'end': shift + words[1],
            'audio_alignment': None,
            **changes,
        }
    ]


def live_piece(case, start, end, cid=CID, **metadata):
    case.live.append(
        SimpleNamespace(
            name=f'raw-live/{UID}/{cid}/{start}/x.bin',
            metadata={'capture_start': str(case.start + start), 'capture_end': str(case.start + end), **metadata},
        )
    )


def test_words_no_finished_unit_holds_are_not_doubled(late):
    heard_live(late, (1, 3))  # inside the finished unit
    assert late.send() == 'sent'
    late.go.receipts.clear(), late.go.pieces.clear(), late.claims.clear()
    heard_live(late, (10, 12))
    refused(late, 'has_words')
    assert late.seconds == {'refused': 30.0, 'has_words': 26.0}
    late.claims.clear()
    heard_live(late, (1, 3), audio_alignment='unplaced')  # its time is not known, so it may be any
    refused(late, 'has_words')


def test_live_sound_without_a_finished_unit_is_neither_doubled_nor_called_there(late):
    live_piece(late, -60, 4)
    live_piece(late, 31, 90)
    assert late.send() == 'sent'  # the sound beside the missing part says nothing about it
    late.go.receipts.clear(), late.go.pieces.clear(), late.claims.clear()
    live_piece(late, 12, 20)
    refused(late, 'live_sound')
    assert late.seconds == {'refused': 30.0, 'live_sound': 26.0}


@pytest.mark.parametrize('metadata', [{'capture_start': 'unknown'}, {'capture_end': 'nan'}])
def test_live_sound_without_a_time_may_be_anywhere(late, metadata):
    live_piece(late, 0, 4, **metadata)
    refused(late, 'live_sound')


def test_live_sound_does_not_stop_a_file_without_speech(late):
    live_piece(late, 0, 30)
    assert late.send((0, np.zeros(30 * RATE))) == 'silent'


@pytest.mark.parametrize('ended, outcome', [(60, 'inside_recording'), (1, 'sent')])
def test_speech_in_a_hole_of_a_finished_unit_is_not_called_there(late, ended, outcome):
    # The connection dropped for 26 seconds. The unit goes on over the hole, and the phone has the only copy.
    late.place(7200, unit=(-5.0, 60.0), ended=ended)
    late.sound[UNIT[1]] = [(late.start - 5, late.start + 2), (late.start + 28, late.start + 60)]
    if outcome == 'sent':
        assert late.send((0, voice(30, seed=3))) == 'sent'
        ((chunk,),) = [upload.chunks for upload in late.go.sent]
        assert (chunk.at - late.start, len(chunk.pcm) / 2 / RATE) == (2, 26)
    else:
        refused(late, outcome, (0, voice(30, seed=3)))
        assert late.seconds == {'refused': 30.0, outcome: 26.0}
    assert late.manifests.count(UNIT[1]) == 1  # read once for both comparisons


def holes(case, number, length=1.9, *, sound=1.0, extra=()):
    """The unit has ``number`` holes in the file, with sound between them."""
    case.place(7200, unit=(-5.0, 100.0), ended=1)
    step, begin = length + sound, case.start
    spans = [(begin - 5, begin), *((begin + step * n - sound, begin + step * n) for n in range(1, number + 1))]
    case.sound[UNIT[1]] = [*spans, (begin + step * number, begin + 100)]
    for start, end in extra:
        case.sound[UNIT[1]] = [
            part
            for left, right in case.sound[UNIT[1]]
            for part in ((left, min(right, begin + start)), (max(left, begin + end), right))
            if part[0] < part[1]
        ]


def test_speech_in_many_short_holes_is_not_called_there(late):
    speech = voice(60, seed=3)
    holes(late, 20)  # 38 seconds in all, each hole too short to send
    refused(late, 'unit_holes', (0, speech))
    late.claims.clear()
    assert late.send((0, np.zeros(60 * RATE))) == 'leftover'
    assert late.seconds == {'covered': 22.0, 'leftover': 38.0}


def test_short_holes_and_a_long_one_add_up(late):
    speech = voice(60, seed=3)
    holes(late, 5)
    assert late.send((0, speech)) == 'covered'
    assert late.seconds == {'covered': 50.5, 'leftover': 9.5}
    late.claims.clear()
    holes(late, 5, extra=[(40, 44)])  # neither is more than ten seconds, but both are
    assert late.send((0, speech)) == 'sent'
    assert late.seconds == {'covered': 46.5, 'leftover': 9.5, 'sent': 4.0}
    late.go.receipts.clear(), late.go.pieces.clear(), late.claims.clear()
    holes(late, 10, extra=[(40, 44)])
    refused(late, 'unit_holes', (0, speech))  # sending the long one leaves 19 seconds without words


@pytest.mark.parametrize(
    'answer',
    [
        dict(path='chunks/x', metadata={'capture_start': '1'}),  # written before chunks were cut at their holes
        dict(path='chunks/x'),
        NotFound('expired'),
        InvalidRetainedManifest('sound in the unit itself'),
    ],
)
def test_a_unit_whose_holes_are_unknown_covers_nothing(late, monkeypatch, answer):
    late.place(7200, unit=(-5.0, 60.0))

    def load(item, *, read_budget):
        if isinstance(answer, Exception):
            raise answer
        return item.capture_at, [dict(answer, start_frame=0, frames=65 * RATE)]

    artifacts = SimpleNamespace(load_record_source_table=load, authorize_read=lambda item: None)
    monkeypatch.setattr(recording_coverage, 'artifacts_for', lambda store: artifacts)
    refused(late, 'unit_holes')
    if isinstance(answer, dict):
        answer['metadata'] = {'v2_start': '1.0', 'v2_samples': '16000', 'v2_sample_rate': '16000'}
        late.claims.clear()
        assert late.send() == 'covered'


def test_a_stored_manifest_shows_the_holes_and_nothing_is_written(rollover, monkeypatch):  # noqa: F811
    begin = 1000.0
    refs = [
        dict(bucket='b', path='raw-live/a', generation=1, start_frame=0, offset_frame=0, frames=10 * RATE),
        dict(bucket='b', path='raw-live/b', generation=1, start_frame=35 * RATE, offset_frame=0, frames=10 * RATE),
    ]
    unit = _stage_record_job(rollover.artifacts, UID, CID, UNIT[1], begin, 45.0, refs, generation=0)
    monkeypatch.setattr(recording_coverage, 'artifacts_for', lambda store: rollover.artifacts)
    assert recording_coverage.sound_spans(None, [unit], float('inf'), {}) == [(1000.0, 1010.0), (1035.0, 1045.0)]
    assert set(rollover.mints) == {False}


def test_a_hole_between_two_files_is_neither_sent_nor_called_heard(late):
    late.place(7200, unit=(-300.0, -290.0))
    assert late.send((0, voice(12, seed=3)), (32, voice(12, seed=4))) == 'sent'
    assert [(c.at - late.start, len(c.pcm) / 2 / RATE) for c in late.go.sent[0].chunks] == [(0, 12), (32, 12)]
    late.go.hear(), late.claims.clear()
    assert late.send((12, voice(20, seed=5))) == 'sent'
    assert late.seconds == {'sent': 20.0}


def test_a_piece_of_an_ordinary_upload_may_hide_a_hole(late):
    late.place(7200, unit=(-300.0, -290.0))
    end = late.start + 40
    late.go.pieces.append(
        dict(key='a' * 64, start=late.start - 5, end=end, state='text', device=PHONE, conversation=CID)
    )
    refused(late, 'go_unclear')


def erase(case, victim):
    """What deleting a conversation does with the originals (database/audio_purge.py)."""

    class Listed:
        def __init__(self, path):
            self.path, self.metadata = path, case.bucket.rows[path]['metadata']

        def delete(self):
            case.bucket.rows.pop(self.path)

    bucket = SimpleNamespace(
        list_blobs=lambda prefix, versions: [Listed(path) for path in case.originals() if path.startswith(prefix)]
    )
    audio_purge.delete_linked_originals(bucket, UID, victim, real_gcs=False)


def first_part_holds_it(case):
    row = case.rows[FIRST]
    row.update(
        finished_at=at(case.start + 40),
        record_lane_owner=case.rows[TARGET]['record_lane_owner'],
        record_audio_closed=True,
        private_cloud_sync_enabled=True,
    )
    content, segment = late_rollover.record_identity(UID, ORIGIN)
    case.rows[(NS + '_intakes', 'bp_' + content)] = dict(segment_ids=[segment])
    case.rows[(NS + '_jobs', segment)] = dict(
        case.rows[UNIT],
        segment_id=segment,
        audio_uri='gs://first',
        capture_at=float(case.start - 3000),
        duration_seconds=3040.0,
    )
    return ORIGIN


def unit_longer_than_its_recording(case):
    first_part_holds_it(case)
    case.rows[FIRST]['finished_at'] = at(case.start - 10)
    return ORIGIN


def recorded_then(case):
    """A recording of the same phone at this time, which has a unit, but none for this time."""
    another(case)
    case.rows[(NS + '_jobs', late_rollover.record_identity(UID, 'other')[1])]['capture_at'] -= 3000
    return 'other'


@pytest.mark.parametrize('before', [False, True])
@pytest.mark.parametrize(
    'holder',
    [
        first_part_holds_it,
        unit_longer_than_its_recording,
        lambda case: another(case) or 'other',
        recorded_then,
        lambda case: made_by_go(case, 29, 60),
    ],
)
def test_deleting_a_conversation_with_this_sound_erases_the_original(late, holder, before):
    late.place(7200, unit=(100.0, 130.0), ended=-300)
    if before:  # an earlier try stored the file when only the later conversation was known
        assert late.send((0, np.zeros(30 * RATE))) == 'silent'
        late.claims.clear()
    victim = holder(late)
    assert late.send((0, np.zeros(30 * RATE))) in ('covered', 'silent')
    assert len(late.originals()) == 1
    erase(late, victim)
    assert not late.originals()


def test_deleting_a_conversation_the_speech_may_join_erases_the_original(late):
    neighbour = made_by_go(late, 60, 90)
    assert late.send() == 'sent'
    (original,) = late.originals().values()
    assert go_session.successor_id(neighbour) in json.loads(original['metadata']['conversation_ids'])
    erase(late, neighbour)
    assert not late.originals()


def test_deleting_a_conversation_that_only_stands_near_leaves_the_original(late):
    late.place(7200, unit=(-5.0, 40.0))
    neighbour = made_by_go(late, 140, 200)  # speech sent to Go could join it, but none is
    assert late.send() == 'covered'
    erase(late, neighbour)
    stored(late)


def test_audio_that_only_go_has_is_linked_to_the_session_it_is_in(late):
    late.place(7200, unit=(-300.0, -290.0))
    assert late.send() == 'sent'
    (piece,) = late.go.pieces
    piece.update(state='text', conversation='')  # heard, but its conversation is not written yet
    late.claims.clear()
    late.bucket.rows.clear()
    names = {f"bss_{piece['key']}", go_session.successor_id(f"bss_{piece['key']}")}
    pieces = late_rollover.late_pieces
    late_rollover.late_pieces = lambda uid, paths: {piece['key']}
    try:
        assert late.send((0, voice(20, seed=3))) == 'covered'
    finally:
        late_rollover.late_pieces = pieces
    (original,) = late.originals().values()
    assert set(json.loads(original['metadata']['conversation_ids'])) == {CID, *names}


def test_each_of_several_bundles_in_a_row_is_linked_to_the_session_it_joins(late):
    late.place(7200, unit=(-300.0, -290.0))
    names = []
    # Go puts all of them into the first one's session, which has no conversation yet.
    for offset in (0, 100, 200):
        assert late.send((offset, voice(12, seed=3))) == 'sent'
        (original,) = [row for path, row in late.originals().items() if late.files[0][0] in path]
        names.append('bss_' + late.go.sent[-1].chunks[0].key)
        links = json.loads(original['metadata']['conversation_ids'])
        assert set(links) >= set(names)
        assert set(links) >= {go_session.successor_id(name) for name in names}
    erase(late, names[0])
    assert not late.originals()


def test_the_name_of_a_successor_is_the_one_go_gives_it():
    source = Path(__file__).resolve().parents[3] / 'backend-go/internal/session/session.go'
    assert '[]byte("session-successor\\x00" + id)' in source.read_text()
    assert go_session.successor_id('x') == 'bss_' + hashlib.sha256(b'session-successor\x00x').hexdigest()


def test_an_endless_row_of_pieces_or_too_many_names_is_refused(late, monkeypatch):
    late.place(7200, unit=(-2900.0, -2890.0))
    late.go.pieces = [
        dict(key=f'{n:064}', start=late.start - 50 * n - 40, end=late.start - 50 * n, state='text', device=PHONE)
        | dict(conversation='')
        for n in range(1, 28)
    ]
    refused(late, 'many_conversations')
    late.claims.clear()
    monkeypatch.setattr(late_rollover, 'SESSION_WINDOW_SECONDS', 600.0)
    refused(late, 'go_unfinished')
    # Inside a conversation of Go's they need no names of their own.
    late.claims.clear()
    made_by_go(late, -1450, -40)
    assert late.send() == 'sent'


def test_speech_never_joins_a_session_that_belongs_to_a_live_recording(late):
    late.place(7200, unit=(-300.0, -290.0), ended=-20)  # the recording ended 20 seconds before the file
    piece = dict(key='a' * 64, start=late.start - 90, end=late.start - 60, state='text', device=PHONE, conversation=CID)
    late.go.pieces.append(piece)
    refused(late, 'go_recording')
    late.claims.clear()
    assert late.send((0, np.zeros(30 * RATE))) == 'silent'


def deleted(case, name, start):
    """The person deletes a conversation that began ``start`` seconds after the file."""
    times = {'deleted_at': at(case.start + 7000), 'started_at': at(case.start + start)}
    case.rows[(*ROWS[:2], 'deleted_conversations', name)] = times


@pytest.mark.parametrize(
    'unit, samples', [((-5.0, 40.0), None), ((0.0, 24.0), None), ((0.0, 4.0), np.zeros(30 * RATE)), ((0.0, 4.0), None)]
)
@pytest.mark.parametrize('before', [False, True])
def test_a_deletion_while_the_files_are_stored_leaves_no_new_copy(late, monkeypatch, unit, samples, before):
    late.place(7200, unit=unit)
    audio = (0, voice(30, seed=3) if samples is None else samples)
    archive = late_rollover.archive_upload_originals

    def race(uid, cid, content_id, paths, links, pieces, created, check):
        done = archive(uid, cid, content_id, paths, links, pieces, None if before else created, check)
        deleted(late, 'gone', -9)
        return done

    monkeypatch.setattr(late_rollover, 'archive_upload_originals', race)
    refused(late, 'deleted', audio)
    # A copy from before may be all that another conversation has, and it is linked to the deleted one by now.
    assert len(late.originals()) == before


def test_too_many_new_deletions_to_tell_leave_no_new_copy(late, monkeypatch):
    archive = late_rollover.archive_upload_originals

    def race(*args):
        done = archive(*args)
        monkeypatch.setattr(late_rollover, 'deletions_since', lambda *args: None)
        return done

    monkeypatch.setattr(late_rollover, 'archive_upload_originals', race)
    refused(late, 'many_conversations')
    assert not late.originals()


@pytest.mark.parametrize('failures, outcome', [(1, 'deleted'), (3, 'failed')])
def test_one_failed_delete_leaves_no_other_copy(late, monkeypatch, failures, outcome):
    late.place(7200, unit=(-5.0, 90.0))
    archive, delete, tried = late_rollover.archive_upload_originals, storage_fake.Blob.delete, []

    def race(*args):
        done = archive(*args)
        deleted(late, 'gone', -9)
        return done

    def failing(blob, **kwargs):
        tried.append(blob.name)
        if blob.name == tried[0] and tried.count(blob.name) <= failures:
            raise ServiceUnavailable('storage')
        delete(blob, **kwargs)

    monkeypatch.setattr(late_rollover, 'archive_upload_originals', race)
    monkeypatch.setattr(storage_fake.Blob, 'delete', failing)
    refused(late, outcome, (0, voice(30, seed=3)), (30, voice(30, seed=4)))
    assert [name for name in late.originals()] == (tried[:1] if outcome == 'failed' else [])


def test_a_copy_whose_check_fails_after_the_write_is_erased(late, monkeypatch):
    late.place(7200, unit=(-5.0, 40.0))
    asked = []

    def is_deleted(uid, cid):
        asked.append(cid)
        if len(asked) > 1:
            deleted(late, 'gone', -9)
            raise ServiceUnavailable('database')
        return False

    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', is_deleted)
    refused(late, 'failed')
    assert len(asked) == 2 and not late.originals()


@pytest.mark.parametrize('ordinary', [False, True])
def test_a_deletion_during_the_write_leaves_an_older_original(late, monkeypatch, ordinary):
    late.place(7200, unit=(-5.0, 40.0))
    assert late.send() == 'covered'
    ((path, row),) = late.originals().items()
    row['metadata'].update(conversation_id='kept', conversation_ids='["kept"]')
    late.claims.clear()
    asked = []
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *a: asked.append(a) or len(asked) > 1)
    if ordinary:  # as before this change
        details = {'conversation_id': CID, 'custody_schema': 'audio_custody_v1'}
        monkeypatch.setattr(storage, 'invalidate_pack_index', lambda *a: None)
        with pytest.raises(storage.audio_packs.CaptureDeleted):
            storage.archive_capture_bytes(UID, late.files[0][1], 'raw-sync', late.files[0][0], details)
        assert not late.originals()
    else:
        refused(late, 'failed')
        assert late.originals() == {path: row} and row['metadata']['conversation_ids'] == '["kept"]'
    assert len(asked) == 2


def lose_the_answer(case, how):
    """Go takes the speech, but the request ends in a refusal."""
    admit = case.go.admit

    def lost(body, options):
        admit(body, options)
        how(case)
        case.go.admit = admit
        raise go_session.GoAdmissionUnavailable('timeout')

    case.go.admit = lost
    assert case.send() == 'admission_refused' and case.response.status_code == 409
    case.claims.clear()


def test_a_deletion_after_go_took_the_speech_leaves_the_original(late):
    lose_the_answer(late, lambda case: deleted(case, 'elsewhere', -5 * 3600))
    stored(late)
    assert late.send() == 'repeated' and late.response.status_code == 202
    assert len(late.go.sent) == 1
    stored(late)


@pytest.mark.parametrize('original', ['erased', 'being erased'])
def test_a_repeat_after_the_deletion_of_a_linked_conversation_is_refused(late, original):
    neighbour = made_by_go(late, 140, 200)
    lose_the_answer(late, lambda case: None)
    late.rows.pop((*ROWS, neighbour))
    deleted(late, neighbour, 140)
    if original == 'erased':
        erase(late, neighbour)
    before = late.originals()
    refused(late, 'deleted')
    assert late.originals() == before and bool(before) == (original != 'erased')


@pytest.mark.parametrize('damage', [lambda case: case.bucket.rows.clear(), lambda case: grow(case)])
def test_a_repeat_is_accepted_only_with_every_original_stored(late, damage):
    made_by_go(late, 60, 90)
    lose_the_answer(late, lambda case: None)
    (first,) = [json.loads(row['metadata']['conversation_ids']) for row in late.originals().values()]
    damage(late)
    if late.originals():
        refused(late, 'not_stored')
        return
    assert late.send() == 'repeated' and late.response.status_code == 202
    assert len(late.go.sent) == 1 and not late.seconds
    (original,) = stored(late).values()
    assert json.loads(original['metadata']['conversation_ids']) == first


def grow(case):
    for row in case.originals().values():
        row['raw'] += b'0'


def test_a_copy_of_another_upload_is_never_erased(late):
    late.place(7200, unit=(-5.0, 40.0))
    created = []
    assert late.send() == 'covered'
    path = next(iter(late.originals()))
    staged = late.tmp / late.files[0][0]
    staged.write_bytes(late.files[0][1])
    assert storage.archive_upload_originals(UID, CID, 'x', [str(staged)], created=created) and not created
    storage.erase_created_originals(UID, [(path, 1)])
    assert not late.originals()


def test_a_v3_answer_that_changes_before_admission_sends_nothing(late, monkeypatch):
    late.place(10 * DAY)
    answers = iter([True])
    monkeypatch.setattr(triggers, 'admits_new', lambda *a, **kw: next(answers, False))
    refused(late, 'admission_refused')


@pytest.mark.parametrize('recording, age, outcome', [(None, 10, 'not_v3'), (True, 10, 'sent'), (None, 0.5, 'sent')])
def test_old_speech_never_joins_an_ordinary_conversation(late, recording, age, outcome):
    late.place(age * DAY, unit=(-300.0, -290.0))
    made_by_go(late, 60, 90, recording=recording)
    if outcome == 'sent':
        assert late.send() == 'sent'
    else:
        refused(late, outcome)


def test_one_late_upload_at_a_time_for_an_account_and_two_for_a_process(late):
    late.accounts[UID] = 'another request'
    before = late.accounts.copy()
    assert late.post().status_code == 409 and late.outcome() == ['account_busy']
    assert late.accounts == before and not late.claims and not late.originals()
    late.accounts.clear()
    assert late_rollover._slots.acquire(blocking=False) and late_rollover._slots.acquire(blocking=False)
    try:
        assert late.post().status_code == 409 and late.outcome() == ['process_busy']
        assert not late.accounts and not late.claims
    finally:
        late_rollover._slots.release(2)
    assert late.send() == 'sent'


@pytest.mark.parametrize('step', ['_decode', 'archive_upload_originals', '_check_doubles'])
def test_too_slow_an_upload_is_refused_before_anything_is_sent(late, monkeypatch, step):
    now = SimpleNamespace(value=0.0)
    monkeypatch.setattr(late_rollover, 'time', SimpleNamespace(monotonic=lambda: now.value))
    monkeypatch.setattr(late_rollover, 'sound_spans', lambda *args: [(late.start, late.start + 4)])
    ordinary = getattr(late_rollover, step)

    def slow(*args):
        now.value += late_rollover.WORK_SECONDS / (2 if step == '_check_doubles' else 1)
        return ordinary(*args)

    monkeypatch.setattr(late_rollover, step, slow)
    refused(late, 'slow')


def test_the_time_is_checked_before_each_file_is_stored(late, monkeypatch):
    late.place(7200, unit=(-5.0, 90.0))
    now = SimpleNamespace(value=0.0)
    monkeypatch.setattr(late_rollover, 'time', SimpleNamespace(monotonic=lambda: now.value))
    monkeypatch.setattr(late_rollover, 'sound_spans', lambda *args: [(late.start - 5, late.start + 90)])
    late.bucket.after_upload = lambda: setattr(now, 'value', now.value + late_rollover.WORK_SECONDS)
    refused(late, 'slow', (0, voice(30, seed=3)), (30, voice(30, seed=4)))
    assert len(late.originals()) == 1


def test_a_manifest_that_takes_too_long_is_slow_and_not_too_large(late, monkeypatch):
    monkeypatch.setattr(late_rollover, 'WORK_SECONDS', 0)
    monkeypatch.setattr(late_rollover, '_in_time', lambda upload: None)
    refused(late, 'slow')


def test_the_claim_of_an_account_ends_with_its_request_or_by_itself(monkeypatch):
    kept, client = {}, MagicMock()
    client.set.side_effect = lambda key, value, ex, nx: None if key in kept else kept.setdefault(key, value.encode())
    client.get.side_effect, client.delete.side_effect = kept.get, kept.pop
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: client)
    token = sync_record_wait_cache.claim_late_rollover_account(UID)
    assert token and sync_record_wait_cache.claim_late_rollover_account(UID) is None
    assert client.set.call_args.kwargs == {'ex': 120, 'nx': True} and UID not in str(client.mock_calls)
    sync_record_wait_cache.release_late_rollover_account(UID, 'of an earlier request')
    assert kept
    sync_record_wait_cache.release_late_rollover_account(UID, token)
    assert not kept
    client.get.side_effect = OSError
    sync_record_wait_cache.release_late_rollover_account(UID, token)


def test_an_upload_that_go_gave_up_on_is_kept_by_the_phone(late):
    assert late.send() == 'sent'
    for receipt in late.go.receipts.values():
        receipt['status'] = 'failed'
    refused(late, 'go_failed')


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('fault', [None, 'digest', 'size'])
def test_an_original_counts_only_with_its_own_digest_and_size(late, monkeypatch, level, fault):
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: level)
    late.place(7200, unit=(-5.0, 40.0))

    def damage():
        (row,) = late.originals().values()
        if fault == 'digest':
            row['metadata']['sha256'] = '0' * 64
        elif fault == 'size':
            row['raw'] += b'0'

    late.bucket.after_upload = damage
    if fault:
        refused(late, 'not_stored')
    else:
        assert late.send() == 'covered'
        ((path, row),) = late.originals().items()
        assert path.endswith('.enc') == (level == 'enhanced') == (row['raw'] != late.files[0][1])


def test_no_id_or_name_reaches_the_log(late, monkeypatch, caplog):
    monkeypatch.setattr(late_rollover, 'compare', MagicMock(side_effect=RuntimeError(f'{UID} {CID}')))
    refused(late, 'failed')
    lines = [record.getMessage() for record in caplog.records if 'late_rollover' in record.getMessage()]
    assert lines == ['event=late_rollover outcome=failed exception_type=RuntimeError']


def test_the_deletion_read_is_bounded():
    query = MagicMock()
    for name in ('collection', 'document', 'where', 'select', 'limit'):
        getattr(query, name).return_value = query
    query.stream.return_value = [MagicMock(to_dict=lambda: {'started_at': None})] * late_rollover_reads.DELETION_PAGE
    assert late_rollover_reads.deletions_since(query, UID, at(0)) is None
    query.stream.return_value = query.stream.return_value[1:]
    assert len(late_rollover_reads.deletions_since(query, UID, at(0))) == late_rollover_reads.DELETION_PAGE - 1
    query.limit.assert_called_with(late_rollover_reads.DELETION_PAGE)


def test_both_metrics_are_collected():
    for profile in ('cloud_run_gmp_sync.yaml', 'cloud_run_gmp_backend_sync.yaml'):
        config = yaml.safe_load((Path(__file__).resolve().parents[2] / 'deploy' / profile).read_text())
        for counter in (late_rollover.uploads, late_rollover.seconds):
            for rule in config['spec']['endpoints'][0]['metricRelabeling']:
                if rule['sourceLabels'] == ['__name__']:
                    assert bool(re.fullmatch(rule['regex'], counter._name + '_total')) == (rule['action'] == 'keep')
