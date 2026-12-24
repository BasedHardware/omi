"""SCA-10803: a Go upload leaves out only samples proven identical to audio Go still holds."""

import asyncio
from dataclasses import replace
import hashlib
import json
import random
from types import SimpleNamespace

from google.api_core.exceptions import NotFound
from prometheus_client import REGISTRY
import pytest

from config.policy import BatchUnitPolicy
from database.batch_engine_pin import EnginePin
from utils.batch_pipeline import go_session, go_session_intake, go_session_repeats
from utils.batch_pipeline.audio import RATE, audio_unit
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.wal_overlap import pcm

OWNER = 'synthetic-owner'
CONTENT = 'c' * 64
NOW = 1_790_000_000.0


def samples(seconds, seed):
    return random.Random(seed).randbytes(int(seconds * RATE) * 2)


def key(name):
    return hashlib.sha256(name.encode()).hexdigest()


class Held:
    """What workerd lists and what staging holds, for one owner."""

    def __init__(self):
        self.chunks, self.audio, self.rows, self.requests = [], {}, {}, []
        self.fail_read = None

    def add(self, name, start, data, *, conversation=''):
        uri = f'gs://staging/{name}#7'
        self.chunks.append(
            {
                'key': key(name),
                'capture_start': start,
                'capture_end': start + len(data) / 2 / RATE,
                'audio_uri': uri,
                'session': 'bss_' + name,
                'conversation_id': conversation,
            }
        )
        self.audio[uri] = audio_unit(start, data).wav
        if conversation:
            self.rows[conversation] = {'sync_batch_session_id': 'bss_' + name}
        return key(name)

    def listed(self, uid, request):
        self.requests.append(request)
        return [
            c
            for c in self.chunks
            if c['capture_start'] < request['capture_end'] and c['capture_end'] > request['capture_start']
        ]

    def fetch(self, artifacts, item):
        if self.fail_read is not None:
            raise self.fail_read
        return self.audio[item.audio_uri]


@pytest.fixture
def held(monkeypatch):
    state = Held()
    monkeypatch.setattr(go_session, 'repeats', state.listed)
    monkeypatch.setattr(go_session_repeats, 'fetch_session_audio', state.fetch)
    monkeypatch.setattr(go_session_repeats, 'is_session_item', lambda artifacts, item: True)
    monkeypatch.setattr(go_session_repeats.time, 'time', lambda: NOW)
    return state


def repeats(state):
    return go_session_repeats.Repeats(
        OWNER,
        device='phone',
        source='omi',
        locked=False,
        epoch=1,
        generation=0,
        content_id=CONTENT,
        artifacts=lambda: object(),
        conversations=lambda uid, cid: state.rows.get(cid),
    )


def counted(outcome):
    return REGISTRY.get_sample_value('omi_go_batch_repeat_audio_seconds_total', {'outcome': outcome}) or 0.0


def trimmed_seconds():
    return counted('trimmed')


def unsure_seconds():
    return counted('unsure')


def test_resent_file_alone_is_left_out_and_follows_the_held_chunk(held):
    a, b = samples(2, 1), samples(3, 2)
    whole = held.add('A+B', NOW - 600, a + b)
    plan = repeats(held)
    assert plan.trim(audio_unit(NOW - 598, b)) == []
    assert plan.covered == {whole} and plan.trimmed_seconds == 3
    # The lookup asks for the unit's own capture, widened only by the clock slop.
    assert held.requests[0]['capture_start'] == NOW - 599 and held.requests[0]['capture_end'] == NOW - 594


def test_resent_file_with_a_new_one_sends_only_the_new_audio_at_its_true_time(held):
    a, b, c = samples(2, 1), samples(3, 2), samples(1.5, 3)
    whole = held.add('A+B', NOW - 600, a + b)
    plan = repeats(held)
    [tail] = plan.trim(audio_unit(NOW - 598, b + c))
    assert pcm(tail.wav) == c
    assert tail.capture_at == NOW - 595 and tail.duration_seconds == 1.5
    assert plan.covered == {whole}


def test_three_groups_in_a_chain_cover_both_held_pieces(held):
    a, b, c, d = (samples(2, seed) for seed in (1, 2, 3, 4))
    first = held.add('A+B', NOW - 600, a + b)
    second = held.add('C', NOW - 596, c)
    plan = repeats(held)
    [tail] = plan.trim(audio_unit(NOW - 598, b + c + d))
    assert pcm(tail.wav) == d and tail.capture_at == NOW - 594
    assert plan.covered == {first, second}


def test_same_time_but_different_sound_is_kept(held):
    held.add('A+B', NOW - 600, samples(5, 1))
    unit = audio_unit(NOW - 598, samples(3, 9))
    plan = repeats(held)
    assert plan.trim(unit) == [unit] and not plan.covered


def test_nothing_held_in_scope_keeps_the_audio(held):
    # Another device, source, lock or owner is filtered by workerd: it lists nothing.
    unit = audio_unit(NOW - 598, samples(3, 2))
    plan = repeats(held)
    assert plan.trim(unit) == [unit] and not plan.covered
    assert held.requests[0] | {'capture_start': 0, 'capture_end': 0} == {
        'epoch': 1,
        'privacy_generation': 0,
        'source': 'omi',
        'client_device_id': 'phone',
        'is_locked': False,
        'content_id': CONTENT,
        'capture_start': 0,
        'capture_end': 0,
    }


@pytest.mark.parametrize(
    'row',
    [None, {'deleted': True, 'sync_batch_session_id': 'bss_A+B'}, {'sync_merged_into': 'other'}, {'x': 1}],
)
def test_deleted_or_moved_recording_is_no_proof(held, row):
    b = samples(3, 2)
    held.add('A+B', NOW - 600, samples(2, 1) + b, conversation='conversation')
    held.rows['conversation'] = row
    unit = audio_unit(NOW - 598, b)
    plan = repeats(held)
    assert plan.trim(unit) == [unit] and not plan.covered


@pytest.mark.parametrize('failure', [NotFound('gone'), RuntimeError('storage down')])
def test_storage_read_failure_keeps_the_audio(held, failure):
    b = samples(3, 2)
    held.add('A+B', NOW - 600, samples(2, 1) + b)
    held.fail_read = failure
    unit = audio_unit(NOW - 598, b)
    before = unsure_seconds()
    plan = repeats(held)
    assert plan.trim(unit) == [unit] and not plan.covered
    assert unsure_seconds() - before == (0 if isinstance(failure, NotFound) else 3)


def test_lookup_failure_and_foreign_objects_keep_the_audio(held, monkeypatch):
    b = samples(3, 2)
    held.add('A+B', NOW - 600, samples(2, 1) + b)
    unit = audio_unit(NOW - 598, b)
    monkeypatch.setattr(go_session_repeats, 'is_session_item', lambda artifacts, item: False)
    assert repeats(held).trim(unit) == [unit]

    def unavailable(uid, request):
        raise go_session.GoAdmissionUnavailable('down')

    monkeypatch.setattr(go_session, 'repeats', unavailable)
    assert repeats(held).trim(unit) == [unit]


def test_untrusted_clock_is_never_compared(held):
    b = samples(3, 2)
    held.add('A+B', NOW - 600, samples(2, 1) + b)
    unit = replace(audio_unit(NOW - 598, b), recovery_id='guessed')
    assert repeats(held).trim(unit) == [unit] and not held.requests


def test_repeats_reply_is_validated(monkeypatch):
    replies = iter([None, {'version': 1, 'chunks': [{'key': 'x'}]}])
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: next(replies))
    assert go_session.repeats(OWNER, {}) == []  # a workerd without the route
    with pytest.raises(go_session.GoAdmissionUnavailable):
        go_session.repeats(OWNER, {})


# Through the Go admission path: the wire and the receipt.


class Workerd:
    def __init__(self, held):
        self.held, self.posts, self.refuse = held, [], False

    def __call__(self, method, path, uid, body=b'', **kwargs):
        if path == '/internal/batch/session-receipt':
            request = json.loads(body)
            return {'version': 1, **request, 'receipt': None}
        if path == go_session.REPEATS_PATH:
            return {'version': 1, 'chunks': self.held.listed(uid, json.loads(body))}
        assert path == go_session.ADMISSION_PATH
        end = body.index(b',"chunks":[')
        wire = json.loads(body[:end] + b'}')
        chunks = body[end + len(b',"chunks":[') : -2]
        wire['captures'] = [chunk['capture_at'] for chunk in json.loads(b'[' + chunks + b']')]
        self.posts.append(wire)
        if self.refuse and wire.get('covered_keys'):
            raise go_session.GoAdmissionRefused('covered', reason=go_session.AdmissionFailure.INVALID_COVERED_CHANGED)
        return {'version': 1, 'disposition': 'accepted', 'upload_id': go_session.upload_handle(wire['chunk_keys'])}


@pytest.fixture
def edge(monkeypatch, held):
    monkeypatch.setenv('GO_BATCH_SESSION_RECEIPT_LOOKUP', 'on')
    monkeypatch.delenv('BATCH_REPEAT_AUDIO_TRIM_ENABLED', raising=False)
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda _, **__: True)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)
    monkeypatch.setattr(go_session_intake, 'select_intake_route', lambda *args, **kwargs: (None, False, None))
    monkeypatch.setattr(go_session_intake, 'artifacts_for', lambda store: object())
    monkeypatch.setattr(go_session_intake, 'upload_decoder', lambda *args: None)
    monkeypatch.setattr(go_session_repeats, 'conversation_row', lambda uid, cid: held.rows.get(cid))
    from utils.capture import batch_coverage
    from utils.conversations.v3 import triggers

    monkeypatch.setattr(triggers, 'admits_new', lambda *args: False)
    workerd = Workerd(held)
    monkeypatch.setattr(go_session, '_call', workerd)
    units = []
    monkeypatch.setattr(batch_coverage, 'decode_for_intake', lambda paths, maximum, **kwargs: iter(list(units)))

    def admit(platform='ios'):
        return asyncio.run(
            go_session_intake.admit_session_upload(
                OWNER,
                ['upload.bin'],
                None,
                EnginePin('go', 1),
                SimpleNamespace(generation=0),
                WorkItem('seed', OWNER, 0.0, 'intake:pending', 1, Priority.FRESH),
                BatchUnitPolicy(batch_enabled=True),
                'multi',
                'omi',
                'phone',
                False,
                'fresh',
                None,
                intake_context=None,
                store=None,
                vendor_table=False,
                unsupported=False,
                record_owned=False,
                user={},
                content_id=CONTENT,
                client_platform=platform,
            )
        )

    return SimpleNamespace(admit=admit, units=units, workerd=workerd, held=held)


@pytest.mark.parametrize('platform', ['ios', 'android'])
def test_upload_of_only_held_audio_sends_a_receipt_that_follows_it(edge, platform):
    a, b = samples(2, 1), samples(3, 2)
    whole = edge.held.add('A+B', NOW - 600, a + b)
    edge.units.append(audio_unit(NOW - 598, b))
    before = trimmed_seconds()
    response = edge.admit(platform)
    [wire] = edge.workerd.posts
    assert wire['covered_keys'] == [whole] and wire['chunk_keys'] == [whole] and wire['engine_epoch'] == 1
    assert wire['captures'] == []
    assert response.status_code == 202
    body = json.loads(response.body)
    assert body['job_id'] == go_session.upload_handle([whole]) and body['total_segments'] == 1
    assert trimmed_seconds() - before == 3


def test_resent_and_new_file_sends_only_the_new_audio(edge):
    a, b, c = samples(2, 1), samples(3, 2), samples(1, 3)
    whole = edge.held.add('A+B', NOW - 600, a + b)
    edge.units.append(audio_unit(NOW - 598, b + c))
    edge.admit()
    [wire] = edge.workerd.posts
    assert wire['covered_keys'] == [whole] and len(wire['chunk_keys']) == 2
    assert wire['captures'] == [NOW - 595]


def test_held_chunk_gone_at_commit_resends_the_whole_upload(edge):
    b = samples(3, 2)
    edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    edge.units.append(audio_unit(NOW - 598, b))
    edge.workerd.refuse = True
    before = unsure_seconds()
    response = edge.admit()
    covered, whole = edge.workerd.posts
    assert covered['covered_keys'] and 'covered_keys' not in whole and whole['captures'] == [NOW - 598]
    assert response.status_code == 202 and unsure_seconds() - before == 3


def test_kill_switch_off_and_other_platforms_send_everything(edge, monkeypatch):
    b = samples(3, 2)
    edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    edge.units.append(audio_unit(NOW - 598, b))
    edge.admit('macos')
    monkeypatch.setenv('BATCH_REPEAT_AUDIO_TRIM_ENABLED', 'false')
    edge.admit()
    assert not edge.held.requests
    assert all('covered_keys' not in wire and wire['captures'] == [NOW - 598] for wire in edge.workerd.posts)


def test_exact_retry_of_a_trimmed_upload_returns_its_first_receipt(edge, monkeypatch):
    b = samples(3, 2)
    whole = edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    edge.units.append(audio_unit(NOW - 598, b))
    first = json.loads(edge.admit().body)
    receipt = {**first, 'job_id': first['job_id']}
    lookup = edge.workerd.__call__

    def committed(method, path, uid, body=b'', **kwargs):
        if path == '/internal/batch/session-receipt':
            return {'version': 1, **json.loads(body), 'receipt': receipt}
        return lookup(method, path, uid, body, **kwargs)

    monkeypatch.setattr(go_session, '_call', committed)
    requests = len(edge.held.requests)
    assert json.loads(edge.admit().body) == receipt
    assert len(edge.held.requests) == requests and len(edge.workerd.posts) == 1
    assert first['job_id'] == go_session.upload_handle([whole])
