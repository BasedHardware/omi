"""SCA-11601 PR-5: the default-off, read-only Record parity probe."""

import asyncio
import hashlib
import io
import json
import threading
import wave

import httpx
import pytest

from config import go_batch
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
                    lambda r: sources[r['path']],
                    self.walk,
                    protection,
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
        (GoAdmissionRefused(reason=AdmissionFailure.FORBIDDEN), 'go_refused', True),
        (GoAdmissionUnavailable(reason=AdmissionFailure.CONNECT), 'error', False),
    ],
)
def test_refusals_are_counted_by_closed_cause(probe, refusal, outcome, timed):
    probe.refusal = refusal
    before = prepared()
    assert probe.compare() == [(outcome, 'standard', 'short')]
    assert prepared() == before + int(timed)


@pytest.mark.parametrize('tag', ['record_busy', 'record_timeout', 'record_inventory', 'unknown-private-text'])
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
    # A different listing is not proof that permits a live claim to hand back.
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
        shadow.start(OWNER, pending, current, probe.chunks, probe.units, {}, None, None, 'standard')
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
            OWNER, pending, current, probe.chunks, probe.units, {}, lambda r: sources[r['path']], None, 'standard'
        )
        assert not entered.is_set()  # start() returned before any I/O
        while not entered.is_set():
            await asyncio.sleep(0.001)
        release.set()
        await asyncio.gather(*(asyncio.all_tasks() - {asyncio.current_task()}))

    before = counts()
    asyncio.run(run())
    assert counts()['match', 'standard', 'short'] == before['match', 'standard', 'short'] + 1
