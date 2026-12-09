"""Packet-hash WAL coverage verdict (SCA-5807): identity diff, then shadow/enforce/off on the strict path."""

import hashlib
from types import SimpleNamespace

import pytest

from database.record_wal_handoff import HandoffConflict
from utils.batch_pipeline import live_upload, record_lease_append, record_wal_metrics, record_wal_packet_diff as pd
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
from utils.batch_pipeline.record_wal_alignment import Packet

TICKS = 960  # 20 ms at 48 kHz


def _check(_ceiling):
    return 2


def _packets(labels, start=1_000 * 48_000):
    """One Opus-sized packet per label; equal labels are byte-identical packets (silence/DTX)."""
    return [
        Packet(hashlib.sha256(label.encode()).hexdigest(), TICKS, start + i * TICKS, 40)
        for i, label in enumerate(labels)
    ]


def _speech(prefix, count):
    return [f'{prefix}{i}' for i in range(count)]


def _diff(files, runs):
    return pd.diff([(name, 0, wal) for name, wal in files], runs, _check)


# --- the verdict ---------------------------------------------------------------------------


def test_every_packet_present_live_is_matched():
    labels = _speech('a', 30)
    result = _diff([('w1.bin', _packets(labels))], [_packets(labels)])
    assert result.state == 'matched'
    assert result.matched_seconds == pytest.approx(30 * 0.02)
    assert (result.unmatched_seconds, result.unmatched_runs) == (0.0, {})


def test_interior_hole_is_partial_and_names_the_exact_run():
    labels = _speech('a', 30)
    live = _packets(labels)
    wal = _packets(labels)
    # Live lost nothing in time, but packets 12..14 carry different bytes from the phone's copy.
    for index in (12, 13, 14):
        wal[index] = Packet(hashlib.sha256(f'x{index}'.encode()).hexdigest(), TICKS, wal[index].start, 40)
    result = _diff([('w1.bin', wal)], [live])
    assert result.state == 'partial'
    assert result.unmatched_runs == {'w1.bin': ((12, 3),)}
    assert result.unmatched_seconds == pytest.approx(0.06)
    assert result.matched_seconds == pytest.approx(27 * 0.02)


def test_missing_tail_is_partial():
    labels = _speech('a', 30)
    result = _diff([('w1.bin', _packets(labels))], [_packets(labels[:20])])
    assert result.state == 'partial'
    assert result.unmatched_runs == {'w1.bin': ((20, 10),)}


def test_repeated_digest_packets_match_only_along_the_anchored_diagonal():
    labels = _speech('a', 8) + ['silence'] * 25 + _speech('b', 8)
    result = _diff([('w1.bin', _packets(labels))], [_packets(labels)])
    assert result.state == 'matched'
    # A WAL made only of repeated packets has no anchor, so it can never match.
    silent = ['silence'] * 25
    assert _diff([('w1.bin', _packets(silent))], [_packets(silent)]).state == 'unmatched'


def test_silence_beyond_the_live_copy_is_not_matched():
    # Live kept only 5 of the phone's 25 silent packets and then stopped.
    wal = _speech('a', 8) + ['silence'] * 25
    live = _speech('a', 8) + ['silence'] * 5
    result = _diff([('w1.bin', _packets(wal))], [_packets(live)])
    assert result.state == 'partial'
    assert result.unmatched_runs == {'w1.bin': ((13, 20),)}


def test_ambiguous_anchor_never_matches():
    labels = _speech('a', 10)
    # The same speech appears twice in live custody: no unique placement exists.
    live = [_packets(labels), _packets(labels, start=2_000 * 48_000)]
    result = _diff([('w1.bin', _packets(labels))], live)
    assert result.state == 'unmatched'
    assert result.matched_seconds == 0.0
    assert result.unmatched_runs == {'w1.bin': ((0, 10),)}


def test_two_files_cannot_claim_the_same_live_packets():
    labels = _speech('a', 10)
    result = _diff([('w1.bin', _packets(labels)), ('w2.bin', _packets(labels))], [_packets(labels)])
    assert result.state == 'partial'
    assert result.unmatched_runs == {'w2.bin': ((0, 10),)}


def test_no_live_packets_and_unsupported_files():
    labels = _speech('a', 10)
    assert _diff([('w1.bin', _packets(labels))], []).state == 'no_live_packets'
    assert _diff([('w1.bin', _packets(labels)), ('w2.pcm', [])], [_packets(labels)]).state == 'unsupported'


@pytest.mark.parametrize(
    'error, deadline, state',
    [
        (ArtifactReadLimit('artifact read deadline'), 0.0, 'timed_out'),
        (ArtifactReadLimit('artifact object limit'), float('inf'), 'over_limit'),
        (HandoffConflict('native owner context changed'), float('inf'), 'authority_refused'),
        (OSError('staged file missing'), float('inf'), 'check_failed'),
    ],
)
def test_read_failures_degrade_to_a_named_state_without_raising(monkeypatch, error, deadline, state):
    def refused(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(pd.authority_reads, 'authority', refused)
    budget = pd.ArtifactReadBudget(deadline, 1, 1)
    assert pd.verdict(['w.bin'], 'u', 'c', 'omi', 'd', object(), budget).state == state


def test_enforce_rechecks_the_live_objects_behind_a_match(monkeypatch):
    labels = _speech('a', 10)
    rechecked = []

    def inventory(_uid, _cid, _alternate, _budget, *, versions):
        versions.append('pack-1')
        return [_packets(labels)], True

    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, {}))
    monkeypatch.setattr(pd, 'read_staged_packets', lambda *_args, **_kwargs: [('w.bin', 0, _packets(labels))])
    monkeypatch.setattr(pd, 'read_manifest_inventory', inventory)
    monkeypatch.setattr(pd, 'recheck_manifest_inventory', lambda versions, _budget: rechecked.append(list(versions)))
    budget = pd.ArtifactReadBudget(float('inf'), 1, 1)
    assert pd.verdict(['w.bin'], 'u', 'c', 'omi', 'd', object(), budget).state == 'matched'
    assert rechecked == []
    assert pd.verdict(['w.bin'], 'u', 'c', 'omi', 'd', object(), budget, True).state == 'matched'
    assert rechecked == [['pack-1']]

    def moved(_versions, _budget):
        raise RuntimeError('generation changed')

    monkeypatch.setattr(pd, 'recheck_manifest_inventory', moved)
    assert pd.verdict(['w.bin'], 'u', 'c', 'omi', 'd', object(), budget, True).state == 'check_failed'


# --- the strict path -----------------------------------------------------------------------


class _Tx:
    def __init__(self, rows):
        self.rows = rows

    def get(self, kind, key):
        return dict(self.rows.get((kind, key), {}))

    def put(self, kind, key, value):
        self.rows[(kind, key)] = value

    def check_privacy(self, *_args):
        return None


class _Store:
    def __init__(self):
        self.rows = {('content', 'u1/record'): {'job_id': 'bp_record', 'dispatch_protocol': 'batch_v1'}}

    def run(self, function):
        return function(_Tx(self.rows))


@pytest.fixture
def strict(monkeypatch):
    """A registered record whose decoded PCM comparison always fails, as it does in production."""
    memo: set[str] = set()
    verdicts: list[str] = []
    order: list[str] = []

    async def noop(*_args, **_kwargs):
        return None

    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '100')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_WAIT_MEMO', 'true')
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: False)
    monkeypatch.setattr(record_lease_append, 'retain_upload', noop)
    monkeypatch.setattr(record_lease_append, 'rearm_partial', noop)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _store: object())
    pcm = SimpleNamespace(covered=False)

    def covered(*_args):
        order.append('pcm')
        return pcm.covered

    monkeypatch.setattr(live_upload, '_covered', covered)
    monkeypatch.setattr(live_upload, '_upload_identity', lambda _paths: (1, 100))
    monkeypatch.setattr(live_upload, 'cached_coverage_wait', lambda key: key in memo)
    monkeypatch.setattr(live_upload, 'remember_coverage_wait', memo.add)
    monkeypatch.setattr(
        live_upload,
        'durable_status',
        lambda _store, _uid, job_id: {
            'job_id': job_id,
            'status': 'completed',
            'total_files': 1,
            'total_segments': 1,
            'poll_after_ms': 0,
            'lane': 'record',
        },
    )

    def answer(state):
        def verdict(*_args):
            verdicts.append(state)
            order.append('diff')
            return pd.PacketDiff(state)

        monkeypatch.setattr(pd, 'verdict', verdict)

    store = _Store()

    async def upload():
        return await live_upload._answer_registered_upload(
            store, 'u1', 'c1', 'wal', ['w.bin'], 'omi', 'd1', {}, 'record', {}, [{'segment_id': 's1'}], None
        )

    async def upload_as(**changes):
        args = dict(prior={}, device='d1', envelope_allowed=True) | changes
        return await live_upload._answer_registered_upload(
            store,
            'u1',
            'c1',
            'wal',
            ['w.bin'],
            'omi',
            args['device'],
            {},
            'record',
            args['prior'],
            [{'segment_id': 's1'}],
            None,
            envelope_allowed=args['envelope_allowed'],
        )

    return SimpleNamespace(
        answer=answer,
        upload=upload,
        upload_as=upload_as,
        verdicts=verdicts,
        memo=memo,
        store=store,
        order=order,
        pcm=pcm,
    )


def _count(mode, state):
    return record_wal_metrics.packet_diff.labels(mode, state)._value.get()


def _pcm_count(state, pcm):
    return record_wal_metrics.packet_diff_pcm.labels(state, pcm)._value.get()


async def test_shadow_counts_the_verdict_and_keeps_the_503(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('matched')
    before = _count('shadow', 'matched')
    response = await strict.upload()
    assert response.status_code == 503
    assert ('content', 'u1/wal') not in strict.store.rows
    assert _count('shadow', 'matched') == before + 1
    assert strict.verdicts == ['matched']
    # The PCM check's decode removes the staged files, so the diff has to read them first.
    assert strict.order == ['diff', 'pcm']


async def test_shadow_counts_what_the_pcm_check_answered_beside_the_verdict(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('unmatched')
    strict.pcm.covered = True
    before = _pcm_count('unmatched', 'covered')
    assert (await strict.upload()).status_code == 202
    assert _pcm_count('unmatched', 'covered') == before + 1


async def test_enforce_match_answers_without_the_pcm_check(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('matched')
    assert (await strict.upload()).status_code == 202
    assert strict.order == ['diff']


async def test_enforce_miss_still_gets_the_pcm_check(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('partial')
    strict.pcm.covered = True
    assert (await strict.upload()).status_code == 202
    assert strict.order == ['diff', 'pcm']


@pytest.mark.parametrize('changes', [{'device': None}, {'envelope_allowed': False}])
async def test_enforce_never_releases_a_copy_outside_its_scope(strict, monkeypatch, changes):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('matched')
    assert (await strict.upload_as(**changes)).status_code == 503
    assert strict.verdicts == []


async def test_enforce_answers_a_match_like_proven_coverage(strict, monkeypatch):
    # A miss memoized before enforcement must not answer without the diff running.
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('partial')
    assert (await strict.upload()).status_code == 503
    assert strict.memo, 'shadow memoizes the miss under the plain key'
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('matched')
    response = await strict.upload()
    assert response.status_code == 202
    assert strict.store.rows[('content', 'u1/wal')]['record_content_id'] == 'record'
    assert strict.verdicts == ['partial', 'matched']


@pytest.mark.parametrize('state', ['timed_out', 'check_failed'])
async def test_enforce_does_not_memoize_a_miss_after_a_retryable_state(strict, monkeypatch, state):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer(state)
    response = await strict.upload()
    assert response.status_code == 503
    assert not strict.memo
    assert response.retry_coverage is None, 'a coverage ticket would stop the phone uploading again'
    strict.answer('matched')
    assert (await strict.upload()).status_code == 202


@pytest.mark.parametrize(
    'state', ['partial', 'unmatched', 'no_live_packets', 'unsupported', 'over_limit', 'authority_refused']
)
async def test_enforce_keeps_the_503_for_anything_but_matched(strict, monkeypatch, state):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer(state)
    assert (await strict.upload()).status_code == 503
    assert ('content', 'u1/wal') not in strict.store.rows
    # The negative is memoized under the enforce key: the retry answers without a second diff.
    assert (await strict.upload()).status_code == 503
    assert strict.verdicts == [state]


@pytest.mark.parametrize('mode', ['off', 'bogus'])
async def test_off_does_no_packet_work(strict, monkeypatch, mode):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', mode)

    def forbidden(*_args, **_kwargs):
        raise AssertionError('packet diff read in off mode')

    monkeypatch.setattr(pd, 'read_staged_packets', forbidden)
    monkeypatch.setattr(pd, 'read_manifest_inventory', forbidden)
    monkeypatch.setattr(pd.authority_reads, 'authority', forbidden)
    assert (await strict.upload()).status_code == 503


async def test_mode_is_off_outside_backend_sync_and_outside_the_cohort(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    strict.answer('matched')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '0')
    assert (await strict.upload()).status_code == 503
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '100')
    monkeypatch.setenv('K_SERVICE', 'backend')
    assert (await strict.upload()).status_code == 503
    assert strict.verdicts == []


async def test_busy_slot_skips_and_counts(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('matched')
    before = _count('shadow', 'skipped_busy')
    assert pd._slot.acquire(blocking=False)
    try:
        assert (await strict.upload()).status_code == 503
    finally:
        pd._slot.release()
    assert _count('shadow', 'skipped_busy') == before + 1
    assert strict.verdicts == []
    assert strict.memo, 'shadow changes nothing: the PCM miss is memoized as today'


async def test_the_slot_is_free_again_after_a_verdict(strict, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    strict.answer('matched')
    await strict.upload()
    assert pd._slot.acquire(blocking=False)
    pd._slot.release()
