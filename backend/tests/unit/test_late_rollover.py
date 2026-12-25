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
import pytest
import yaml

from config import reliability_experiments
from database import late_rollover_reads
from database.batch_engine_pin import EnginePin
from database.missing_target_placement_reads import ROW_FIELDS
from routers import sync as router
from tests.unit import test_record_wal_handoff as storage_fake
from tests.unit.test_record_wal_handoff import NS, UID, world  # noqa: F401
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
from tests.unit.test_refused_speech import packed
from utils.batch_pipeline import go_session, go_session_intake, intake, late_rollover, live_upload, refused_speech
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
def late(rollover, client, world, monkeypatch):  # noqa: F811
    case = SimpleNamespace(
        rows=world.client.rows, on=True, v3=True, minutes=True, claims=set(), start=0, manifest=False
    )
    case.go = go = Go(case.rows)
    case.bucket, case.live = world.bucket, []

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
        return [{'start': 0.0, 'end': 1.0}] if len(samples) and np.abs(samples.astype(int)).max() > 500 else []

    monkeypatch.setattr(late_rollover, 'claim_late_rollover_files', claim)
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
        case.seconds = {k: round(v - before[k], 2) for k, v in kinds().items() if v != before[k]}
        found = outcome()
        assert len(found) == 1, found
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
    # Deleting either conversation must erase the file.
    (original,) = stored(late).values()
    assert json.loads(original['metadata']['conversation_ids']) == sorted([CID, 'bss_' + chunk.key])


@pytest.mark.parametrize('manifest', [False, True])
def test_a_switched_off_account_gets_the_same_answer_with_no_added_read(late, monkeypatch, manifest):
    late.manifest = manifest
    unwanted = MagicMock(side_effect=AssertionError('work for a switched-off account'))
    for name in ('compare', 'claim_late_rollover_files', 'archive_upload_originals', '_decode', 'phone_clock_offset'):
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
        case.rows[UNIT], capture_at=float(case.start), duration_seconds=40.0, state='committed'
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
        (INTAKE, {'segment_ids': []}, 'no_units'),  # 45 days after the recording its units expire
        ((*ROWS[:2], 'deleted_conversations', 'gone'), {'deleted_at': True, 'started_at': True}, 'deleted'),
        ((*ROWS[:2], 'deleted_conversations', 'gone'), {'deleted_at': True, 'created_at': True}, 'deleted'),
    ],
)
def test_every_doubt_about_the_recording_keeps_the_refusal(late, path, change, outcome):
    if 'deleted_conversations' in path:
        change = {key: at(late.start + (60 if key == 'deleted_at' else 5)) for key in change}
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
    parts = [(0, voice(30, seed=3)), (30, voice(30, seed=4))]
    late.place(7200, unit=(-300.0, -290.0))
    assert late.send(*parts) == 'sent'
    late.claims.clear()
    refused(late, 'go_unfinished', parts[1])  # Go has not listened yet, so nothing is known
    late.claims.clear()
    late.go.hear()
    assert late.send(parts[1]) == 'covered'
    late.claims.clear()
    # Only what comes after it is new.
    assert late.send(parts[1], (60, voice(30, seed=5))) == 'sent'
    assert late.go.sent[-1].chunks[0].at == late.start + 60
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
        (lambda case: heard_live(case, (10, 12)), 'has_words'),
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


@pytest.mark.parametrize('skew', [None, 6.0, -6.0])
def test_a_wrong_or_unknown_phone_clock_keeps_the_refusal(late, skew):
    refused(late, 'clock', skew=skew)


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


def heard_live(case, words):
    """Words the live recognizer wrote, which no finished unit has replaced."""
    row = case.rows[TARGET]
    shift = case.start - row['started_at'].timestamp()
    row['transcript_segments'] = [
        {'id': 'live', 'text': 'x', 'start': shift + words[0], 'end': shift + words[1], 'audio_alignment': None}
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
