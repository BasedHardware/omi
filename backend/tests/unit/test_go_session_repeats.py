"""SCA-10803: a Go upload leaves out only samples proven identical to audio Go still holds."""

import asyncio
from dataclasses import replace
import hashlib
import json
import random
import struct
from types import SimpleNamespace

from google.api_core.exceptions import NotFound
from prometheus_client import REGISTRY
import pytest

from config.policy import BatchUnitPolicy
from database.batch_engine_pin import EnginePin
from utils.batch_pipeline import go_session, go_session_intake, go_session_repeats
from utils.batch_pipeline.audio import RATE, audio_unit
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.pcm_overlap import pcm
from utils.capture import coverage

OWNER = 'synthetic-owner'
CONTENT = 'c' * 64
NOW = 1_790_000_000.0  # A past capture time: trusted by the clock checks.


def samples(seconds, seed):
    return random.Random(seed).randbytes(int(seconds * RATE) * 2)


def key(name):
    return hashlib.sha256(name.encode()).hexdigest()


class Held:
    """What workerd lists and what staging holds, for one owner."""

    def __init__(self):
        self.chunks, self.audio, self.rows, self.requests = [], {}, {}, []
        self.receipt = None
        self.down: tuple[int, ...] = ()  # Lookups that fail, by position.
        self.staged_here = True
        self.speech = 60.0  # The sounds here are noise, so tests say how much speech a leftover has.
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
        if len(self.requests) - 1 in self.down:
            raise go_session.GoAdmissionUnavailable('down')
        if self.receipt is not None:
            return [], self.receipt
        return [
            c
            for c in self.chunks
            if c['capture_start'] < request['capture_end'] and c['capture_end'] > request['capture_start']
        ], None

    def admitted(self, *pieces, committed=True):
        """The receipt workerd lists for a retry; a piece is (key, start, end, complete)."""
        names = ('key', 'capture_start', 'capture_end', 'complete')
        self.receipt = {'committed': committed, 'chunks': [dict(zip(names, piece)) for piece in pieces]}

    def inspect(self, item, wav):
        return None, None, [{'start': 0.0, 'end': self.speech}] if self.speech else []

    def fetch(self, artifacts, item):
        if self.fail_read is not None:
            raise self.fail_read
        return self.audio[item.audio_uri]


@pytest.fixture
def held(monkeypatch):
    state = Held()
    monkeypatch.setattr(go_session, 'repeats', state.listed)
    monkeypatch.setattr(go_session_repeats, 'fetch_session_audio', state.fetch)
    monkeypatch.setattr(go_session_repeats, 'is_session_item', lambda artifacts, item: state.staged_here)
    monkeypatch.setattr(go_session_repeats, 'inspect_audio', state.inspect)
    monkeypatch.setattr(go_session_repeats, 'conversation_row', lambda uid, cid: state.rows.get(cid))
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
        conversations=go_session_repeats.conversation_row,
    )


def counted(outcome):
    return REGISTRY.get_sample_value('omi_go_batch_repeat_audio_seconds_total', {'outcome': outcome}) or 0.0


def trimmed_seconds():
    return counted('trimmed')


def unsure_seconds():
    return counted('unsure')


def sent_whole(reason):
    labels = {'component': 'audio_custody', 'from_mode': 'trim_repeats', 'to_mode': 'send_whole'}
    return REGISTRY.get_sample_value('omi_fallback_total', {**labels, 'reason': reason, 'outcome': 'degraded'}) or 0.0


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
    before, fallbacks = unsure_seconds(), sent_whole('unavailable')
    plan = repeats(held)
    assert plan.trim(unit) == [unit] and not plan.covered
    assert unsure_seconds() - before == (0 if isinstance(failure, NotFound) else 3)
    assert sent_whole('unavailable') - fallbacks == (0 if isinstance(failure, NotFound) else 1)


def test_lookup_failure_and_foreign_objects_keep_the_audio(held):
    b = samples(3, 2)
    held.add('A+B', NOW - 600, samples(2, 1) + b)
    unit = audio_unit(NOW - 598, b)
    held.staged_here = False
    assert repeats(held).trim(unit) == [unit]
    held.staged_here, held.down = True, (1,)
    assert repeats(held).trim(unit) == [unit]


def test_untrusted_clock_is_never_compared(held):
    b = samples(3, 2)
    held.add('A+B', NOW - 600, samples(2, 1) + b)
    unit = replace(audio_unit(NOW - 598, b), recovery_id='guessed')
    plan = repeats(held)
    assert plan.trim(unit) == [unit] and not plan.covered


def test_repeats_reply_is_validated(monkeypatch):
    piece = {'key': key('a'), 'capture_start': 1.0, 'capture_end': 2, 'complete': True}
    purged = {**piece, 'capture_start': None, 'capture_end': None}
    good = {'committed': True, 'chunks': [piece, purged]}
    bad = [
        {'chunks': [{'key': 'x'}]},
        {'chunks': [purged]},
        {'chunks': [], 'receipt': {'chunks': []}},
        {'chunks': [], 'receipt': {'committed': True, 'chunks': [{**piece, 'complete': None}]}},
        {'chunks': [], 'receipt': {'committed': True, 'chunks': [{**piece, 'capture_end': None}]}},
    ]
    replies = iter([None, {'chunks': [], 'receipt': good}, *bad])
    monkeypatch.setattr(go_session, '_call', lambda *a, **k: (reply := next(replies)) and {'version': 1, **reply})
    assert go_session.repeats(OWNER, {}) == ([], None)  # a workerd without the route
    assert go_session.repeats(OWNER, {}) == ([], good)
    for _ in bad:
        with pytest.raises(go_session.GoAdmissionUnavailable):
            go_session.repeats(OWNER, {})


# Through the Go admission path: the wire and the receipt.


class Workerd:
    def __init__(self, held):
        self.held, self.posts, self.refuse, self.receipt = held, [], False, None

    def __call__(self, method, path, uid, body=b'', **kwargs):
        if path == '/internal/batch/session-receipt':
            request = json.loads(body)
            return {'version': 1, **request, 'receipt': self.receipt}
        if path == go_session.REPEATS_PATH:
            chunks, receipt = self.held.listed(uid, json.loads(body))
            return {'version': 1, 'chunks': chunks, 'receipt': receipt}
        assert path == go_session.ADMISSION_PATH
        end = body.index(b',"chunks":[')
        wire = json.loads(body[:end] + b'}')
        chunks = body[end + len(b',"chunks":[') : -2]
        chunks = json.loads(b'[' + chunks + b']')
        wire['captures'] = [chunk['capture_at'] for chunk in chunks]
        self.posts.append(wire)
        if self.refuse and wire.get('covered_keys'):
            raise go_session.GoAdmissionRefused('covered', reason=go_session.AdmissionFailure.INVALID_COVERED_CHANGED)
        return {'version': 1, 'disposition': 'accepted', 'upload_id': go_session.upload_handle(wire['chunk_keys'])}


@pytest.fixture
def edge(monkeypatch, held, tmp_path):
    monkeypatch.setenv('GO_BATCH_SESSION_RECEIPT_LOOKUP', 'on')
    monkeypatch.delenv('BATCH_REPEAT_AUDIO_TRIM_ENABLED', raising=False)
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda _, **__: True)
    monkeypatch.delenv('GO_BATCH_SESSION_UID_ALLOWLIST', raising=False)
    monkeypatch.setattr(go_session_intake, 'select_intake_route', lambda *args, **kwargs: (None, False, None))
    monkeypatch.setattr(go_session_intake, 'artifacts_for', lambda store: object())
    from utils.capture import batch_coverage
    from utils.conversations.v3 import triggers

    monkeypatch.setattr(triggers, 'admits_new', lambda *args: False)
    workerd = Workerd(held)
    monkeypatch.setattr(go_session, '_call', workerd)
    units, decode = [], batch_coverage.decode_for_intake

    def decoded(paths, maximum, **kwargs):  # The real decoder reads the upload unless a test names the units.
        return iter(list(units)) if units else decode(paths, maximum, **kwargs)

    monkeypatch.setattr(batch_coverage, 'decode_for_intake', decoded)
    upload = tmp_path / f'audio_phone_pcm16_16000_1_fs160_{int(NOW - 598)}.bin'

    def admit(platform='ios', audio=b'', device='phone', context=None):
        frames = (audio[at : at + 320] for at in range(0, len(audio), 320))
        upload.write_bytes(b''.join(struct.pack('<I', len(frame)) + frame for frame in frames))
        return asyncio.run(
            go_session_intake.admit_session_upload(
                OWNER,
                [str(upload)],
                None,
                EnginePin('go', 1),
                SimpleNamespace(generation=0),
                WorkItem('seed', OWNER, 0.0, 'intake:pending', 1, Priority.FRESH),
                BatchUnitPolicy(batch_enabled=True),
                'multi',
                'omi',
                device,
                False,
                'fresh',
                None,
                intake_context=context,
                store=None,
                vendor_table=False,
                unsupported=False,
                record_owned=False,
                user={},
                content_id=CONTENT,
                client_platform=platform,
            )
        )

    return SimpleNamespace(
        admit=admit, units=units, workerd=workerd, held=held, directory=tmp_path, filename=upload.name
    )


@pytest.mark.parametrize('platform', ['ios', 'android'])
def test_unbound_phone_recording_reuses_held_audio_with_a_recording_id(edge, platform):
    b = samples(3, 2)
    whole = edge.held.add('A+B', NOW - 600, samples(2, 1) + b, conversation='live')
    response = edge.admit(platform, audio=b, context={'recording_session_id': 'phone-recording'})
    [wire] = edge.workerd.posts
    assert wire['captures'] == [] and wire['covered_keys'] == [whole]
    assert json.loads(response.body)['job_id'] == go_session.upload_handle([whole])


@pytest.mark.parametrize('mode, cohort', [('shadow', '0'), ('shadow', '100'), ('serve', '0')])
def test_phone_frame_claims_do_not_disable_comparison_unless_the_ledger_serves(edge, monkeypatch, mode, cohort):
    monkeypatch.setenv(coverage.FLAG, mode)
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE_SERVE_PERCENT', cohort)
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE_SERVE_UID_SHA256S', '')
    monkeypatch.setattr(coverage.store, 'read', lambda *_: [])
    monkeypatch.setattr(coverage.store, 'read_shared', lambda *_: [])
    b, c = samples(3, 2), samples(4, 3)
    whole = edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    claim = {
        'capture_root': '00000000-0000-4000-8000-000000000001',
        'clock_epoch': 1,
        'source_frame_start': 200,
        'frame_count': 700,
        'rate_hz': RATE,
        'codec': 'pcm16',
        'channel': 'mono',
    }
    context = {'capture_evidence_claims': {edge.filename: claim}}
    assert edge.admit(audio=b + c, context=context).status_code == 202
    [wire] = edge.workerd.posts
    if mode == 'serve' or cohort == '100':
        assert wire['captures'] == [NOW - 598] and 'covered_keys' not in wire
        return
    tail = key_of(audio_unit(NOW - 595, c))
    assert wire['captures'] == [NOW - 595] and wire['chunk_keys'] == sorted([whole, tail])
    edge.held.admitted((whole, NOW - 600, NOW - 595, True), (tail, NOW - 595, NOW - 591, False))
    edge.held.audio.clear()
    assert edge.admit(audio=b + c).status_code == 202
    assert edge.workerd.posts[-1] == wire


@pytest.mark.parametrize(
    'extra', [{}, {'capture_clock_policy': 'estimated'}, {'capture_source_conversation_id': 'old'}]
)
def test_recording_id_never_proves_a_match_or_overrides_a_recovery_clock(edge, extra):
    b = samples(3, 2)
    edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    incoming = b if extra else samples(3, 3)
    edge.units.append(audio_unit(NOW - 598, incoming))
    edge.admit(context={'recording_session_id': 'phone-recording', **extra})
    [wire] = edge.workerd.posts
    assert wire['chunk_keys'] == [key_of(edge.units[0])] and 'covered_keys' not in wire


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
    before, fallbacks = unsure_seconds(), sent_whole('revision_changed')
    response = edge.admit()
    covered, whole = edge.workerd.posts
    assert covered['covered_keys'] and 'covered_keys' not in whole and whole['captures'] == [NOW - 598]
    assert response.status_code == 202 and unsure_seconds() - before == 3
    assert sent_whole('revision_changed') - fallbacks == 1


def test_kill_switch_off_and_other_platforms_send_everything(edge, monkeypatch):
    b = samples(3, 2)
    edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    edge.units.append(audio_unit(NOW - 598, b))
    edge.admit('macos')
    monkeypatch.setenv('BATCH_REPEAT_AUDIO_TRIM_ENABLED', 'false')
    edge.admit()
    assert all('covered_keys' not in wire and wire['captures'] == [NOW - 598] for wire in edge.workerd.posts)


def test_exact_retry_of_a_trimmed_upload_returns_its_first_receipt(edge):
    b = samples(3, 2)
    whole = edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    edge.units.append(audio_unit(NOW - 598, b))
    first = json.loads(edge.admit().body)
    edge.workerd.receipt = first
    requests = len(edge.held.requests)
    assert json.loads(edge.admit().body) == first
    assert len(edge.held.requests) == requests and len(edge.workerd.posts) == 1
    assert first['job_id'] == go_session.upload_handle([whole])


def key_of(unit):
    return go_session.chunk_key(OWNER.encode(), unit.wav, unit.capture_at)


@pytest.mark.parametrize('switch', ['on', 'trim off', 'receipt lookup off', 'no device'])
def test_retry_is_cut_by_its_receipt_without_the_stored_audio(edge, monkeypatch, switch):
    b, c = samples(3, 2), samples(1, 3)
    whole = edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    edge.units.append(audio_unit(NOW - 598, b + c))
    edge.admit()
    tail = key_of(audio_unit(NOW - 595, c))
    edge.held.admitted((whole, NOW - 600, NOW - 595, True), (tail, NOW - 595, NOW - 594, False))
    edge.held.audio.clear()  # The older piece's audio has expired; it is not needed.
    if switch == 'trim off':
        monkeypatch.setenv('BATCH_REPEAT_AUDIO_TRIM_ENABLED', 'false')
    if switch == 'receipt lookup off':
        monkeypatch.setenv('GO_BATCH_SESSION_RECEIPT_LOOKUP', 'off')
    retry = {'platform': None, 'device': None} if switch == 'no device' else {}
    assert edge.admit(**retry).status_code == 202
    first, again = edge.workerd.posts
    assert again['chunk_keys'] == first['chunk_keys'] == sorted([whole, tail])
    assert again['covered_keys'] == [whole] and again['captures'] == [NOW - 595]


@pytest.mark.parametrize('committed', [True, False])
def test_retry_of_an_upload_sent_whole_stays_whole(edge, committed):
    b = samples(3, 2)
    edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    unit = audio_unit(NOW - 598, b)
    edge.units.extend([unit, audio_unit(NOW - 400, samples(1, 5))])
    edge.held.admitted(*((key_of(u), u.capture_at, u.capture_at + u.duration_seconds, False) for u in edge.units[:1]))
    edge.held.receipt['committed'] = committed
    if committed:
        edge.units.pop()
    edge.admit()
    [wire] = edge.workerd.posts
    assert 'covered_keys' not in wire and wire['captures'] == [u.capture_at for u in edge.units]


def test_retry_waits_when_its_receipt_needs_audio_this_decode_did_not_make(edge):
    unit = audio_unit(NOW - 598, samples(3, 2))
    edge.units.append(unit)
    edge.held.admitted((key('other cut'), NOW - 598, NOW - 595, False))
    response = edge.admit()
    assert response.status_code == 503 and not edge.workerd.posts
    # Finished or purged, the piece needs no audio, and the retry gets its receipt.
    edge.held.admitted((key('other cut'), NOW - 598, NOW - 595, True), (key('purged'), None, None, True))
    assert edge.admit().status_code == 202
    [wire] = edge.workerd.posts
    assert wire['captures'] == [] and wire['covered_keys'] == sorted([key('other cut'), key('purged')])


def test_receipt_that_arrives_while_the_upload_is_cut_makes_the_phone_retry(edge, monkeypatch):
    """The phone retried while its first attempt was still running, and that attempt committed in between."""
    b, c = samples(3, 2), audio_unit(NOW - 400, samples(1, 5))
    whole = edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    edge.units.extend([audio_unit(NOW - 598, b), c])

    def listed(uid, request):
        reply = edge.held.listed(uid, request)
        edge.held.admitted((whole, NOW - 600, NOW - 595, True), (key_of(c), NOW - 400, NOW - 399, False))
        return reply

    monkeypatch.setattr(go_session, 'repeats', listed)
    assert edge.admit().status_code == 503 and not edge.workerd.posts
    assert edge.admit().status_code == 202
    [wire] = edge.workerd.posts
    assert wire['covered_keys'] == [whole] and wire['captures'] == [NOW - 400]


def test_retry_does_not_send_a_purged_piece_again(held):
    """B was only covered and its recording is deleted. The phone still sends B and C, each as its own unit."""
    b, c = audio_unit(NOW - 900, samples(3, 2)), audio_unit(NOW - 500, samples(3, 3))
    held.admitted((key_of(b), None, None, True), (key_of(c), NOW - 500, NOW - 497, False))
    plan = repeats(held)
    assert list(plan.prepare(iter([b, c]))) == [c]
    assert plan.covered == {key_of(b)} and not plan.unfinished


def test_unit_with_a_guessed_clock_still_asks_for_the_receipt(held):
    unit = replace(audio_unit(NOW - 598, samples(3, 2)), recovery_id='guessed')
    held.admitted((key_of(unit), NOW - 598, NOW - 595, False))
    plan = repeats(held)
    assert list(plan.prepare(iter([unit]))) == [unit]
    assert len(held.requests) == 1 and not plan.covered and not plan.unfinished


@pytest.mark.parametrize('failing', [0, 1])
def test_after_a_failed_lookup_the_rest_goes_whole_without_asking_again(held, failing):
    b = samples(3, 2)
    held.add('A+B', NOW - 600, samples(2, 1) + b)
    held.down = (failing,)
    units = [audio_unit(NOW - 900 + 10 * i, samples(1, 7 + i)) for i in range(2)] + [audio_unit(NOW - 598, b)]
    plan = repeats(held)
    assert list(plan.prepare(iter(units))) == units and not plan.covered
    assert len(held.requests) == failing + 1


def test_resend_decodes_the_upload_again_and_leaves_no_file(edge):
    b = samples(3, 2)
    edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    edge.workerd.refuse = True
    response = edge.admit(audio=b)
    covered, whole = edge.workerd.posts
    assert covered['covered_keys'] and covered['captures'] == []
    assert 'covered_keys' not in whole and whole['captures'] == [NOW - 598]
    assert whole['chunk_keys'] == [key_of(audio_unit(NOW - 598, b))]
    assert response.status_code == 202 and list(edge.directory.iterdir()) == []


def test_upload_whose_files_cannot_be_kept_is_sent_whole_but_its_retry_is_still_cut(edge, monkeypatch):
    b, c = samples(3, 2), samples(1, 3)
    whole = edge.held.add('A+B', NOW - 600, samples(2, 1) + b)

    def refused(*args):
        raise OSError('no links here')

    monkeypatch.setattr(go_session_repeats.os, 'link', refused)
    assert edge.admit(audio=b + c).status_code == 202
    edge.held.admitted(
        (whole, NOW - 600, NOW - 595, True), (key_of(audio_unit(NOW - 595, c)), NOW - 595, NOW - 594, False)
    )
    assert edge.admit(audio=b + c).status_code == 202
    first, retry = edge.workerd.posts
    assert 'covered_keys' not in first and first['captures'] == [NOW - 598]
    assert retry['covered_keys'] == [whole] and retry['captures'] == [NOW - 595]
    assert list(edge.directory.iterdir()) == []


def test_retry_with_an_early_clock_keeps_its_first_time(held):
    # The decoder places it by the time of receipt, which differs on each attempt.
    unit = replace(audio_unit(1_000.0, samples(3, 2)), stored_capture_at=NOW)
    first = go_session.chunk_key(OWNER.encode(), unit.wav, NOW - 86_400)
    held.admitted((key('same length'), NOW - 90_000, NOW - 89_997, False), (first, NOW - 86_400, NOW - 86_397, False))
    held.receipt['chunks'][0]['complete'] = True
    plan = repeats(held)
    assert list(plan.prepare(iter([unit]))) == [replace(unit, stored_capture_at=NOW - 86_400)]
    assert plan.covered == {key('same length')} and not plan.unfinished


@pytest.mark.parametrize('speech, whole', [(0.0, False), (0.5, True), (1.99, True), (2.0, False)])
def test_leftover_with_too_little_speech_keeps_the_unit_whole(edge, speech, whole):
    # By itself a vendor route (under 2 s) or a GPU recovery (under 1 s) would drop it as silent.
    b, c = samples(5, 2), samples(3, 3)
    edge.held.speech = speech
    edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    edge.units.append(audio_unit(NOW - 598, b + c))
    before = counted('short')
    edge.admit()
    [wire] = edge.workerd.posts
    assert wire['captures'] == ([NOW - 598] if whole else [NOW - 593]) and ('covered_keys' not in wire) == whole
    assert counted('short') - before == (8 if whole else 0)


@pytest.fixture
def limits(monkeypatch):
    """Shrink the upload limits so that small audio reaches them."""

    def shrink(**values):
        for name, value in values.items():
            monkeypatch.setattr(go_session, name, value)

    return shrink


def test_too_many_covered_chunks_send_the_upload_whole(edge, limits):
    limits(MAX_UPLOAD_CHUNKS=3)
    for i in range(4):  # Four held chunks inside two units: four covered keys, one more than an upload may name.
        edge.held.add(f'held-{i}', NOW - 600 + i, samples(1, 50 + i))
    pairs = [samples(1, 50) + samples(1, 51), samples(1, 52) + samples(1, 53)]
    edge.units.extend([audio_unit(NOW - 600, pairs[0]), audio_unit(NOW - 598, pairs[1])])
    edge.admit()
    [wire] = edge.workerd.posts
    assert 'covered_keys' not in wire and wire['captures'] == [NOW - 600, NOW - 598]


def test_too_many_new_pieces_send_the_upload_whole(edge, limits):
    limits(MAX_UPLOAD_CHUNKS=1)
    middle = samples(1, 2)
    edge.held.add('middle', NOW - 597, middle)
    unit = audio_unit(NOW - 598, samples(1, 1) + middle + samples(1, 3))  # Two new pieces around the held one.
    edge.units.append(unit)
    edge.admit()
    [wire] = edge.workerd.posts
    assert 'covered_keys' not in wire and wire['captures'] == [NOW - 598]


def test_trimmed_upload_that_needs_two_requests_goes_whole(edge, limits):
    # Its first part would fix the trimmed receipt before the second part is known to be accepted.
    b = samples(3, 2)
    edge.held.add('A+B', NOW - 600, samples(2, 1) + b)
    others = [audio_unit(NOW - 400 + 100 * i, samples(4, 10 + i)) for i in range(2)]
    edge.units.extend([audio_unit(NOW - 598, b + samples(1, 3)), *others])
    limits(ENVELOPE_BYTES=2048, MAX_ADMISSION_BYTES=200_000)  # One 4 s unit fits.
    assert edge.admit().status_code == 202
    assert all('covered_keys' not in wire for wire in edge.workerd.posts)
    assert [wire['captures'] for wire in edge.workerd.posts] == [[NOW - 598], [NOW - 400], [NOW - 300]]


def test_one_request_limit_counts_the_metadata_too(limits):
    wav = b'x' * 3000
    limits(MAX_ADMISSION_BYTES=go_session.ENVELOPE_BYTES + 4500)
    for spans, fits in ((1, True), (100, False)):
        upload = go_session.Upload(OWNER)
        try:
            upload.add(wav, NOW, 'gpu', {'vendor_spans': [{'start': 0.0, 'end': 1.0}] * spans})
            assert upload.fits_one_request() is fits
        finally:
            upload.close()
