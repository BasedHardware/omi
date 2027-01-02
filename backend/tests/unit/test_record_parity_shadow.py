"""SCA-11601 PR-5: the default-off, read-only Record parity probe."""

import asyncio
import hashlib
import io
import json
import threading
import wave
from types import SimpleNamespace

import httpx
import pytest

from config import go_batch
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from database.legal_holds import LegalHoldAuthorityUnavailable
from utils.batch_pipeline import go_session, record_parity_shadow as shadow
from utils.batch_pipeline.go_transport import AdmissionFailure, GoAdmissionRefused, GoAdmissionUnavailable

LIVE = 'GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED'
OWNER, CID, PATH = 'owner-secret', 'conversation-secret', 'chunks/object-secret'
BASE = 1700000000.0
RATE = 16000


def wav(pcm):
    out = io.BytesIO()
    with wave.open(out, 'wb') as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(RATE)
        writer.writeframes(pcm)
    return out.getvalue()


def ref(pcm, start_frame=0, path=PATH, offset=0, frames=None):
    return {
        'bucket': 'b',
        'path': path,
        'generation': 1,
        'pcm_sha256': hashlib.sha256(pcm).hexdigest(),
        'start_frame': start_frame,
        'offset_frame': offset,
        'frames': len(pcm) // 2 - offset if frames is None else frames,
    }


class Counter:
    """The shared Redis counter."""

    def __init__(self, started=0):
        self.started, self.keys, self.error = started, [], None

    def incr(self, key):
        if self.error:
            raise self.error
        self.keys.append(key)
        self.started += 1
        return self.started


@pytest.fixture(autouse=True)
def counter(monkeypatch):
    result = Counter()
    monkeypatch.setattr(shadow.redis_db, 'request_deadline_redis_client', lambda: result)
    monkeypatch.setattr(shadow, '_capped', threading.Event())
    return result


@pytest.fixture
def probe(monkeypatch):
    """Two 4-frame sources, split by Python into two units and by workerd into 6-frame units."""
    monkeypatch.setattr(shadow, 'UNIT_FRAMES', 6)
    monkeypatch.setattr(shadow, 'session_log_configured', lambda: True)
    monkeypatch.delenv(LIVE, raising=False)
    first, second = bytes(range(8)), bytes(range(8, 16))
    sources = {PATH: first, PATH + '2': second}
    pcm = first + second
    posts = []

    class Probe:
        base = BASE
        go_pcm = pcm
        refusal = None
        chunks = [
            {'timestamp': BASE, 'path': PATH, 'generation': 1, 'bucket': 'b'},
            {'timestamp': BASE + 4 / RATE, 'path': PATH + '2', 'generation': 1, 'bucket': 'b'},
        ]
        units = [(BASE, 4 / RATE, [ref(first)]), (BASE + 4 / RATE, 4 / RATE, [ref(second, path=PATH + '2')])]
        walked = None
        allowed = None  # How many fence checks pass before the recording is deleted.
        reads = 0

        def fence(self):
            if self.allowed == 0:
                raise BatchPrivacyBlocked('conversation_deleted')
            if self.allowed is not None:
                self.allowed -= 1

        def read(self, ref):
            self.reads += 1
            return sources[ref['path']]

        def workerd(self, method, path, uid, body=None, **kwargs):
            wire = json.loads(body)
            posts.append((method, path, wire))
            if self.refusal:
                raise self.refusal
            revision = wire['record_source']['revision']
            parts = [self.go_pcm[i : i + 12] for i in range(0, len(self.go_pcm), 12)]
            starts = [self.base + i * 6 / RATE for i in range(len(parts))]
            return {
                'source_digest': 'd' * 64,
                'chunk_keys': [go_session.chunk_key(OWNER.encode(), wav(p), at) for p, at in zip(parts, starts)],
                'record_ranges': [{'start': at, 'end': at + 1, 'revision': revision} for at in starts],
            }

        def walk(self, placed):
            assert self.walked is not None, 'unexpected second walk'
            assert [c['timestamp'] for c in placed] == [c['span']['start'] for c in self.chunks]
            return iter(self.walked)

        def compare(self, protection='standard', current=None):
            row = {'record_lane_owner': 'batch_live_v1', 'record_upload_revision': 3, 'language': 'en'}
            pending = {'privacy_generation': 4, 'conversation_id': CID, 'record_snapshot': {'language': 'en'}}

            async def run():
                shadow.start(
                    OWNER,
                    pending,
                    {**row, **(current or {})},
                    self.chunks,
                    self.units,
                    {'inventory': 'i' * 64, 'strict_overlap': False, 'snapshot': 1, 'current': 1},
                    self.read,
                    self.walk,
                    protection,
                    self.fence,
                )
                await asyncio.gather(*(asyncio.all_tasks() - {asyncio.current_task()}))

            before = counts()
            asyncio.run(run())
            assert shadow._slot.acquire(blocking=False), 'slot leaked'
            shadow._slot.release()
            after = counts()
            return [key for key in after for _ in range(int(after[key] - before[key]))]

    result = Probe()
    result.posts = posts
    monkeypatch.setattr(go_session, '_call', result.workerd)
    return result


def counts():
    return {
        (o, p, b): shadow.COMPARED.labels(o, p, b)._value.get()
        for o in shadow.OUTCOMES
        for p in ('standard', 'enhanced')
        for b in ('short', 'long')
    }


def prepared(protection='standard', bucket='short'):
    return sum(b.get() for b in shadow.PREPARE_SECONDS.labels(protection, bucket)._buckets)


@pytest.mark.parametrize(
    'raw,percent',
    [('shadow:1', 1), ('shadow:25', 25), ('shadow:100', 100)]
    + [(raw, 0) for raw in (None, '', 'false', 'true', 'shadow', 'shadow:', 'shadow:0', 'shadow:05', 'shadow:101')]
    + [(raw, 0) for raw in ('shadow:-1', 'shadow:5.5', 'shadow:5 ', 'SHADOW:5', 'shadow:true', 'shadow:5\n', '5')],
)
def test_one_switch_is_off_live_or_shadow_and_never_two_of_them(monkeypatch, raw, percent):
    monkeypatch.delenv(LIVE, raising=False)
    if raw is not None:
        monkeypatch.setenv(LIVE, raw)
    assert go_batch.record_parity_sample_percent() == percent
    # The live route, its claim and its commit stay closed for every value but the exact "true".
    assert go_batch.declared_server_batch_native_record_enabled() is (raw == 'true')


def test_sampling_follows_the_percent(monkeypatch):
    records = [f'record-{i}' for i in range(2000)]
    for raw, low, high in (('false', 0, 0), ('true', 0, 0), ('shadow:10', 120, 280), ('shadow:100', 2000, 2000)):
        monkeypatch.setenv(LIVE, raw)
        assert low <= sum(map(shadow.sampled, records)) <= high


def test_unit_bytes_and_key_match_workerd():
    pcm = bytes([1, 0, 2, 0])
    assert shadow.wav_header(len(pcm)) + pcm == wav(pcm)
    # The same constant is asserted by TestRecordPrepareOnly in backend-go/cmd/workerd.
    assert go_session.chunk_key(b'owner', wav(pcm), 1700000000.5) == (
        'b238d2cb4f03f532609adb4f1e01d234131e3488de2c56bbcc3f5bc67a9febb4'
    )


@pytest.mark.parametrize('protection', ['standard', 'enhanced'])
def test_equal_audio_matches_across_different_unit_cuts(probe, protection):
    before = prepared(protection)
    assert probe.compare(protection) == [('match', protection, 'short')]
    assert prepared(protection) == before + 1


def test_thirty_minutes_is_long(probe):
    probe.units = [(BASE, 900, probe.units[0][2]), (BASE + 900, 900, probe.units[1][2])]
    assert [bucket for _, _, bucket in probe.compare()] == ['long']


def test_every_request_is_a_prepare_and_nothing_private_is_logged(probe, caplog):
    with caplog.at_level('DEBUG'):
        probe.compare()
        probe.go_pcm = b'\xff' * 16
        probe.compare()
        probe.refusal = ValueError(f'{OWNER} {CID} {PATH}')
        probe.compare()
    assert len(probe.posts) == 3
    for method, path, wire in probe.posts:
        assert (method, path) == ('POST', go_session.ADMISSION_PATH)
        assert wire['record_source']['prepare'] is True
        assert not {'chunks', 'chunk_keys', 'record_ranges', 'finish', 'total_files'} & set(wire)
    assert 'outcome=error type=ValueError' in caplog.text
    assert not any(secret in caplog.text for secret in (OWNER, CID, PATH))


@pytest.mark.parametrize('go_pcm', [b'\xff' * 16, bytes(range(14)), bytes(range(16)) + b'\0\0'])
def test_different_samples_or_length_is_a_pcm_mismatch(probe, go_pcm):
    probe.go_pcm = go_pcm
    assert probe.compare() == [('pcm_mismatch', 'standard', 'short')]


def test_go_accepting_a_hole_is_a_pcm_mismatch(probe):
    start, duration, refs = probe.units[1]
    probe.units = [probe.units[0], (start + 1, duration, refs)]
    assert probe.compare() == [('pcm_mismatch', 'standard', 'short')]


def with_exact_starts(probe, starts):
    probe.chunks = [{**c, 'span': {'start': at}} for c, at in zip(probe.chunks, starts)]
    probe.base = starts[0]


def test_same_samples_on_the_exact_clock_is_rounding(probe):
    with_exact_starts(probe, [BASE + 0.0004, BASE + 0.0004 + 4 / RATE])
    assert probe.compare() == [('clock_rounding', 'standard', 'short')]


def test_a_cut_moved_by_name_rounding_is_walked_again_on_the_exact_clock(probe):
    with_exact_starts(probe, [BASE, BASE + 4 / RATE + 0.0001])
    # On the rounded names Python dropped one overlapping frame.
    exact = probe.units
    probe.units = [exact[0], (BASE + 4 / RATE, 3 / RATE, [ref(bytes(range(8, 16)), path=PATH + '2', offset=1)])]
    probe.walked = exact
    assert probe.compare() == [('clock_rounding', 'standard', 'short')]
    probe.go_pcm = b'\xff' * 16
    assert probe.compare() == [('pcm_mismatch', 'standard', 'short')]


@pytest.mark.parametrize(
    'refusal,outcome,timed',
    [
        (GoAdmissionRefused(reason=AdmissionFailure.HTTP, rejection='record_busy'), 'go_busy', False),
        (GoAdmissionRefused(reason=AdmissionFailure.HTTP, rejection='record_timeout'), 'go_timeout', True),
        (GoAdmissionUnavailable(reason=AdmissionFailure.TIMEOUT), 'go_timeout', True),
        (
            GoAdmissionUnavailable(reason=AdmissionFailure.HTTP, rejection='record_inventory'),
            'inventory_mismatch',
            True,
        ),
        (GoAdmissionUnavailable(reason=AdmissionFailure.HTTP), 'go_refused', True),
        (GoAdmissionUnavailable(reason=AdmissionFailure.HTTP, rejection='privacy_unavailable'), 'error', False),
        (GoAdmissionRefused(reason=AdmissionFailure.FORBIDDEN), 'go_refused', True),
        (GoAdmissionUnavailable(reason=AdmissionFailure.CONNECT), 'error', False),
        (go_session.AdmissionPrivacyBlocked(), 'fenced', False),
    ],
)
def test_refusals_are_counted_by_closed_cause(probe, refusal, outcome, timed):
    probe.refusal = refusal
    before = prepared()
    assert probe.compare() == [(outcome, 'standard', 'short')]
    assert prepared() == before + int(timed)


@pytest.mark.parametrize(
    'tag', ['record_busy', 'record_timeout', 'record_inventory', 'privacy_unavailable', 'unknown-private-text']
)
def test_only_closed_workerd_tags_reach_the_caller(monkeypatch, tag):
    from contextlib import nullcontext

    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://worker.invalid', 'worker'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 's' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda *a: 'test')
    reply = httpx.Response(503, headers={'X-Omi-Session-Rejection': tag})
    monkeypatch.setattr(go_session.httpx, 'stream', lambda *a, **k: nullcontext(reply))
    with pytest.raises(GoAdmissionUnavailable) as error:
        go_session._call('POST', go_session.ADMISSION_PATH, OWNER, b'{}', byok=False)
    assert error.value.rejection == ('' if tag.startswith('unknown') else tag)
    # A different listing or an unread authority is not proof that permits a live claim to hand back.
    assert isinstance(error.value, GoAdmissionRefused) is (tag in ('record_busy', 'record_timeout'))


@pytest.mark.parametrize(
    'current', [{'uses_custom_stt': True}, {'record_audio_partial': True}, {'discarded': True}, {'deleted': True}]
)
def test_recordings_the_live_route_would_never_send_are_not_read(probe, current):
    assert probe.compare(current=current) == [] and probe.posts == []


def test_one_comparison_at_a_time(probe):
    assert shadow._slot.acquire(blocking=False)
    try:
        before = counts()
        pending = {'privacy_generation': 4, 'conversation_id': CID}
        current = {'record_lane_owner': 'batch_live_v1', 'record_upload_revision': 3, 'language': 'en'}
        shadow.start(OWNER, pending, current, probe.chunks, probe.units, {}, None, None, 'standard', None)
        assert counts() == before and probe.posts == []
    finally:
        shadow._slot.release()


def test_a_read_in_progress_never_blocks_the_loop(probe, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    answer = probe.workerd

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return answer(*args, **kwargs)

    monkeypatch.setattr(go_session, '_call', slow)
    pending = {'privacy_generation': 4, 'conversation_id': CID}
    current = {'record_lane_owner': 'batch_live_v1', 'record_upload_revision': 3, 'language': 'en'}

    async def run():
        sources = {PATH: bytes(range(8)), PATH + '2': bytes(range(8, 16))}
        shadow.start(
            OWNER,
            pending,
            current,
            probe.chunks,
            probe.units,
            {},
            lambda r: sources[r['path']],
            None,
            'standard',
            lambda: None,
        )
        assert not entered.is_set()  # start() returned before any I/O
        while not entered.is_set():
            await asyncio.sleep(0.001)
        release.set()
        await asyncio.gather(*(asyncio.all_tasks() - {asyncio.current_task()}))

    before = counts()
    asyncio.run(run())
    assert counts()['match', 'standard', 'short'] == before['match', 'standard', 'short'] + 1


@pytest.mark.parametrize('allowed,posts,reads', [(0, 0, 0), (1, 1, 0), (2, 1, 1)])
def test_a_deletion_stops_prepare_and_every_later_read(probe, caplog, allowed, posts, reads):
    """Deleted before prepare, between prepare and the reread, and between two objects."""
    probe.allowed = allowed
    with caplog.at_level('DEBUG'):
        assert probe.compare() == [('fenced', 'standard', 'short')]
    assert (len(probe.posts), probe.reads) == (posts, reads)
    assert not any(secret in caplog.text for secret in (OWNER, CID, PATH))


def test_a_deletion_stops_the_second_walk_before_its_next_object(probe):
    with_exact_starts(probe, [BASE, BASE + 4 / RATE + 0.0001])
    exact = probe.units
    probe.units = [exact[0], (BASE + 4 / RATE, 3 / RATE, [ref(bytes(range(8, 16)), path=PATH + '2', offset=1)])]
    walked = []

    def walk(placed):
        for chunk, unit in zip(iter(placed), exact):
            walked.append(chunk['path'])
            yield unit

    probe.walk = walk
    probe.allowed = 4  # Prepare, both rereads, then the first walked object.
    assert probe.compare() == [('fenced', 'standard', 'short')]
    assert walked == [PATH] and probe.reads == 2


def test_an_unreadable_authority_reads_nothing(probe):
    def unavailable():
        raise RuntimeError('authority unavailable')

    probe.fence = unavailable
    assert probe.compare() == [('error', 'standard', 'short')]
    assert probe.posts == [] and probe.reads == 0


def test_the_cap_is_shared_and_stops_every_later_read(probe, counter, monkeypatch):
    monkeypatch.setenv(LIVE, 'shadow:100')
    counter.started = shadow.MAX_RECORDS - 1  # Started by other processes.
    assert probe.compare() == [('match', 'standard', 'short')]
    posts, reads = len(probe.posts), probe.reads
    probe.allowed = 0  # The cap answers before the privacy authority is asked.
    assert probe.compare() == [('cap_reached', 'standard', 'short')]
    assert (len(probe.posts), probe.reads) == (posts, reads)
    assert set(counter.keys) == {shadow.CAP_KEY}
    # This process now offers nothing, and does not ask Redis again.
    started = []
    monkeypatch.setattr(shadow, 'start', lambda *a, **k: started.append(a))
    shadow.offer(None, {'record_content_id': 'c'}, {}, [], [], [], None, None, False, None)
    assert started == [] and counter.started == shadow.MAX_RECORDS + 1


def test_an_unreadable_cap_reads_nothing(probe, counter):
    counter.error = ConnectionError('redis unavailable')
    assert probe.compare() == [('error', 'standard', 'short')]
    assert probe.posts == [] and probe.reads == 0 and not shadow._capped.is_set()


USER, CARD, GONE = f'users/{OWNER}', f'users/{OWNER}/conversations/{CID}', f'users/{OWNER}/deleted_conversations/{CID}'
PRIVACY, WIPE = f'batch_pipeline_privacy/{privacy_owner_key(OWNER)}', f'account_deletions/{OWNER}'
HOLD = f'legal_holds/{OWNER}'
KEPT = {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}


class Documents:
    def __init__(self, rows, path=''):
        self.rows, self.path = rows, path

    def collection(self, name):
        return Documents(self.rows, f'{self.path}/{name}'.strip('/'))

    document = collection

    def get(self, **_):
        row = self.rows.get(self.path)
        return SimpleNamespace(exists=row is not None, to_dict=lambda: row, update_time=None)


@pytest.mark.parametrize(
    'changed',
    [
        {GONE: {'conversation_id': CID}},
        {CARD: {**KEPT, 'deleted': True}},
        {
            CARD: {**KEPT, 'deleted': True, 'sync_merged_into': 'survivor'},
            f'users/{OWNER}/conversations/survivor': KEPT,
        },
        {CARD: {**KEPT, 'discarded': True}},
        {CARD: {**KEPT, 'private_cloud_sync_enabled': False}},
        {CARD: None},
        {USER: {'private_cloud_sync_enabled': False}},
        {USER: {'data_protection_level': 'e2ee'}},
        {USER: None},
        {PRIVACY: {'generation': 5}},
        {PRIVACY: {'generation': 4, 'purging': True}},
        {WIPE: {'wipe_status': 'pending'}},
        {HOLD: {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}},
        {CARD: {**KEPT, 'legal_hold': True}},
        {USER: {'legal_hold': True}},
        {USER: {'legal_hold_active': True}},
    ],
)
def test_the_fence_reads_the_live_authority_every_time(changed):
    rows = {USER: {'data_protection_level': 'enhanced'}, CARD: KEPT, PRIVACY: {'generation': 4}}
    store = SimpleNamespace(client=Documents(rows))
    check = shadow.privacy_fence(store, {'owner_id': OWNER, 'conversation_id': CID, 'privacy_generation': 4})
    check()
    rows.update(changed)
    with pytest.raises(BatchPrivacyBlocked):
        check()


@pytest.mark.parametrize(
    'hold,refusal',
    [
        ({'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': False}, None),
        ({'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': 'yes'}, LegalHoldAuthorityUnavailable),
        ({'schema_version': 'legal_hold.v1', 'issuer': 'someone', 'active': False}, LegalHoldAuthorityUnavailable),
    ],
)
def test_a_released_hold_permits_and_a_malformed_one_does_not(hold, refusal):
    """The malformed hold is not BatchPrivacyBlocked, so it counts as ``error``, as workerd's does."""
    rows = {USER: {'data_protection_level': 'enhanced'}, CARD: KEPT, PRIVACY: {'generation': 4}, HOLD: hold}
    store = SimpleNamespace(client=Documents(rows))
    check = shadow.privacy_fence(store, {'owner_id': OWNER, 'conversation_id': CID, 'privacy_generation': 4})
    if refusal is None:
        check()
    else:
        with pytest.raises(refusal):
            check()
