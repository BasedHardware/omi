"""Late audio of a recording that silence has split, through the upload route and the real Go admission.

Faked: what the server talks to (``tests/support/late_rollover_borders.py``) and the manifests of finished units.
"""

import asyncio
from collections import Counter
from concurrent.futures import CancelledError
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import numpy as np
from google.api_core.exceptions import NotFound, ServiceUnavailable
import pytest
import yaml

from database import _client, audio_purge, redis_db, sync_record_wait_cache
from database.late_rollover_reads import DELETION_PAGE
from database.legal_holds import (
    LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
    LEGAL_HOLD_DELETION_GATES_COLLECTION,
    LEGAL_HOLD_SCHEMA_VERSION,
    LEGAL_HOLDS_COLLECTION,
)
from routers import sync as router
from tests.support import late_rollover_borders as borders
from tests.support.late_rollover_borders import PHONE, SWITCH, answers, connect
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
from utils.batch_pipeline import go_session, late_rollover, live_upload, record_wal_metrics, recording_coverage
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
from utils.batch_pipeline.artifacts import InvalidRetainedManifest
from utils.other import storage
from utils.sync.capture_manifest import issue_capture_manifest

DAY = 86400
HALF_DAY = 12 * 3600
FAR = 3 * DAY  # a deletion with this time is found by the links of the files, never by its time
V3 = 'CONVERSATIONS_V3_UID_ALLOWLIST'
ROWS = ('users', UID, 'conversations')
TARGET, FIRST = (*ROWS, CID), (*ROWS, ORIGIN)


def at(value):
    return datetime.fromtimestamp(value, timezone.utc)


def pcm16(samples):
    pcm = np.asarray(samples, dtype='<i2').tobytes()
    return pcm + bytes(-len(pcm) % 320)


@pytest.fixture
def late(rollover, client, world, monkeypatch, tmp_path, request):  # noqa: F811
    case = connect(world, client, monkeypatch, request)
    case.start, case.manifest, case.tmp = 0, False, tmp_path
    give_units_sound(case, monkeypatch)
    case.rows[OWNER] = dict(batch_engine='to_go', batch_engine_epoch=3)
    case.rows[('users', UID)]['data_protection_level'] = 'standard'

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

    def post(
        *audio,
        skew=0.0,
        sent_at=None,
        sid=ORIGIN,
        device='12345678',
        platform='ios',
        name='audio_omi_pcm16_16000_1_fs160',
    ):
        """One upload. ``audio`` is ``(seconds after the start, samples)`` for each file."""
        case.files = []
        for offset, samples in audio or [(0, voice(30, seed=3))]:
            case.files.append((f'{name}_{case.start + offset}.bin', packed(np.frombuffer(pcm16(samples), '<i2'))))
        case.arrival = time()
        return client.post(
            '/v2/sync-local-files',
            params=dict(conversation_id=CID, recording_session_id=sid),
            headers={
                **({} if skew is None else {'X-Request-Start-Time': sent_at or str(case.arrival + skew)}),
                'X-App-Platform': platform,
                'X-Device-Id-Hash': device,
                **(manifest(case.files) if case.manifest else {}),
            },
            files=[('files', (name, body, 'application/octet-stream')) for name, body in case.files],
        )

    def manifest(files):
        claims = [dict(name=name, sha256=hashlib.sha256(body).hexdigest()) for name, body in files]
        return {'X-Omi-Sync-Capture-Manifest': issue_capture_manifest(UID, PHONE, CID, claims)}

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
    sent, before = len(case.go.sent), answers()
    assert case.send(*audio, **kwargs) == outcome
    assert answers() - before == {('409', 'record_capture_conflict', 'session_mismatch'): 1}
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
    late.switches.clear()
    late.queried.clear()
    work = MagicMock(side_effect=AssertionError('work for a switched-off account'))
    monkeypatch.setattr(late_rollover, '_accept', work)
    off = late.post()
    assert not {'conversations', 'deleted_conversations'}.intersection(query.name for query in late.queried)
    assert not late.redis.keys() and not late.go.asked and not late.go.sent and not late.originals()
    assert not late.outcome()

    async def before(**kwargs):
        return None

    monkeypatch.setattr(late_rollover, 'accept', before)
    today = late.post()
    assert (off.status_code, off.content, dict(off.headers)) == (409, today.content, dict(today.headers))


def test_a_python_account_is_not_touched(late):
    late.rows[OWNER].update(batch_engine='to_python', batch_engine_epoch=4)
    late.post()
    assert not late.go.sent and not late.go.asked and not late.outcome()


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


@pytest.mark.parametrize('number', [1, 6])
def test_whole_files_too_short_for_go_are_refused_unless_the_server_has_them(late, number):
    files = [(40 * n, voice(1.5, seed=3 + n)) for n in range(number)]
    late.place(7200, unit=(-300.0, -290.0))
    refused(late, 'unit_holes', *files)
    late.claims.clear()
    late.place(7200, unit=(-300.0, 290.0))
    assert late.send(*files) == 'covered'


@pytest.mark.parametrize('gap', [0, 10])
@pytest.mark.parametrize('length, outcome', [(1.5, 'unit_holes'), (4, 'sent'), (9.5, 'sent')])
def test_a_file_that_is_there_says_nothing_about_the_next_one(late, length, outcome, gap):
    late.place(7200, unit=(-5.0, 30.0))
    files = [(0, voice(30, seed=3)), (30 + gap, voice(length, seed=4))]
    if outcome == 'sent':
        assert late.send(*files) == 'sent'
        assert late.seconds == {'covered': 30.0, 'sent': float(length)}
        assert late.go.sent[0].chunks[0].at == late.start + 30 + gap
    else:
        refused(late, outcome, *files)


@pytest.mark.parametrize('gap', [0, 10])
def test_a_short_file_that_is_there_does_not_count_against_a_long_one(late, gap):
    late.place(7200, unit=(-5.0, 100.0), ended=1)
    late.sound[UNIT[1]] = [(late.start - 5, late.start + 20), (late.start + 23, late.start + 100)]
    assert late.send((0, voice(30, seed=3)), (30 + gap, voice(1.5, seed=4))) == 'leftover'
    assert late.seconds == {'covered': 28.5, 'leftover': 3.0}


def test_speech_in_the_short_holes_of_one_file_is_not_outweighed_by_another(late):
    late.place(7200, unit=(-5.0, 100.0), ended=1)
    # Of the second file, 3 of its 4 seconds are missing in two short holes. The first one lacks a part to send.
    spans = [(-5, 10), (15, 40), (41.5, 42), (43.5, 100)]
    late.sound[UNIT[1]] = [(late.start + start, late.start + end) for start, end in spans]
    refused(late, 'unit_holes', (0, voice(30, seed=3)), (40, voice(4, seed=4)))
    late.claims.clear()
    assert late.send((0, voice(30, seed=3)), (40, np.zeros(4 * RATE))) == 'sent'
    assert late.seconds == {'covered': 26.0, 'sent': 5.0, 'leftover': 3.0}


def test_less_there_than_missing_in_short_holes_is_refused(late):
    """A file of 10.6 s: five holes of 1.9 s, and 0.22 s of sound after each."""
    late.place(7200, unit=(-5.0, 100.0), ended=1)
    after = [(late.start + 2.12 * n + 1.9, late.start + 2.12 * (n + 1)) for n in range(5)]
    late.sound[UNIT[1]] = [(late.start - 5, late.start), *after, (late.start + 10.6, late.start + 100)]
    refused(late, 'unit_holes', (0, voice(10.6, seed=3)))


def test_a_short_hole_counts_only_for_the_file_it_is_in(late):
    late.place(7200, unit=(-5.0, 100.0), ended=1)
    # 1.4 of the first 3 s are missing. Half a second into the second file, 1.9 s are, and later 8 s to send.
    late.sound[UNIT[1]] = [(late.start + start, late.start + end) for start, end in ((1.4, 3.5), (5.4, 8), (16, 23))]
    assert late.send((0, voice(3, seed=3)), (3, voice(20, seed=4))) == 'sent'
    assert late.seconds == {'covered': 11.7, 'sent': 8.0, 'leftover': 3.3}


def another(case, begin=0.0, end=40.0, **changes):
    """A second conversation of the person, recorded at the same time, with a finished unit for all of it."""
    row = dict(case.rows[TARGET], id='other', external_data=dict(recording_origin_id='another recording'))
    row.update(started_at=at(case.start + begin), finished_at=at(case.start + end), **changes)
    case.rows[(*ROWS, 'other')] = row
    content, segment = late_rollover.record_identity(UID, 'other')
    case.rows[(NS + '_intakes', 'bp_' + content)] = dict(segment_ids=[segment])
    case.rows[(NS + '_jobs', segment)] = dict(
        case.rows[UNIT],
        segment_id=segment,
        audio_uri='gs://another',
        capture_at=case.start + begin,
        duration_seconds=end - begin,
        state='committed',
    )


def test_another_conversation_of_the_same_iphone_counts(late):
    another(late)
    assert late.send() == 'covered'


@pytest.mark.parametrize('begin, end, sent', [(-60.0, 1.5, (1.5, 28.5)), (28.5, 80.0, (0.0, 28.5))])
def test_a_second_that_another_recording_has_is_not_sent_again(late, begin, end, sent):
    late.place(7200, unit=(-300.0, -290.0))
    another(late, begin, end)
    assert late.send() == 'sent'
    ((chunk,),) = [upload.chunks for upload in late.go.sent]
    assert (chunk.at - late.start, len(chunk.pcm) / 2 / RATE) == pytest.approx(sent, abs=0.01)
    late.claims.clear(), late.go.pieces.clear(), late.go.receipts.clear()
    said = (int(begin > 0) * 29, voice(1, seed=3))
    assert late.send(said) == 'covered' and len(late.go.sent) == 1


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


@pytest.mark.parametrize(
    'begins, ends, near',
    [
        (HALF_DAY - 5, HALF_DAY + 600, True),
        (HALF_DAY + 5, HALF_DAY + 600, False),
        (-HALF_DAY - 600, 30 - HALF_DAY + 5, True),
        (-HALF_DAY - 600, 30 - HALF_DAY - 5, False),
        (None, 600, False),
        (-HALF_DAY - 600, None, False),
    ],
)
def test_files_over_twelve_hours_from_the_recording_are_refused(late, begins, ends, near):
    """The phone's clock was wrong while it recorded by more than a deletion of this sound is looked for."""
    late.place(5 * DAY)
    times = {'started_at': begins, 'finished_at': ends}
    late.rows[TARGET].update({key: None if value is None else at(late.start + value) for key, value in times.items()})
    late.rows[UNIT].update(capture_at=late.start + (begins or -600))
    if near:
        assert late.send() == 'sent'
    else:
        refused(late, 'not_this_recording')


BY_HAND = {'external_data': {'merge_metadata': {'source_conversation_ids': ['x']}}}
BY_THE_SERVER = {'discarded': True, 'relevance_decision': {'verdict': 'discard', 'decided_by': 'model'}}


@pytest.mark.parametrize(
    'change, starts, outcome',
    [
        ({'discarded': True, 'sync_relevance_user_kept': False}, 10, 'restricted'),
        (BY_HAND, 10, 'restricted'),
        ({'discarded': True, 'sync_relevance_user_kept': False}, 40, 'sent'),  # after the file
        ({'discarded': False, 'sync_relevance_user_kept': True}, 10, 'sent'),  # and taken back
        ({'discarded': True}, 10, 'sent'),
        (BY_THE_SERVER, 10, 'sent'),
        ({'has_transcript_corrections': True, 'transcript_correction_overlay': {'x': 1}}, 10, 'sent'),
        ({'user_corrections': [{'from': 'a', 'to': 'b'}]}, 10, 'sent'),
    ],
)
def test_a_card_the_person_put_away_keeps_the_refusal(late, change, starts, outcome):
    times = {'started_at': at(late.start + starts), 'finished_at': at(late.start + starts + 50)}
    card = dict(late.rows[TARGET], id='card', recording=None, record_lane_owner=None, v3_derived=True, **times)
    late.rows[(*ROWS, 'card')] = {**card, 'external_data': None, **change}
    if outcome == 'sent':
        assert late.send() == 'sent'
    else:
        refused(late, outcome)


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
        (lambda case: case.switches.clear(), 'changed'),
        (lambda case: another(case), 'changed'),
        (lambda case: another_unit(case, 4, 26), 'changed'),  # it has the speech by now
        (lambda case: heard_live(case, (10, 12)), 'has_words'),
        (lambda case: made_by_go(case, 31, 60), 'changed'),  # the files are not linked to this one
    ],
)
def test_everything_is_checked_again_right_before_sending(late, change, outcome):
    late.once_stored(lambda: change(late))
    refused(late, outcome)


@pytest.mark.parametrize(
    'change, outcome',
    [
        (lambda case: case.rows[TARGET].update(is_locked=True), 'restricted'),
        (lambda case: case.rows[('users', UID)].update(private_cloud_sync_enabled=False), 'deleted'),
        (lambda case: case.rows[UNIT].update(recovery_state='held'), 'unfinished'),
        (lambda case: case.switches.clear(), 'changed'),
        (lambda case: made_by_go(case, 29, 60), 'changed'),
    ],
)
@pytest.mark.parametrize(
    'unit, samples',
    [((-5.0, 40.0), voice(30, seed=3)), ((0.0, 24.0), voice(30, seed=3)), ((0.0, 4.0), [0] * 30 * RATE)],
)
def test_everything_is_checked_again_before_the_phone_may_delete(late, unit, samples, change, outcome):
    late.place(7200, unit=unit)
    late.once_stored(lambda: change(late))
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


@pytest.mark.parametrize('unit', [(-5.0, 40.0), (0.0, 4.0)])
@pytest.mark.parametrize(
    'fault, outcome',
    [
        (dict(loses='_omi_'), 'failed'),  # one file name is left out and nothing says so
        (dict(size_delta=-1), 'not_stored'),
        (dict(bad_checksum=True), 'not_stored'),
        (dict(fail_at=1), 'failed'),
    ],
)
def test_nothing_is_accepted_unless_every_original_was_read_back(late, unit, fault, outcome):
    late.place(7200, unit=unit)
    vars(late.bucket).update(fault)
    refused(late, outcome)


@pytest.mark.parametrize(
    'skew, outcome',
    [
        (None, 'clock_unknown'),
        (900.0, 'clock_unknown'),
        (125.0, 'clock_far'),
        (-125.0, 'clock_far'),
        (115.0, 'clock'),
        (-115.0, 'clock'),
        (1.4, 'clock'),
        (-1.4, 'clock'),
    ],
)
def test_a_wrong_or_unknown_phone_clock_keeps_the_refusal(late, skew, outcome):
    refused(late, outcome, skew=skew)
    assert not late.originals() and not late.claims
    assert late.seconds == ({'clock': 26.0, 'refused': 30.0} if outcome == 'clock' else {})
    assert late.send() == 'sent'  # the same files at once, with a good clock


@pytest.mark.parametrize(
    'change, outcome',
    [
        (lambda case: case.rows[TARGET].update(is_locked=True), 'restricted'),
        (lambda case: deleted(case, 'gone', 5), 'deleted'),
        (lambda case: heard_live(case, (10, 12)), 'has_words'),
        (lambda case: another(case, client_device_id='ios_87654321'), 'other_conversation'),
        (lambda case: case.place(7200, unit=(-5.0, 40.0)), 'clock'),  # nothing was missing
    ],
)
def test_the_clock_is_counted_only_when_nothing_else_refuses(late, change, outcome):
    change(late)
    refused(late, outcome, skew=1.4)
    assert not late.originals()


def test_a_repeat_with_a_wrong_clock_keeps_the_refusal_and_the_original(late):
    assert late.send() == 'sent'
    refused(late, 'clock', skew=1.4)
    stored(late)


@pytest.mark.parametrize('skew', [0.9, -0.9])
def test_a_phone_less_than_a_second_off_is_accepted(late, skew):
    assert late.send(skew=skew) == 'sent'
    assert late.go.sent[0].chunks[0].at == late.start + 4


def clocks():
    """What was measured of the phones' clocks: the count of each (side, upper bound), and the sum of each side."""
    (metric,) = record_wal_metrics.phone_clock_seconds.collect()
    counts, sums = Counter(), Counter()
    for sample in metric.samples:
        if sample.name.endswith('_bucket'):
            counts[sample.labels['arrival'], sample.labels['le']] = sample.value
        elif sample.name.endswith('_sum'):
            sums[sample.labels['arrival']] = sample.value
    return counts, sums


@pytest.mark.parametrize('switched_on', [True, False])
@pytest.mark.parametrize(
    'sent, side, first_bucket',
    [
        (dict(skew=-0.3), 'after', '0.5'),
        (dict(skew=-1.7), 'after', '2.0'),
        (dict(skew=-14.0), 'after', '30.0'),
        (dict(skew=-(10.0**9)), 'after', '+Inf'),
        (dict(skew=0.4), 'before', '0.5'),
        (dict(skew=4.0), 'before', '5.0'),
        (dict(skew=45.0), 'before', '+Inf'),
        (dict(skew=None), None, None),
        (dict(sent_at='soon'), None, None),
        (dict(sent_at='nan'), None, None),
    ],
)
def test_the_phone_clock_is_measured_for_every_refusal(late, switched_on, sent, side, first_bucket):
    late.place(7200, ended=300)  # refused for another reason, whatever the clock says
    if not switched_on:
        late.switches.clear()
    counts, sums = clocks()
    assert late.post(**sent).status_code == 409
    bounds = ['0.5', '1.0', '2.0', '5.0', '10.0', '30.0', '+Inf']
    counted = bounds[bounds.index(first_bucket) :] if side else []
    assert clocks()[0] - counts == Counter({(side, bound): 1 for bound in counted})
    if side:
        assert clocks()[1][side] - sums[side] == pytest.approx(min(abs(sent['skew']), 600), abs=0.01)


def test_the_phone_clock_of_an_accepted_upload_is_not_measured(late):
    before = clocks()
    assert late.send(skew=-0.4) == 'sent'
    assert clocks() == before


def test_the_ordinary_retry_succeeds_once_the_file_is_an_hour_old(late, monkeypatch, capsys):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'off')
    monkeypatch.setattr(router, 'archive_mobile_batch_raw_files', lambda *a, **kw: [])
    late.place(1800)
    monkeypatch.setattr(live_upload, '_covered', lambda *a, **kw: False)
    monkeypatch.setattr(live_upload, 'coverage_wait_memo_enabled', lambda: False)
    monkeypatch.setattr(redis_db, 'r', late.redis)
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
def test_old_audio_is_sent_only_where_go_makes_it_quiet(late, monkeypatch, age, v3, outcome):
    late.place(age)
    if not v3:
        monkeypatch.delenv(V3)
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
def test_a_unit_whose_holes_are_unknown_covers_nothing(late, answer):
    late.place(7200, unit=(-5.0, 60.0))

    def load(item, *, read_budget):
        if isinstance(answer, Exception):
            raise answer
        return item.capture_at, [dict(answer, start_frame=0, frames=65 * RATE)]

    late.sources.load_record_source_table = load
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


def forget_links(case):
    """As if the originals had been stored before anybody knew which conversations have this sound."""
    case.claims.clear(), case.go.receipts.clear()
    for row in case.originals().values():
        row['metadata']['conversation_ids'] = json.dumps([CID])


def test_audio_that_only_go_has_is_linked_to_the_session_it_is_in(late):
    late.place(7200, unit=(-300.0, -290.0))
    assert late.send() == 'sent'
    (piece,) = late.go.pieces
    piece.update(state='text', conversation='')  # heard, but its conversation is not written yet
    names = {f"bss_{piece['key']}", go_session.successor_id(f"bss_{piece['key']}")}
    forget_links(late)
    assert late.send() == 'covered'
    (original,) = late.originals().values()
    assert set(json.loads(original['metadata']['conversation_ids'])) == {CID, *names}


@pytest.mark.parametrize('state', ['text', 'working'])
def test_even_a_second_of_the_file_in_a_session_links_it(late, state):
    late.place(7200, unit=(-1.0, 40.0))
    key = 'd' * 64
    piece = dict(key=key, start=late.start - 60, end=late.start + 1.5, state=state, device=PHONE, conversation='')
    late.go.pieces.append(piece)
    assert late.send() == 'covered'
    (original,) = late.originals().values()
    links = {CID, f'bss_{key}', go_session.successor_id(f'bss_{key}')}
    assert set(json.loads(original['metadata']['conversation_ids'])) == links
    erase(late, f'bss_{key}')
    assert not late.originals()


def test_a_file_in_a_row_of_pieces_is_linked_to_every_name_its_session_may_have(late):
    late.place(7200, unit=(-1.0, 40.0))
    names = []
    # Only the second one touches the file, and the last one is a conversation that the person has deleted.
    for letter, start, end in (('c', -160, -100), ('d', -60, 1.5), ('e', 100, 140), ('f', 200, 240)):
        times = dict(start=late.start + start, end=late.start + end)
        late.go.pieces.append(dict(times, key=letter * 64, state='text', device=PHONE, conversation=''))
        names.append(f'bss_{letter * 64}')
    deleted(late, names[-1], FAR)
    assert late.send() == 'covered'
    (original,) = late.originals().values()
    links = {CID, *names[:-1], *map(go_session.successor_id, names)}
    assert set(json.loads(original['metadata']['conversation_ids'])) == links
    erase(late, names[0])
    assert not late.originals()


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


def test_an_endless_row_of_pieces_or_too_many_names_is_refused(late):
    late.place(7200, unit=(-2900.0, -2890.0))

    def row(number):
        return [
            dict(key=f'{n:064}', start=late.start - 50 * n - 40, end=late.start - 50 * n, state='text', device=PHONE)
            | dict(conversation='')
            for n in range(1, number)
        ]

    late.go.pieces = row(28)
    refused(late, 'many_conversations')
    late.claims.clear()
    late.go.pieces = row(150)  # it goes on beyond the two hours that Go is asked about
    refused(late, 'go_unfinished')
    # Inside a conversation of Go's they need no names of their own.
    late.claims.clear()
    late.go.pieces = row(28)
    made_by_go(late, -1450, -40)
    assert late.send() == 'sent'


def test_speech_never_joins_a_session_that_belongs_to_a_live_recording(late):
    late.place(7200, unit=(-300.0, -290.0), ended=-20)  # the recording ended 20 seconds before the file
    piece = dict(key='a' * 64, start=late.start - 90, end=late.start - 60, state='text', device=PHONE, conversation=CID)
    late.go.pieces.append(piece)
    refused(late, 'go_recording')
    late.claims.clear()
    assert late.send((0, np.zeros(30 * RATE))) == 'silent'


def deleted(case, name, start, when=7000):
    """The person deletes a conversation that began ``start`` seconds after the file, ``when`` seconds after it."""
    times = {'deleted_at': at(case.start + when), 'started_at': at(case.start + start)}
    case.rows[(*ROWS[:2], 'deleted_conversations', name)] = times


@pytest.mark.parametrize(
    'start, when, outcome',
    [
        # It may have begun 12 h before the file, and the clock may have been 12 h off either way.
        (5 - 2 * HALF_DAY, 7000, 'deleted'),
        (-5 - 2 * HALF_DAY, 7000, 'sent'),
        (30 + HALF_DAY - 5, 7000, 'deleted'),
        (30 + HALF_DAY + 5, 7000, 'sent'),
        # Deleted before the file's own time.
        (-2 * HALF_DAY + 60, 5 - HALF_DAY, 'deleted'),
        (-2 * HALF_DAY + 60, -5 - HALF_DAY, 'sent'),
    ],
)
def test_anything_deleted_within_twelve_hours_keeps_the_refusal(late, start, when, outcome):
    """The phone's clock may have been wrong while it recorded, and be right again now."""
    late.place(5 * DAY)
    deleted(late, 'gone', start, when)
    if outcome == 'sent':
        assert late.send() == 'sent'
    else:
        refused(late, outcome)
        assert not late.originals()


def test_a_deletion_before_the_files_own_time_leaves_no_new_copy(late):
    late.once_stored(lambda: deleted(late, 'gone', -HALF_DAY, -60))
    refused(late, 'deleted')
    assert not late.originals()


def test_a_repeat_after_a_deletion_before_the_files_own_time_is_refused(late):
    neighbour = made_by_go(late, 140, 200)
    lose_the_answer(late, lambda case: None)
    late.rows.pop((*ROWS, neighbour))
    deleted(late, neighbour, FAR, -60)
    refused(late, 'deleted')
    assert not late.originals()


UNSAID = [
    {'version': 1, 'native_record': True, 'deletions_erase_audio': False},
    {'version': 1, 'native_record': True},  # a workerd from before this answer
    {'version': 1, 'deletions_erase_audio': 'true'},
    {'version': 2, 'deletions_erase_audio': True},
    None,
    go_session.GoAdmissionUnavailable('down'),
    go_session.GoAdmissionRefused('refused'),
]


@pytest.mark.parametrize('answer', UNSAID)
def test_nothing_runs_unless_go_says_that_its_deletions_erase_audio(late, answer):
    said, late.go.settings = late.go.settings, answer
    late.queried.clear()
    refused(late, 'go_deletions')
    assert not {'conversations', 'deleted_conversations'}.intersection(query.name for query in late.queried)
    assert not late.go.asked and not late.originals() and not late.claims and not late.seconds
    late.go.settings = said  # without a stop it goes on by itself
    assert late.send() == 'sent'


STOP = ('ops_kill_switches', 'late_rollover_upload')


@pytest.mark.parametrize('stop', [{'disabled': True}, {'disabled': 'false'}, {'disabled': None}, {}])
def test_a_stop_stays_until_a_person_clears_it(late, stop):
    late.rows[STOP] = stop
    late.queried.clear()
    refused(late, 'stopped')
    late.clock.skip(7200)  # and Go says all along that its deletions erase audio
    refused(late, 'stopped')
    assert not {'conversations', 'deleted_conversations'}.intersection(query.name for query in late.queried)
    assert not late.go.asked and not late.originals() and not late.claims and not late.seconds
    assert late.rows[STOP] == stop
    late.rows[STOP] = {'disabled': False}
    assert late.send() == 'sent'


def test_nothing_runs_while_the_stop_cannot_be_read(late, monkeypatch):
    get = borders.Document.get

    def failing(self, *args, **options):
        if self.path == STOP:
            raise TimeoutError
        return get(self, *args, **options)

    monkeypatch.setattr(borders.Document, 'get', failing)
    refused(late, 'failed')
    assert not late.go.asked and not late.originals() and not late.claims


def test_go_is_asked_once_a_minute_while_its_deletions_erase_audio(late):
    assert late.send() == 'sent'
    late.go.settings = UNSAID[0]
    late.clock.skip(50)
    assert late.send() == 'repeated' and late.go.settings_asked == 1
    late.clock.skip(20)
    refused(late, 'go_deletions')
    assert late.go.settings_asked == 2


def halt(case, by_the_stop):
    if by_the_stop:
        case.rows[STOP] = {'disabled': True}
    else:
        case.go.settings = UNSAID[0]


@pytest.mark.parametrize('by_the_stop', [False, True])
def test_a_setting_of_go_that_changes_before_sending_sends_nothing(late, by_the_stop):
    late.place(7200, unit=(-5.0, 40.0))
    assert late.send() == 'covered'
    late.place(7200)
    late.go.receipts.clear(), late.claims.clear()
    halt(late, by_the_stop)
    late.clock.skip(50)
    late.once_stored(lambda: late.clock.skip(15))
    refused(late, 'changed')


@pytest.mark.parametrize('by_the_stop', [False, True])
@pytest.mark.parametrize('named', [False, True])
def test_what_go_only_marks_as_deleted_erases_no_original(late, named, by_the_stop):
    late.place(7200, unit=(-5.0, 90.0))
    neighbour = made_by_go(late, 10, 60)
    assert late.send() == 'covered'
    late.claims.clear(), late.clock.skip(70)
    halt(late, by_the_stop)
    if named:
        named_conversation_goes(late)
        assert late.post().status_code == 409 and not late.outcome()
    else:
        deleted(late, neighbour, 10)
        refused(late, 'stopped' if by_the_stop else 'go_deletions')
    stored(late)


@pytest.mark.parametrize('named', [False, True])
def test_right_after_the_stop_a_repeat_erases_nothing_either(late, named):
    late.place(7200, unit=(-5.0, 90.0))
    neighbour = made_by_go(late, 10, 60)
    assert late.send() == 'covered'
    late.claims.clear()
    halt(late, by_the_stop=True)
    late.clock.skip(10)  # this process still has its "go on" from the last minute
    if named:
        named_conversation_goes(late)
        assert late.post().status_code == 409
    else:
        deleted(late, neighbour, 10)
        refused(late, 'deleted')
    stored(late)


def test_the_stop_is_read_without_the_retries_of_the_library(late, monkeypatch):
    reads, get = [], borders.Document.get
    monkeypatch.setattr(
        borders.Document,
        'get',
        lambda self, *args, **options: (self.path == STOP and reads.append(options)) or get(self, *args, **options),
    )
    assert late.send() == 'sent'
    assert reads == [{'retry': None, 'timeout': 3}]


@pytest.mark.parametrize(
    'unit, samples', [((-5.0, 40.0), None), ((0.0, 24.0), None), ((0.0, 4.0), np.zeros(30 * RATE)), ((0.0, 4.0), None)]
)
@pytest.mark.parametrize('before', [False, True])
def test_a_deletion_while_the_files_are_stored_leaves_no_new_copy(late, unit, samples, before):
    late.place(7200, unit=(-5.0, 40.0))
    audio = (0, voice(30, seed=3) if samples is None else samples)
    if before:
        assert late.send(audio) == 'covered'
        late.go.receipts.clear(), late.claims.clear()
    late.place(7200, unit=unit)
    late.once_stored(lambda: deleted(late, 'gone', -9))
    refused(late, 'deleted', audio)
    # A copy from before may be all that another conversation has.
    assert len(late.originals()) == before


def test_too_many_new_deletions_to_tell_leave_no_new_copy(late):
    late.once_stored(lambda: [deleted(late, f'gone-{n}', -5 * 3600) for n in range(DELETION_PAGE)])
    refused(late, 'many_conversations')
    assert not late.originals()
    late.claims.clear()
    late.rows.pop((*ROWS[:2], 'deleted_conversations', 'gone-0'))
    refused(late, 'deleted')  # one less, and each of them counts
    assert {query.count for query in late.queried if query.name == 'deleted_conversations'} == {DELETION_PAGE}


@pytest.mark.parametrize('failures, outcome', [(1, 'deleted'), (3, 'failed')])
def test_one_failed_delete_leaves_no_other_copy(late, failures, outcome):
    late.place(7200, unit=(-5.0, 90.0))
    tried = []

    def failing(name):
        tried.append(name)
        if name == tried[0] and tried.count(name) <= failures:
            raise ServiceUnavailable('storage')

    late.once_stored(lambda: deleted(late, 'gone', -9))
    late.bucket.on_delete = failing
    refused(late, outcome, (0, voice(30, seed=3)), (30, voice(30, seed=4)))
    assert [name for name in late.originals()] == (tried[:1] if outcome == 'failed' else [])


def gate(case, state):
    """A deletion of the person takes the account's gate, or gives it back."""
    row = dict(
        schema_version=LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION, uid=UID, kind='audio_conversation_deletion', token='t'
    )
    case.rows[(LEGAL_HOLD_DELETION_GATES_COLLECTION, UID)] = dict(row, state=state, started_at=at(time()))


def the_deletion_still_runs(case, change):
    case.once_stored(lambda: (change(), gate(case, 'running')))


def the_answer_of_the_write_is_lost(case, change):
    def lost():
        case.bucket.after_upload = None
        change()
        raise ServiceUnavailable('timeout')

    case.bucket.after_upload = lost


def the_request_is_cancelled(case, change):
    def cancelled():
        case.bucket.after_upload = None
        change()
        raise asyncio.CancelledError

    case.bucket.after_upload = cancelled


def no_delete_succeeds(case, change):
    def failing(name):
        raise ServiceUnavailable('storage')

    case.once_stored(change)
    case.bucket.on_delete = failing


def left_behind(case, how, change, *audio):
    """A try that ends while a deletion runs, whose list of originals was made before this one was stored."""
    how(case, change)
    try:
        assert case.post(*audio).status_code == 409
    except (asyncio.CancelledError, CancelledError):
        assert how is the_request_is_cancelled
    # The next day.
    case.outcome(), case.claims.clear()
    gate(case, 'completed')
    case.bucket.on_delete = None
    return len(case.originals())


def neighbour_goes(case, name):
    case.rows.pop((*ROWS, name))
    deleted(case, name, 10)


LEFT_BEHIND = [
    the_deletion_still_runs,
    the_answer_of_the_write_is_lost,
    the_request_is_cancelled,
    no_delete_succeeds,
]


@pytest.mark.parametrize('how', LEFT_BEHIND)
def test_what_a_try_left_of_a_deleted_conversation_goes_with_the_next_one(late, how):
    late.place(7200, unit=(-5.0, 90.0))
    files = [(0, voice(30, seed=3)), (30, voice(30, seed=4))]
    neighbour = made_by_go(late, 10, 60)
    assert left_behind(late, how, lambda: neighbour_goes(late, neighbour), *files)
    refused(late, 'deleted', *files)
    assert not late.originals()


def test_what_was_left_goes_even_among_too_many_deletions(late):
    late.place(7200, unit=(-5.0, 40.0))
    neighbour = made_by_go(late, 10, 60)
    assert left_behind(late, the_deletion_still_runs, lambda: neighbour_goes(late, neighbour)) == 1
    for number in range(DELETION_PAGE):
        deleted(late, f'gone-{number}', -5 * 3600)
    refused(late, 'many_conversations')
    assert not late.originals()


def named_conversation_goes(case):
    case.rows[TARGET]['deleted'] = True
    deleted(case, CID, FAR)


@pytest.mark.parametrize('manifest', [False, True])
@pytest.mark.parametrize('row_stays', [False, True])
def test_what_was_left_of_the_named_conversation_itself_goes(late, manifest, row_stays):
    late.manifest = manifest
    late.place(7200, unit=(200.0, 240.0))
    audio = (0, np.zeros(30 * RATE))
    assert left_behind(late, the_deletion_still_runs, lambda: named_conversation_goes(late), audio) == 1
    if not row_stays:
        late.rows.pop(TARGET)
    late.switches.clear()
    before = late.post(audio)
    assert before.status_code == 409 and before.json()['code'].endswith('_privacy_blocked')
    stored(late)
    late.switches.add(SWITCH)
    if row_stays:  # storage fails first, and the answer does not change
        no_delete_succeeds(late, lambda: None)
        after = late.post(audio)
        assert (after.status_code, after.content) == (409, before.content)
        stored(late)
        late.bucket.on_delete = None
    after = late.post(audio)
    assert (after.status_code, after.content) == (409, before.content) and not late.outcome()
    assert not late.originals()


@pytest.mark.parametrize('deletions', [1, DELETION_PAGE])
def test_a_copy_without_a_link_to_a_deleted_conversation_stays(late, deletions):
    late.place(7200, unit=(-5.0, 40.0))
    assert late.send() == 'covered'
    late.claims.clear()
    for number in range(deletions):
        deleted(late, f'gone-{number}', 5)
    refused(late, 'deleted' if deletions == 1 else 'many_conversations')
    stored(late)


def test_an_original_from_before_stays_when_a_try_links_it_to_a_deleted_conversation(late):
    late.place(7200, unit=(-5.0, 40.0))
    assert late.send() == 'covered'
    late.claims.clear()
    neighbour = made_by_go(late, 10, 60)
    late.once_stored(lambda: neighbour_goes(late, neighbour))
    for _ in range(2):
        refused(late, 'deleted')
        late.claims.clear()
        (original,) = stored(late).values()
        assert json.loads(original['metadata']['conversation_ids']) == sorted([CID, neighbour])


def test_a_copy_that_another_upload_links_during_the_erase_stays(late):
    late.place(7200, unit=(-5.0, 40.0))
    neighbour = made_by_go(late, 10, 60)
    assert left_behind(late, no_delete_succeeds, lambda: neighbour_goes(late, neighbour)) == 1
    late.bucket.on_delete = lambda name: storage.link_archive_captures(UID, [name], ['kept'])
    refused(late, 'deleted')
    (original,) = stored(late).values()
    assert 'kept' in json.loads(original['metadata']['conversation_ids'])


def test_a_legal_hold_keeps_what_was_left(late):
    late.place(7200, unit=(-5.0, 40.0))
    neighbour = made_by_go(late, 10, 60)
    assert left_behind(late, no_delete_succeeds, lambda: neighbour_goes(late, neighbour)) == 1
    hold = late.rows[(LEGAL_HOLDS_COLLECTION, UID)] = dict(
        schema_version=LEGAL_HOLD_SCHEMA_VERSION, issuer='admin', active=True
    )
    refused(late, 'failed')
    stored(late)
    late.claims.clear()
    hold['active'] = False
    refused(late, 'deleted')
    assert not late.originals()


def test_a_copy_whose_check_fails_after_the_write_is_erased(late, monkeypatch):
    late.place(7200, unit=(-5.0, 40.0))
    asked = []

    def is_deleted(uid, cid):
        asked.append(cid)
        if len(asked) == 2:
            deleted(late, 'gone', -9)
            raise ServiceUnavailable('database')
        return False

    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', is_deleted)
    refused(late, 'failed')
    assert len(asked) == 2 and not late.originals()


@pytest.mark.parametrize('ordinary', [False, True])
def test_a_deletion_during_the_write_leaves_an_older_original(late, ordinary):
    late.place(7200, unit=(-5.0, 40.0))
    assert late.send() == 'covered'
    ((path, row),) = late.originals().items()
    row['metadata'].update(conversation_id='kept', conversation_ids='["kept"]')
    late.claims.clear()
    late.bucket.on_upload = lambda: deleted(late, CID, 0)
    if ordinary:  # as before this change
        details = {'conversation_id': CID, 'custody_schema': 'audio_custody_v1'}
        with pytest.raises(storage.audio_packs.CaptureDeleted):
            storage.archive_capture_bytes(UID, late.files[0][1], 'raw-sync', late.files[0][0], details)
        assert not late.originals()
    else:
        refused(late, 'failed')
        assert late.originals() == {path: row} and row['metadata']['conversation_ids'] == '["kept"]'


def lose_the_answer(case, how, *audio):
    """Go takes the speech, but the request ends in a refusal."""
    admit = case.go.admit

    def lost(body, options):
        admit(body, options)
        how(case)
        case.go.admit = admit
        raise go_session.GoAdmissionUnavailable('timeout')

    case.go.admit = lost
    assert case.send(*audio) == 'admission_refused' and case.response.status_code == 409
    case.claims.clear()


@pytest.mark.parametrize('offset', [-2 * HALF_DAY, 44 + HALF_DAY])
def test_a_receipt_checks_both_ends_of_a_multi_file_upload(late, offset):
    audio = ((0, voice(30, seed=3)), (40, voice(4, seed=4)))
    lose_the_answer(late, lambda case: deleted(case, 'elsewhere', offset), *audio)
    assert len(stored(late)) == 2
    refused(late, 'receipt_near_deletion', *audio)
    assert len(late.go.sent) == 1
    assert len(stored(late)) == 2


def test_a_deletion_after_go_took_the_speech_leaves_the_original(late):
    lose_the_answer(late, lambda case: deleted(case, 'elsewhere', -5 * 3600))
    stored(late)
    refused(late, 'receipt_near_deletion')
    assert len(late.go.sent) == 1
    stored(late)
    # Simulate corrected timing evidence. The marker stays, but is outside the window.
    deleted(late, 'elsewhere', -2 * HALF_DAY - 1)
    assert late.send() == 'repeated' and late.response.status_code == 202
    assert len(late.go.sent) == 1
    stored(late)


@pytest.mark.parametrize('original', ['erased', 'missed'])
def test_a_repeat_after_the_deletion_of_a_linked_conversation_is_refused(late, original):
    neighbour = made_by_go(late, 140, 200)
    lose_the_answer(late, lambda case: None)
    late.rows.pop((*ROWS, neighbour))
    deleted(late, neighbour, 140)
    if original == 'erased':
        erase(late, neighbour)
    refused(late, 'deleted')
    assert not late.originals()


def session_after_a_piece(case):
    """A session of Go's that starts over 120 s after the file, in one row of pieces with it."""
    for key, start, end in (('a' * 64, 100, 140), ('b' * 64, 200, 240)):
        times = dict(start=case.start + start, end=case.start + end)
        case.go.pieces.append(dict(times, key=key, state='text', device=PHONE, conversation=''))
    return 'bss_' + 'b' * 64


def session_goes(case, name):
    """The person deletes it, and the clean-up of that deletion ends."""
    deleted(case, name, FAR)
    erase(case, name)


def goes_before_the_upload(case, name):
    session_goes(case, name)


def goes_before_the_files_are_stored(case, name):
    """After the first comparison, so the file is linked to it, and the clean-up has not seen the file."""

    def on_upload():
        case.bucket.on_upload = None
        session_goes(case, name)

    case.bucket.on_upload = on_upload
    refused(case, 'deleted')


def goes_and_a_linked_copy_stays(case, name):
    assert left_behind(case, no_delete_succeeds, lambda: deleted(case, name, FAR)) == 1
    refused(case, 'deleted')


@pytest.mark.parametrize(
    'goes', [goes_before_the_upload, goes_before_the_files_are_stored, goes_and_a_linked_copy_stays]
)
def test_a_repeat_keeps_the_original_after_a_session_was_deleted(late, goes):
    session = session_after_a_piece(late)
    goes(late, session)
    assert not late.originals()
    late.claims.clear()
    lose_the_answer(late, lambda case: None)
    for _ in range(3):
        (original,) = stored(late).values()
        links = json.loads(original['metadata']['conversation_ids'])
        # Go may still put the speech into the session after the deleted one.
        assert session not in links and go_session.successor_id(session) in links
        assert late.send() == 'repeated' and late.response.status_code == 202
    assert len(late.go.sent) == 1


def test_speech_that_go_refuses_for_a_deleted_session_is_never_called_done(late):
    session_goes(late, session_after_a_piece(late))

    def admit(body, options):
        raise go_session.AdmissionPrivacyBlocked('410 deleted')

    late.go.admit = admit
    refused(late, 'admission_refused')


@pytest.mark.parametrize('original', ['erased', 'missed'])
def test_an_original_from_before_the_deletion_of_a_session_goes_with_it(late, original):
    session = session_after_a_piece(late)
    lose_the_answer(late, lambda case: None)
    (row,) = stored(late).values()
    assert session in json.loads(row['metadata']['conversation_ids'])
    if original == 'erased':
        session_goes(late, session)
    else:
        deleted(late, session, FAR)
        refused(late, 'deleted')
    assert not late.originals()


@pytest.mark.parametrize('unit, change', [((0.0, 4.0), session_goes), ((-5.0, 40.0), lambda case, _: grow(case))])
def test_an_original_that_goes_or_changes_before_the_answer_is_not_accepted(late, unit, change):
    late.place(7200, unit=unit)
    session = session_after_a_piece(late)
    late.once_stored(lambda: change(late, session))
    refused(late, 'not_stored')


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
    late.bucket.after_upload = lambda: monkeypatch.delenv(V3)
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
    token = sync_record_wait_cache.claim_late_rollover_account(UID)  # another request
    assert late.post().status_code == 409 and late.outcome() == ['account_busy']
    assert len(late.accounts) == 1 and not late.claims and not late.originals() and not late.go.settings_asked
    sync_record_wait_cache.release_late_rollover_account(UID, token)
    assert late_rollover._slots.acquire(blocking=False) and late_rollover._slots.acquire(blocking=False)
    try:
        assert late.post().status_code == 409 and late.outcome() == ['process_busy']
        assert not late.accounts and not late.claims and not late.go.settings_asked
    finally:
        late_rollover._slots.release(2)
    assert late.send() == 'sent'


@pytest.mark.parametrize('hook', ['on_claim', 'on_upload', 'on_list'])
def test_too_slow_an_upload_is_refused_before_anything_is_sent(late, hook):
    def slow():
        late.clock.skip(late_rollover.WORK_SECONDS / (2 if hook == 'on_list' else 1))

    setattr(late if hook == 'on_claim' else late.bucket, hook, slow)
    refused(late, 'slow')


def test_the_time_is_checked_before_each_file_is_stored(late):
    late.place(7200, unit=(-5.0, 90.0))
    late.bucket.after_upload = lambda: late.clock.skip(late_rollover.WORK_SECONDS)
    refused(late, 'slow', (0, voice(30, seed=3)), (30, voice(30, seed=4)))
    assert len(late.originals()) == 1


@pytest.mark.parametrize('seconds, outcome', [(late_rollover.WORK_SECONDS, 'slow'), (0, 'too_large')])
def test_a_manifest_that_takes_too_long_is_slow_and_not_too_large(late, seconds, outcome):
    def load(item, *, read_budget):
        late.clock.skip(seconds)
        raise ArtifactReadLimit('manifest')

    late.sources.load_record_source_table = load
    refused(late, outcome)


def test_the_claim_of_an_account_ends_with_its_request_or_by_itself(late):
    token = sync_record_wait_cache.claim_late_rollover_account(UID)
    assert token and sync_record_wait_cache.claim_late_rollover_account(UID) is None
    (key,) = late.redis.keys()
    assert 0 < late.redis.ttl(key) <= 120 and UID.encode() not in key
    sync_record_wait_cache.release_late_rollover_account(UID, 'of an earlier request')
    assert late.accounts
    late.redis_server.connected = False
    sync_record_wait_cache.release_late_rollover_account(UID, token)  # never raises
    late.redis_server.connected = True
    sync_record_wait_cache.release_late_rollover_account(UID, token)
    assert not late.accounts


def test_an_upload_that_go_gave_up_on_is_kept_by_the_phone(late):
    assert late.send() == 'sent'
    for receipt in late.go.receipts.values():
        receipt['status'] = 'failed'
    refused(late, 'go_failed')


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('fault', [None, 'digest', 'size'])
def test_an_original_counts_only_with_its_own_digest_and_size(late, level, fault):
    late.rows[('users', UID)]['data_protection_level'] = level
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


def test_no_id_or_name_reaches_the_log(late, caplog):
    late.go.answer = MagicMock(side_effect=RuntimeError(f'{UID} {CID}'))
    refused(late, 'failed')
    lines = [record.getMessage() for record in caplog.records if 'late_rollover' in record.getMessage()]
    assert lines == ['event=late_rollover outcome=failed exception_type=RuntimeError']


def test_the_metrics_are_collected():
    for profile in ('cloud_run_gmp_sync.yaml', 'cloud_run_gmp_backend_sync.yaml'):
        config = yaml.safe_load((Path(__file__).resolve().parents[2] / 'deploy' / profile).read_text())
        names = [counter._name + '_total' for counter in (late_rollover.uploads, late_rollover.seconds)]
        names += [record_wal_metrics.phone_clock_seconds._name + part for part in ('_bucket', '_count', '_sum')]
        for name in names:
            for rule in config['spec']['endpoints'][0]['metricRelabeling']:
                if rule['sourceLabels'] == ['__name__']:
                    assert bool(re.fullmatch(rule['regex'], name)) == (rule['action'] == 'keep')


@pytest.mark.parametrize(
    'start,when,stop',
    [
        (-2 * HALF_DAY, 7000, True),
        (-2 * HALF_DAY - 1, 7000, False),
        (30 + HALF_DAY, 7000, True),
        (31 + HALF_DAY, 7000, False),
        (-HALF_DAY, -HALF_DAY, True),
        (-HALF_DAY - 1, -HALF_DAY - 1, False),
    ],
)
def test_mux_boundary_exact(late, start, when, stop):
    late.place(5 * DAY)
    deleted(late, 'gone', start, when)
    if stop:
        refused(late, 'deleted')
        assert not late.originals()
    else:
        assert late.send() == 'sent'
        assert len(late.go.sent) == 1


@pytest.mark.parametrize(
    'offset,stop',
    [(-2 * HALF_DAY, True), (-2 * HALF_DAY - 1, False), (30 + HALF_DAY, True), (31 + HALF_DAY, False)],
)
def test_mux_boundary_old_receipt(late, offset, stop):
    lose_the_answer(late, lambda case: deleted(case, 'elsewhere', offset))
    if stop:
        refused(late, 'receipt_near_deletion')
    else:
        assert late.send() == 'repeated' and late.response.status_code == 202
    assert len(late.go.sent) == 1
    stored(late)
