from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import struct
from types import SimpleNamespace

from google.api_core.exceptions import NotFound
from google.cloud.firestore import DELETE_FIELD
import pytest

from config import conversations_v3
from database import _client, archive_links, legal_holds
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import recording_parts as parts
from utils.other import recording_part_storage


def cut(sounds):
    packets = [struct.pack('<I', 1) + bytes([s]) for s in sounds]
    frames = (
        {'codec': 'pcm16', 'frame_size': 160},
        b''.join(packets),
        list(range(0, len(sounds) * 5 + 1, 5)),
        list(range(1, len(sounds) + 2)),
        [bytes([s]) for s in sounds],
    )
    cuts = [dict(id=str(i), first=i, limit=i + 1) for i in range(len(sounds))]
    return parts.split('owner', 'job', frames, cuts, lambda pcm: bool(any(pcm)))


@pytest.mark.parametrize(
    'sounds,expected',
    [([0], ['silent']), ([1, 0], ['original_stored', 'silent']), ([1, 2, 3], ['original_stored'] * 3)],
)
def test_private_parts(sounds, expected):
    manifest, payloads = cut(sounds)
    objects = {}
    events = []

    def write(part, raw):
        assert events == ['pending']
        objects[part['id']] = raw
        return objects[part['id']]

    parts.persist(manifest, payloads, lambda: events.append('pending'), write, lambda: events.append('stored'))
    assert events == ['pending', 'stored']
    receipt = parts.disposition('job', manifest)
    assert receipt['parts'] == expected and receipt['status'] != 'completed'
    assert set(objects) == {str(i) for i, sound in enumerate(sounds) if sound}
    if 0 in sounds:
        assert receipt['reason_code'] == 'silent'
    if len(sounds) == 3:
        del objects['1']
        assert set(objects) == {'0', '2'}


@pytest.mark.parametrize('change', ['drop', 'reorder', 'alter', 'error', 'crash', 'delete'])
def test_no_receipt_for_failed_copy(change):
    frames = ({'codec': 'pcm16', 'frame_size': 1}, b'abcdef', [0, 2, 4, 6], [1, 2, 3, 4], [b'a', b'b', b'c'])
    manifest, payloads = parts.split('owner', 'job', frames, [dict(id='a', first=0, limit=3)], bool)
    records = []

    def write(part, raw):
        assert records == [part['path']]
        if change in ('error', 'crash'):
            raise OSError()
        return dict(drop=raw[:-2], reorder=raw[2:] + raw[:2], alter=b'xx' + raw[2:], delete=raw)[change]

    def commit():
        if change == 'delete':
            raise ValueError()
        records.append('receipt')

    with pytest.raises((ValueError, OSError)):
        parts.persist(manifest, payloads, lambda: records.append(manifest[0]['path']), write, commit)
    assert records == [manifest[0]['path']]


def test_expiry_rechecks_and_holds_uncovered():
    manifest, _ = cut([1, 2, 3])
    now = datetime.now(timezone.utc)
    erased = []
    proof = parts.review(manifest, {}, now, lambda p: p['id'] != '2', erased.append)
    assert not erased
    assert parts.review(manifest, proof, now + timedelta(days=6), lambda p: p['id'] != '2', erased.append) == proof
    checks = iter([True, False, True, True, False])
    parts.review(manifest, proof, now + timedelta(days=7), lambda p: next(checks), erased.append)
    assert erased == [manifest[1]]


def test_missing_end_refuses():
    with pytest.raises(KeyError):
        parts.recording_window('deleted', dict(started_at=datetime.now(timezone.utc)))


def test_only_long_uncovered_speech(monkeypatch):
    manifest = [dict(id='a', path='p', start=100, end=140)]
    payloads = {'a': (b'', bytes(40 * 32000), [dict(start=0, end=10), dict(start=12, end=37)])}
    monkeypatch.setattr(parts, 'transcription_gaps', lambda *args: [(100, 120), (122, 140)])
    assert parts.speech_cuts(None, 'u', manifest, payloads, 'omi', 'phone') == [(122, bytes(15 * 32000))]


NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)


def review_rows(monkeypatch, count):
    """Due rows ``0..count-1``, oldest first, each with one covered part that is past its seven days."""
    part = dict(id='a', path='raw-mobile-batch/u/x', start=1, end=2)
    row = dict(state='stored', parts=[part], covered_ids=['a'], proof={'a': NOW - timedelta(days=8)}, review_at=NOW)
    client = StrictFirestore({('users', f'u{i}', parts.COLLECTION, 'job'): dict(row) for i in range(count)})
    refs = [
        client.collection('users').document(f'u{i}').collection(parts.COLLECTION).document('job') for i in range(count)
    ]
    monkeypatch.setenv('SYNC_PART_CUSTODY', 'true')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(parts, 'due_reviews', lambda client, now: [SimpleNamespace(reference=ref) for ref in refs])
    monkeypatch.setattr(conversations_v3, 'released_audio_purge_paused', lambda: False)
    monkeypatch.setattr(legal_holds, 'account_deletion_firestore_client', lambda firestore_client: firestore_client)
    monkeypatch.setattr(legal_holds, 'destructive_operation_gate', lambda uid, **_: nullcontext())
    monkeypatch.setattr(parts, '_review_row', writes_through_transaction(client, parts._review_row))
    erased = []
    monkeypatch.setattr(parts, 'remove', lambda uid, part, client: erased.append(uid))
    return client, refs, erased


def writes_through_transaction(client, review_row):
    """The fixture models transactional writes only. The one plain update of a review goes through one here."""

    def run(client, store, snapshot, now, expired):
        ref = snapshot.reference

        def update(fields):
            _client.run_in_transaction(client, lambda tx: tx.update(ref, fields))

        proxy = SimpleNamespace(get=ref.get, update=update, parent=ref.parent)
        return review_row(client, store, SimpleNamespace(reference=proxy), now, expired)

    return run


def test_a_poison_row_does_not_stall_the_rows_behind_it(monkeypatch):
    client, refs, erased = review_rows(monkeypatch, 3)
    broken = {'u0'}

    def coverage(store, uid, part):
        if uid in broken:
            raise RuntimeError('unreadable manifest')
        return []

    monkeypatch.setattr(parts, 'coverage', coverage)
    parts.sweep(client, NOW)
    assert erased == ['u1', 'u2']
    poison = refs[0].get().to_dict()
    assert 'expired' not in poison and poison['proof'] == {'a': NOW - timedelta(days=8)}
    assert poison['review_at'] == NOW + timedelta(hours=1)
    assert refs[1].get().to_dict()['expired'] == ['a']

    waits = []
    for _ in range(7):
        parts.sweep(client, NOW)
        waits.append((refs[0].get().to_dict()['review_at'] - NOW) / timedelta(hours=1))
    assert waits == [2, 4, 8, 16, 24, 24, 24]
    assert 'u0' not in erased

    broken.clear()
    parts.sweep(client, NOW)
    row = refs[0].get().to_dict()
    assert erased[-1] == 'u0' and row['expired'] == ['a']
    # The fixture keeps the sentinel; the emulator test proves the removal.
    assert row['review_at'] is row['review_failures'] is DELETE_FIELD


def test_a_legal_hold_defers_only_its_own_row(monkeypatch):
    client, refs, erased = review_rows(monkeypatch, 2)
    monkeypatch.setattr(parts, 'coverage', lambda *args: [])

    def gate(uid, **_):
        if uid == 'u0':
            raise legal_holds.LegalHoldActive('held')
        return nullcontext()

    monkeypatch.setattr(legal_holds, 'destructive_operation_gate', gate)
    parts.sweep(client, NOW)
    assert erased == ['u1']
    assert refs[0].get().to_dict()['review_at'] == NOW + timedelta(hours=1)


def test_a_purge_pause_stops_the_sweep_and_defers_nothing(monkeypatch):
    client, refs, erased = review_rows(monkeypatch, 2)
    monkeypatch.setattr(parts, 'coverage', lambda *args: [])
    answers = iter([False, True])
    monkeypatch.setattr(conversations_v3, 'released_audio_purge_paused', lambda: next(answers))
    parts.sweep(client, NOW)
    assert not erased and all(ref.get().to_dict()['review_at'] == NOW for ref in refs)


def test_a_partly_expired_row_keeps_what_was_erased_and_a_cancelled_one_stays_cancelled(monkeypatch):
    client, refs, _ = review_rows(monkeypatch, 2)
    parts._defer_review(client, refs[0], NOW, {'a'})
    assert refs[0].get().to_dict()['expired'] == ['a']
    _client.run_in_transaction(client, lambda tx: tx.update(refs[1], {'state': 'cancelled'}))
    parts._defer_review(client, refs[1], NOW, set())
    assert refs[1].get().to_dict()['review_at'] == NOW


HANDLE = parts.PREFIX + 'a' * 64
USER = ('users', 'u')
START, MIDDLE, END = (datetime.fromtimestamp(1700000000 + n, timezone.utc) for n in (0, 10, 20))


def conversation(start, end, **fields):
    return dict(
        record_lane_owner='batch_live_v1',
        record_audio_closed=True,
        private_cloud_sync_enabled=True,
        source='omi',
        client_device_id='phone',
        recording_session_id='session',
        started_at=start,
        finished_at=end,
        **fields,
    )


@pytest.fixture
def receipt(monkeypatch):
    """A stored receipt over conversations ``a`` and ``b``. Returns the rows to change, a poll, and the parts read."""
    windows = [dict(id='a', start=1700000000, end=1700000010), dict(id='b', start=1700000010, end=1700000020)]
    context = dict(
        start=1700000000, end=1700000020, sid='session', source='omi', device='phone', ids=['a', 'b'], generation=0
    )
    rows = {
        USER: {'private_cloud_sync_enabled': True},
        (*USER, parts.COLLECTION, HANDLE): dict(
            state='stored',
            context=dict(context, windows=windows),
            parts=[dict(id='a', path='p/a'), dict(id='b', path='p/b')],
        ),
        (*USER, 'conversations', 'a'): conversation(START, MIDDLE),
        (*USER, 'conversations', 'b'): conversation(MIDDLE, END),
    }
    touching, markers, jobs, read = ['a', 'b'], [], {}, []
    monkeypatch.setattr(parts, '_touching', lambda *args: touching)
    monkeypatch.setattr(parts, 'deletion_markers', lambda *args: markers)
    monkeypatch.setattr(archive_links, 'manual_target', lambda client, uid, cid, tx, **_: jobs.get(cid))
    monkeypatch.setattr(recording_part_storage, 'read_recording_part', lambda uid, part: read.append((uid, part['id'])))

    def mark(cid, **fields):
        rows[(*USER, 'deleted_conversations', cid)] = fields
        markers.append(SimpleNamespace(id=cid, to_dict=lambda: fields))

    def poll(uid='u'):
        client = StrictFirestore(rows)
        monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
        return parts.status(uid, HANDLE)

    return SimpleNamespace(rows=rows, mark=mark, poll=poll, read=read, jobs=jobs, touching=touching)


def row(receipt, cid):
    return receipt.rows[(*USER, 'conversations', cid)]


def smart_merge(receipt, source='a', target='b', start=START):
    receipt.rows[(*USER, 'conversations', source)] = {'deleted': True, 'discarded': True, 'sync_merged_into': target}
    row(receipt, target).update(started_at=start, sync_merged_from=[source], smart_merge={'role': 'survivor'})


def manual_merge(receipt):
    """Both sources are gone. One left a mark with the destination, the other only its settled job."""
    for cid in 'ab':
        del receipt.rows[(*USER, 'conversations', cid)]
    receipt.mark('a', kept_by_merge=True, sync_merged_into='m')
    receipt.jobs['b'] = 'm'
    receipt.rows[(*USER, 'conversations', 'm')] = {
        'private_cloud_sync_enabled': True,
        'started_at': START,
        'finished_at': END,
        'external_data': {'merge_metadata': {'source_conversation_ids': ['a', 'b']}},
    }


@pytest.mark.parametrize('merge', [None, smart_merge, manual_merge])
def test_status_survives_a_merge(receipt, merge):
    if merge:
        merge(receipt)
    assert receipt.poll() == parts.disposition(HANDLE, [dict(path='p/a'), dict(path='p/b')])
    assert receipt.read == [('u', 'a'), ('u', 'b')]


def test_status_follows_a_chain_of_merges(receipt):
    smart_merge(receipt)
    receipt.rows[(*USER, 'conversations', 'c')] = conversation(START, END, sync_merged_from=['b'])
    receipt.rows[(*USER, 'conversations', 'b')] = {'deleted': True, 'sync_merged_into': 'c'}
    assert receipt.poll()['parts'] == ['original_stored'] * 2
    row(receipt, 'c').update(deleted=True, sync_merged_into='a')  # a loop proves nothing
    receipt.read.clear()
    with pytest.raises(BatchPrivacyBlocked, match='redirect_cycle'):
        receipt.poll()
    assert not receipt.read


@pytest.mark.parametrize('merge', [smart_merge, manual_merge])
def test_status_after_a_merge_never_returns_deleted_or_withheld_audio(receipt, merge):
    merge(receipt)
    target = 'b' if merge is smart_merge else 'm'
    before = dict(row(receipt, target))
    for field in (
        'deleted',
        'discarded',
        'is_locked',
        'deleted_spans',
        'v3_audio_erased',
        'record_audio_removal_pending',
    ):
        row(receipt, target)[field] = True
        assert receipt.poll() is None, field
        receipt.rows[(*USER, 'conversations', target)] = dict(before)
    row(receipt, target)['private_cloud_sync_enabled'] = False
    try:
        assert receipt.poll() is None
    except BatchPrivacyBlocked:
        pass
    assert not receipt.read


@pytest.mark.parametrize('deleted', ['a', 'b'])
def test_the_owners_deletion_wins_over_a_redirect(receipt, deleted):
    smart_merge(receipt)
    receipt.mark(deleted, started_at=START, finished_at=MIDDLE)
    assert receipt.poll() is None
    assert not receipt.read


@pytest.mark.parametrize('fields', [dict(started_at=START, finished_at=MIDDLE), dict(started_at=START)])
def test_another_deletion_in_the_same_time_withholds_a_merged_receipt(receipt, fields):
    smart_merge(receipt)
    receipt.mark('other', **fields)
    assert receipt.poll() is None


def test_status_without_a_merge_still_needs_the_planned_recording(receipt):
    receipt.touching.append('new')
    assert receipt.poll() is None
    smart_merge(receipt, 'b', 'a')
    row(receipt, 'a')['client_device_id'] = 'another phone'
    assert receipt.poll() is None


def test_status_is_private_to_the_owner_and_ends_with_the_audio(receipt, monkeypatch):
    smart_merge(receipt)
    assert receipt.poll('someone-else') is None

    def gone(uid, part):
        raise NotFound('erased')

    monkeypatch.setattr(recording_part_storage, 'read_recording_part', gone)
    assert receipt.poll() is None
    receipt.rows[('account_deletions', 'u')] = {'wipe_status': 'running'}
    with pytest.raises(BatchPrivacyBlocked):
        receipt.poll()
