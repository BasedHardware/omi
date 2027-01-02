"""A listed account's release takes only pieces that pass every check, and leaves the others as they were."""

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import ServiceUnavailable
from prometheus_client import REGISTRY

from database.batch_engine_pin import EXTERNAL_PIN
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from tests.unit.test_batch_backlog_release import LONG_AGO, NOW, Facts, exclude, opened, put, ready
from tests.unit.test_batch_pipeline_merge_deleted_head import DeletionStore
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from utils.batch_pipeline import backlog_release as gate, backlog_release_checks as checks
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.scheduler import owner_key
from utils.observability.reasons import DispatchRefusalReason

UID, KEY, PHONE = 'synthetic', owner_key('synthetic'), 'ios_0123abcd'


def when(at):
    return datetime.fromtimestamp(at, timezone.utc)


@pytest.fixture(autouse=True)
def markers_since(monkeypatch):
    monkeypatch.setattr(checks, 'DELETION_MARKERS_SINCE', 0.0)  # These captures are from 1970.


@pytest.fixture
def world(monkeypatch):
    """Two held pieces, ten seconds each and an hour apart, of one phone."""
    monkeypatch.setattr(gate, 'paid_owner', lambda uid: True)
    monkeypatch.setattr(gate, 'HINT_SECONDS', 0)  # Each call reads the gate the test has just set.
    store = MemoryStore()
    for name, capture in (('first', 1000), ('second', 4600)):
        ready(store, name, capture=capture)
        store.rows['jobs', name]['projection_binding']['client_device_id'] = PHONE
    opened(store)
    passed = Mock()
    monkeypatch.setattr(checks, 'PASSED_OVER', passed)
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    return SimpleNamespace(store=store, facts=Facts(), passed=passed, refused=refused)


def release(world):
    return OrderedMerge(world.store, catch_up_depth=0, release_facts=world.facts).commit_next(UID, NOW)


def in_store(world, store):
    """The same rows in a store that behaves differently."""
    store.rows, world.store = world.store.rows, store
    return store


def released(world):
    names = []
    while entry := release(world):
        assert entry['backlog_release'] is True
        names.append(entry['segment_id'])
    return names


def recording(start, end, **fields):
    return {
        'id': 'other',
        'started_at': when(start),
        'finished_at': when(end),
        'source': 'omi',
        'client_device_id': PHONE,
        **fields,
    }


def test_clean_pieces_are_released_in_capture_order(world):
    assert released(world) == ['first', 'second']
    assert world.store.rows['owners', KEY][checks.FIELD]['released'] == 2


def job(world, **fields):
    world.store.rows['jobs', 'first'].update(fields)


def _bind(world, **fields):
    world.store.rows['jobs', 'first']['projection_binding'].update(fields)


def storage_off_then(world):
    _bind(world, private_cloud_sync_enabled=False)


def marker(started, deleted_at=NOW - 60, **fields):
    """What a deleted conversation leaves behind."""
    times = {} if started is None else {'started_at': when(started), 'created_at': when(started)}
    return {**times, 'deleted_at': when(deleted_at), **fields}


def test_piece_key_names_a_file_of_either_engine():
    def expected(piece, generation):
        return hashlib.sha256(f'["{UID}","{piece}",{generation}]'.encode()).hexdigest()

    ours = {'owner_id': UID, 'segment_id': 'piece', 'audio_uri': 'gs://b/owners/h/audio/content/piece.enc#7'}
    go = {**ours, 'audio_uri': 'gs://b/session-staging/owners/h/chunk/audio#8'}
    assert checks.piece_key(ours) == expected('piece', 7)
    assert checks.piece_key(go) == expected('chunk', 8)


PIECE_CASES = {
    'excluded file': (lambda w: exclude(w.store, pieces=[checks.piece_key(w.store.rows['jobs', 'first'])]), 'excluded'),
    'recorded while storage was off': (storage_off_then, 'sync_off'),
    'hold on the stored input': (
        lambda w: w.facts.refusals.update({w.store.rows['jobs', 'first']['audio_uri']: 'hold'}),
        'hold',
    ),
    'estimated capture time': (lambda w: job(w, capture_time_trust='untrusted'), 'before_connection'),
    'before the first connection': (
        lambda w: w.facts.account.update(first_pairing_seen_at=when(1001)),
        'before_connection',
    ),
    'before the account': (lambda w: w.facts.account.update(created_at=when(1001)), 'before_connection'),
    'already recorded': (lambda w: w.facts.rows.append(recording(900, 1100)), 'recorded'),
    'uploaded in the last three days': (lambda w: job(w, enqueued_at=NOW - 71 * 3600), 'recent'),
    'no result yet': (lambda w: job(w, state='leased'), 'not_ready'),
    'a dead one': (lambda w: job(w, state='dead'), 'not_ready'),
    'a retry': (lambda w: job(w, state='retry', available_at=NOW + 9000), 'not_ready'),
    'quarantined': (lambda w: job(w, state='quarantined'), 'not_ready'),
    'waiting on a vendor': (lambda w: job(w, state='provider_pending'), 'not_ready'),
    'held at a vendor': (lambda w: job(w, state='vendor_held'), 'not_ready'),
    'a repeat of another upload': (lambda w: job(w, source_alias_fallback=True, state='retry'), 'not_ready'),
    'a result nothing here can copy': (lambda w: job(w, required_result_markers={'unknown': 1}), 'not_ready'),
    'no upload time': (lambda w: w.store.rows['jobs', 'first'].pop('enqueued_at'), 'recent'),
    'no duration': (lambda w: w.store.rows['jobs', 'first'].pop('duration_seconds'), 'malformed'),
    'a negative duration': (lambda w: job(w, duration_seconds=-1), 'malformed'),
    'a duration in words': (lambda w: job(w, duration_seconds='10'), 'malformed'),
    'no stored input': (lambda w: job(w, audio_uri=None), 'malformed'),
    'receipt time only': (lambda w: job(w, capture_clock_reset=True), 'before_connection'),
    'recorded while locked': (lambda w: _bind(w, is_locked=True), 'locked'),
    'parked by the allowance': (lambda w: job(w, idle_backlog={'period': '2026-11'}), 'allowance'),
    'inside deleted time': (lambda w: w.facts.cut.update(first='deletion'), 'deletion'),
    'in a deleted conversation': (lambda w: w.facts.markers.append(marker(900, deleted_at=2000)), 'deletion'),
}


@pytest.mark.parametrize('case', PIECE_CASES)
def test_a_refused_piece_stays_held_and_the_next_one_is_released(world, case):
    refuse, reason = PIECE_CASES[case]
    refuse(world)
    before = deepcopy(world.store.rows['jobs', 'first'])
    assert released(world) == ['second']
    assert world.store.rows['jobs', 'first'] == before
    assert ('results', 'first') not in world.store.rows
    world.passed.labels.assert_called_once_with(reason)


def test_a_piece_beyond_the_reach_does_not_stop_the_account(world):
    now = NOW + 40 * 86400
    world.store.rows['jobs', 'second']['capture_at'] = now - 86400
    opened(world.store, now)
    world.store.rows['backlog_release', 'gate']['reach_seconds'] = 30 * 86400
    exclude(world.store, now)
    merge = OrderedMerge(world.store, catch_up_depth=0, release_facts=world.facts)
    assert merge.commit_next(UID, now)['segment_id'] == 'second'
    world.passed.labels.assert_called_once_with('reach')


ACCOUNT_CASES = {
    'on the exclusion list': (lambda w: exclude(w.store, owners=[KEY]), 'excluded'),
    'deletion started': (lambda w: setattr(w.facts, 'is_deleting', True), 'deletion'),
    'account gone': (lambda w: setattr(w.facts, 'account', None), 'deletion'),
    'legal hold': (lambda w: setattr(w.facts, 'on_legal_hold', True), 'hold'),
    'storage off now': (lambda w: w.facts.account.update(private_cloud_sync_enabled=False), 'sync_off'),
}


@pytest.mark.parametrize('case', ACCOUNT_CASES)
def test_a_refused_account_releases_nothing(world, case):
    refuse, reason = ACCOUNT_CASES[case]
    refuse(world)
    before = deepcopy(world.store.rows)
    assert release(world) is None and world.store.rows == before
    world.refused.labels.assert_called_with(reason)


def test_a_missing_exclusion_list_excludes_nothing(world):
    del world.store.rows['backlog_release', checks.EXCLUSIONS]
    assert released(world) == ['first', 'second']


def test_a_missing_exclusion_list_keeps_the_live_hold_check(world):
    del world.store.rows['backlog_release', checks.EXCLUSIONS]
    world.facts.on_legal_hold = True
    assert release(world) is None
    world.refused.labels.assert_called_with('hold')


def test_an_unreadable_exclusion_list_releases_nothing(world, monkeypatch):
    read = MemoryTransaction.get_existing

    def failing(tx, table, key):
        if key == checks.EXCLUSIONS:
            raise ServiceUnavailable('synthetic')
        return read(tx, table, key)

    monkeypatch.setattr(MemoryTransaction, 'get_existing', failing)
    assert release(world) is None
    assert ('results', 'first') not in world.store.rows
    world.refused.labels.assert_called_with('unavailable')


@pytest.mark.parametrize(
    'fields',
    [
        'empty',
        {'updated_at': NOW - 86400},
        {'updated_at': NOW + 1},
        {'owner_keys': ['raw-identifier']},
        {'piece_keys': None},
        {'schema_version': 2},
        {'note': 'unknown field'},
    ],
)
def test_an_exclusion_list_that_is_not_current_releases_nothing(world, fields):
    key = ('backlog_release', checks.EXCLUSIONS)
    if fields == 'empty':
        world.store.rows[key] = {}  # A document that exists is not a missing one.
    else:
        world.store.rows[key].update(fields)
    before = deepcopy(world.store.rows)
    assert release(world) is None and world.store.rows == before
    world.refused.labels.assert_called_with('exclusions')


@pytest.mark.parametrize(
    'read', ['user', 'deleting', 'legal_hold', 'input_refusal', 'recordings', 'deletions', 'deleted_time']
)
def test_an_unreadable_check_refuses_and_passes_nothing_over(world, monkeypatch, read):
    monkeypatch.setattr(world.facts, read, Mock(side_effect=TimeoutError('synthetic')))
    before = deepcopy(world.store.rows)
    assert release(world) is None and world.store.rows == before
    world.refused.labels.assert_called_with('unavailable')
    monkeypatch.undo()


class DeletedMeanwhile(Facts):
    """The owner deletes the conversation that holds the first piece while one of the checks runs."""

    def __init__(self, during):
        super().__init__(rows=[recording(1000, 1010)])
        self.during = during

    def delete(self, check):
        if check == self.during:  # The marker is written before the recording goes, in the same commit.
            self.rows, self.markers = [], [marker(1000)]

    def deleted_time(self, job):
        self.delete('deleted_time')
        return super().deleted_time(job)

    def input_refusal(self, uri):
        self.delete('input_refusal')
        return super().input_refusal(uri)

    def deletions(self, uid, limit):
        found = super().deletions(uid, limit)
        self.delete('deletions')
        return found

    def recordings(self, uid, start, end, limit):
        self.delete('recordings')
        return super().recordings(uid, start, end, limit)


@pytest.mark.parametrize('during', ['deletions', 'deleted_time', 'input_refusal', 'recordings'])
def test_a_deletion_that_lands_during_the_checks_is_seen(world, during):
    del world.store.rows['jobs', 'second']
    world.facts = DeletedMeanwhile(during)
    assert released(world) == [] and world.store.rows['jobs', 'first']['merge_pending'] is True
    world.passed.labels.assert_called_once_with('deletion')


def test_a_known_deletion_costs_no_further_reads(world):
    del world.store.rows['jobs', 'second']
    world.facts.markers.append(marker(1000))
    world.facts.recordings = Mock()
    assert released(world) == []
    world.facts.recordings.assert_not_called()


def test_a_deletion_during_the_check_of_an_earlier_piece_is_seen(world):
    """The markers read for the first piece serve the whole page."""
    job(world, projection_binding={'client_device_id': PHONE, 'private_cloud_sync_enabled': True})
    world.facts = DeletedMeanwhile('input_refusal')
    world.facts.rows, world.facts.refusals = [], {world.store.rows['jobs', 'first']['audio_uri']: 'no_input'}
    assert released(world) == []
    assert [call.args[0] for call in world.passed.labels.call_args_list] == ['no_input', 'deletion']


def test_a_piece_whose_result_already_exists_is_passed_over(world):
    before = {'segment_id': 'first', 'log_sequence': 7}
    put(world.store, 'results', 'first', before)
    assert released(world) == ['second']
    assert world.store.rows['results', 'first'] == before
    world.passed.labels.assert_called_once_with('not_ready')


def test_a_long_run_of_refused_pieces_does_not_block_the_account(world):
    for n in range(30):
        ready(world.store, f'dated-{n:02}', capture=1100 + n * 20)
        world.store.rows['jobs', f'dated-{n:02}']['capture_time_trust'] = 'untrusted'
    assert release(world)['segment_id'] == 'first'
    assert release(world) is None  # One call reads a bounded number of pieces and keeps its place.
    assert release(world)['segment_id'] == 'second'


def test_an_account_past_the_old_limit_keeps_draining(world):
    assert release(world)['segment_id'] == 'first'
    world.store.rows['owners', owner_key(UID)][checks.FIELD]['released'] = 2_500
    assert released(world) == ['second']


def test_what_waited_behind_the_head_leaves_only_through_the_checks(world):
    """Results of the other lane follow the head in plain order; a release must not open that way."""
    for name, capture in (('gpu-refused', 2000), ('gpu', 3000), ('gpu-late', 90000)):
        ready(world.store, name, capture=capture)
        world.store.rows['jobs', name]['stt_route'] = {'stt_route': 'parakeet'}
    world.store.rows['jobs', 'gpu-refused']['capture_time_trust'] = 'untrusted'
    world.store.rows['jobs', 'gpu-late']['enqueued_at'] = NOW + 1  # Uploaded after the release began.
    assert release(world)['segment_id'] == 'first'
    closed = {**world.store.rows['backlog_release', 'gate'], 'state': 'closed'}
    opened_gate = deepcopy(world.store.rows['backlog_release', 'gate'])
    put(world.store, 'backlog_release', 'gate', closed)
    assert release(world) is None  # Closing the gate stops them too.
    put(world.store, 'backlog_release', 'gate', {**opened_gate, 'rate_per_hour': 10})
    assert [release(world)['segment_id'] for _ in range(2)] == ['gpu', 'second']
    assert world.store.rows['jobs', 'gpu-refused']['state'] == 'result_ready'
    assert release(world) is None


def test_an_account_without_a_release_keeps_plain_order_for_the_other_lane(world):
    store = MemoryStore()
    ready(store, 'gpu')
    store.rows['jobs', 'gpu']['stt_route'] = {'stt_route': 'parakeet'}
    entry = OrderedMerge(store, catch_up_depth=0, release_facts=world.facts).commit_next(UID, NOW)
    assert entry['segment_id'] == 'gpu' and 'backlog_release' not in entry


@pytest.mark.parametrize(
    'rows,recorded',
    [
        ([], False),
        ([recording(900, 1001)], False),  # One second of ten: neither more than a tenth nor more than two seconds.
        ([recording(900, 1001.5)], True),
        ([recording(900, 1100, client_device_id='ios_other')], False),
        ([recording(900, 1100, source='phone')], False),
        ([recording(900, 1100, client_device_id=None)], True),
        ([recording(900, 1100, source=None)], True),
        ([recording(900, 1100, finished_at=None)], True),
        ([recording(900, 1100, id='own')], False),
        ([recording(900, 1100, id='target')], False),
        ([recording(900, 1100, v3_derived=True)], False),  # Its recordings are on the page themselves.
        # A gap in a recording is not a repeat; without exact spans the whole recording counts.
        ([recording(900, 1100, audio_files=[{'chunk_spans': [{'start': 900, 'end': 1000}]}])], False),
        ([recording(900, 1100, audio_files=[{'chunk_spans': [{'start': 900, 'end': 1003}]}])], True),
        ([recording(900, 1100, audio_files=[{'chunk_spans': [{'start': 900, 'end': 1000}]}, {}])], True),
        # Two short overlaps add up, and one covered twice counts once.
        ([recording(900, 1000.6), recording(1009.4, 1100, id='next')], True),
        ([recording(900, 1000.6), recording(900, 1000.6, id='next')], False),
        ([recording(5000, 5001, id=str(n)) for n in range(checks.MAX_RECORDINGS_READ)], True),
    ],
)
def test_the_same_audio_of_the_same_phone_is_not_released_twice(rows, recorded):
    piece = {
        'capture_at': 1000,
        'duration_seconds': 10,
        'conversation_id': 'own',
        'projection_binding': {'client_device_id': PHONE, 'target_conversation_id': 'target'},
    }
    assert checks.already_recorded(Facts(rows=rows), UID, piece) is recorded


def test_a_part_waits_for_the_earlier_part_of_its_recording(world):
    """The earlier part has no result yet, and a later capture time than its sibling's."""
    binding = world.store.rows['jobs', 'first']['projection_binding']
    binding.update(native_record=True, segment_ids=['earlier-part', 'first'])
    ready(world.store, 'earlier-part', capture=9000)
    world.store.rows['jobs', 'earlier-part'].update(state='leased')
    assert released(world) == ['second']
    world.passed.labels.assert_any_call('order')
    assert world.store.rows['jobs', 'first']['state'] == 'result_ready'


@pytest.mark.parametrize('policy', [None, {'owner_keys': []}, {'owner_keys': [owner_key('other')]}])
def test_only_a_named_account_is_released(world, policy):
    row = world.store.rows['backlog_release', 'gate']
    if policy is None:  # The older document has no list at all.
        for field in ('schema_version', 'mode', 'owner_keys'):
            del row[field]
    else:
        row.update(policy)
    before = deepcopy(world.store.rows)
    assert release(world) is None and world.store.rows == before
    world.refused.labels.assert_called_with('allowlist' if policy else 'closed')


def test_a_gate_that_went_stale_during_the_checks_releases_nothing(world):
    clock = {'at': NOW}
    read = world.facts.recordings

    def slow(*args):
        clock['at'] = NOW + 180
        return read(*args)

    world.facts.recordings = slow
    policy = world.store.rows['backlog_release', 'gate']
    open_gate = gate.Gate.parse(policy)

    def pick(tx):
        return gate.pick(tx, open_gate, {}, KEY, UID, lambda: clock['at'], world.facts, placement=lambda row: None)

    assert world.store.run(pick) == (None, 'stale')


def test_audio_sent_twice_is_released_once(world):
    """The first copy may not have reached a conversation when the second is judged."""
    ready(world.store, 'first-again', capture=1002)
    world.store.rows['jobs', 'first-again']['projection_binding']['client_device_id'] = PHONE
    assert released(world) == ['first', 'second']
    world.passed.labels.assert_called_once_with('recorded')


EARLIER = {'started_at': when(500), 'source': 'omi'}


@pytest.mark.parametrize(
    'account,first,source,before',
    [
        ({'first_pairing_seen_at': when(1000)}, [], 'omi', False),
        ({'first_pairing_seen_at': when(1001)}, [EARLIER], 'omi', True),
        ({'first_device_paired_at': when(900)}, [], 'omi', False),
        # An older account's pairing date is the day of an app update, so an earlier dated recording decides.
        ({'first_device_paired_at': when(2000)}, [EARLIER], 'omi', False),
        ({'first_device_paired_at': when(2000)}, [], 'omi', True),
        ({}, [], 'omi', True),
        ({}, [{**EARLIER, 'source': 'phone'}], 'omi', True),
        ({}, [{**EARLIER, 'capture_time_trust': 'untrusted'}], 'omi', True),
        ({}, [{**EARLIER, 'started_at': when(LONG_AGO - 1)}], 'omi', True),
        ({}, [], 'phone', False),
    ],
)
def test_sound_from_before_the_first_connection(account, first, source, before):
    piece = {'capture_at': 1000, 'duration_seconds': 10, 'projection_binding': {'source': source}}
    assert checks.before_connection(Facts(first=first), UID, account, LONG_AGO, piece) is before


def test_the_account_creation_time_is_looked_up_once(world):
    del world.facts.account['created_at']
    world.facts.account_created = Mock(return_value=1001.0)
    assert released(world) == ['second']  # The first piece is older than the account.
    world.facts.account_created.assert_called_once_with(UID)
    assert world.store.rows['owners', KEY][checks.FIELD]['account_created'] == 1001.0


def test_an_unknown_account_creation_time_releases_nothing(world):
    del world.facts.account['created_at']
    world.facts.account_created = Mock(side_effect=ValueError('synthetic'))
    assert release(world) is None
    world.refused.labels.assert_called_with('unavailable')


def live(*, snapshots=None, blob=None):
    firestore, storage = Mock(), Mock()

    def document(collection, uid):
        value = (snapshots or {}).get(collection)
        return Mock(get=Mock(return_value=SimpleNamespace(exists=value is not None, to_dict=lambda: value)))

    firestore.collection.side_effect = lambda name: Mock(document=lambda uid: document(name, uid))
    firestore.document.side_effect = lambda path: document(*path.split('/'))
    storage.bucket.return_value.get_blob.return_value = blob
    return checks.LiveFacts(firestore_client=firestore, storage_client=storage), storage


@pytest.mark.parametrize(
    'marker,expected',
    [(None, False), ({'wipe_status': 'cancelled'}, False), ({'wipe_status': 'pending_deletion'}, True), ({}, True)],
)
def test_live_deletion_marker(marker, expected):
    assert live(snapshots={'account_deletions': marker})[0].deleting(UID) is expected


@pytest.mark.parametrize('hold, expected', [({'active': True}, True), ({'active': False}, False), ({}, True)])
def test_live_legal_hold(hold, expected):
    assert live(snapshots={'legal_holds': hold})[0].legal_hold(UID) is expected
    assert live()[0].legal_hold(UID) is False


@pytest.mark.parametrize(
    'blob,expected',
    [
        (SimpleNamespace(temporary_hold=None, event_based_hold=None), None),
        (SimpleNamespace(temporary_hold=True, event_based_hold=None), 'hold'),
        (SimpleNamespace(temporary_hold=None, event_based_hold=True), 'hold'),
        (None, 'no_input'),
    ],
)
def test_live_hold_on_the_stored_input(blob, expected):
    facts, storage = live(blob=blob)
    assert facts.input_refusal('gs://bucket/owners/h/audio/c/piece.enc#7') == expected
    storage.bucket.assert_called_once_with('bucket')
    assert storage.bucket.return_value.get_blob.call_args.args == ('owners/h/audio/c/piece.enc',)
    assert facts.input_refusal('') == 'no_input'


class Rows:
    """One subcollection that remembers what it was asked."""

    def __init__(self):
        self.asked, self.options = [], []

    def __getattr__(self, method):
        def ask(*args, **kwargs):
            self.asked.append((method, args, kwargs))
            return self

        return ask

    def stream(self, **options):
        self.options.append(options)
        return [SimpleNamespace(id='a', to_dict=lambda: {'source': 'omi'})]


def test_live_reads_are_bounded_and_ask_for_every_recording_that_can_reach_the_piece():
    rows, client = Rows(), Mock()
    client.collection.return_value.document.return_value.collection.return_value = rows
    facts = checks.LiveFacts(firestore_client=client)
    assert facts.recordings(UID, 1000, 2000, 200) == [{'source': 'omi', 'id': 'a'}]
    filters = [(f.field_path, f.op_string, f.value) for _, _, k in rows.asked if (f := k.get('filter'))]
    assert filters == [('started_at', '>=', when(1000)), ('started_at', '<=', when(2000))]
    assert ('limit', (200,), {}) in rows.asked
    assert facts.first_recordings(UID, 20) == [{'source': 'omi', 'id': 'a'}]
    rows.asked.clear()
    assert facts.deletions(UID, 2000) == [{'source': 'omi'}]
    # No filter and no order: either would silently drop a marker that lacks the field.
    assert [method for method, _, _ in rows.asked] == ['select', 'limit']
    assert rows.asked[0][1] == (['deleted_at', 'created_at', 'started_at', 'has_merged_sources'],)
    assert rows.options == [{'timeout': 2.0, 'retry': None}] * 3


def test_recordings_that_began_up_to_twelve_hours_earlier_are_read():
    facts = Facts()
    facts.recordings = Mock(return_value=[])
    piece = {'capture_at': 100_000, 'duration_seconds': 10}
    assert checks.already_recorded(facts, UID, piece) is False
    facts.recordings.assert_called_once_with(UID, 100_000 - 12 * 3600, 100_010, checks.MAX_RECORDINGS_READ)


def test_a_slow_account_lookup_gives_up(monkeypatch):
    done = threading.Event()
    monkeypatch.setattr(checks, 'READ_TIMEOUT_SECONDS', 0.5)
    monkeypatch.setattr(checks, 'account_created_at', lambda uid: done.wait(10))
    try:
        with pytest.raises(TimeoutError):
            checks.LiveFacts(firestore_client=Mock()).account_created(UID)
    finally:
        done.set()


@pytest.mark.parametrize(
    'row,held',
    [
        (marker(900), True),
        (marker(1010), True),  # It began as the piece ended.
        (marker(1011), False),
        (marker(5000), False),
        (marker(1000 - 12 * 3600), True),
        (marker(999 - 12 * 3600), False),
        (marker(500, deleted_at=699), False),  # Deleted before the piece was said, with room for a wrong clock.
        (marker(500, deleted_at=701), True),
        # The first stored audio can move a start later than the creation.
        (marker(5000, created_at=when(1005)), True),
        (marker(5000, created_at=None), False),
        # These say nothing about when the deleted conversation was: written before December 23, or merged.
        (marker(None, created_at=when(5000)), True),
        (marker(None, started_at=None, created_at=when(5000)), True),
        (marker(5000, has_merged_sources=True), True),
        (marker(None, deleted_at=699), False),
        ({}, True),
    ],
)
def test_a_deletion_marker_counts_unless_it_rules_the_piece_out(row, held):
    assert checks.deleted([row], {'capture_at': 1000, 'duration_seconds': 10}) is held


def test_speech_no_marker_could_tell_about_counts_as_deleted(monkeypatch):
    piece = {'capture_at': 1000, 'duration_seconds': 10}
    assert checks.deleted([], piece) is False
    assert checks.deleted([marker(5000)] * checks.MAX_DELETIONS_READ, piece) is True  # Not every marker was read.
    monkeypatch.setattr(checks, 'DELETION_MARKERS_SINCE', 1001)
    assert checks.deleted([], piece) is True


@pytest.mark.parametrize(
    'raised,answer',
    [
        (None, None),
        (DispatchRefusalReason.DELETED, 'deletion'),
        (DispatchRefusalReason.SPAN_OVERLAP, 'deletion'),
        (DispatchRefusalReason.SPAN_UNKNOWN, 'deletion'),
        (DispatchRefusalReason.UNAVAILABLE, 'privacy'),
    ],
)
def test_deleted_time_is_asked_the_way_the_vendor_send_asks_it(world, monkeypatch, raised, answer):
    seen = []

    def ask(client, item, row):
        seen.append((item.segment_id, item.capture_at, row['segment_id']))
        if raised is not None:
            raise checks.DispatchBlocked(raised)

    monkeypatch.setattr(checks, 'check_dispatch', ask)
    facts = checks.LiveFacts(firestore_client=Mock())
    assert facts.deleted_time(world.store.rows['jobs', 'first']) == answer
    assert seen == [('first', 1000, 'first')]


@pytest.mark.parametrize('cause,answer', [(ValueError(), 'privacy'), (TimeoutError(), None)])
def test_a_failed_read_of_deleted_time_is_not_an_answer(world, monkeypatch, cause, answer):
    def fail(client, item, row):
        raise checks.DispatchBlocked(DispatchRefusalReason.UNAVAILABLE) from cause

    monkeypatch.setattr(checks, 'check_dispatch', fail)
    facts, piece = checks.LiveFacts(firestore_client=Mock()), world.store.rows['jobs', 'first']
    if answer is None:
        with pytest.raises(checks.DispatchBlocked):
            facts.deleted_time(piece)
    else:
        assert facts.deleted_time(piece) == answer


def blocks(monkeypatch, reason, *, generation=None):
    """Refuse the first piece's own conversation, or everything of an older privacy generation."""

    def check(tx, uid, conversation_ids=(), expected_generation=None):
        if 'theirs' in conversation_ids or (generation is not None and expected_generation == generation):
            raise BatchPrivacyBlocked(reason)
        return 0

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', check)


@pytest.mark.parametrize(
    'reason,counted',
    [
        ('conversation_deleted', 'deletion'),
        ('owner_cancelled', 'deletion'),
        ('recording_privacy_changed', 'privacy'),
        ('privacy_generation_changed', 'privacy'),
        ('conversation_redirect_missing', 'privacy'),
        ('conversation_redirect_cycle', 'privacy'),
    ],
)
def test_a_privacy_refusal_of_one_piece_passes_that_piece_over(world, monkeypatch, reason, counted):
    job(world, conversation_id='theirs')
    blocks(monkeypatch, reason)
    assert released(world) == ['second']
    world.passed.labels.assert_called_once_with(counted)


def test_the_piece_is_judged_by_the_privacy_generation_it_was_stored_with(world, monkeypatch):
    job(world, privacy_generation=3)
    blocks(monkeypatch, 'privacy_generation_changed', generation=3)
    assert released(world) == ['second']


@pytest.mark.parametrize('reason', ['account_deleted', 'data_protection_changed', 'something new'])
def test_a_privacy_refusal_of_the_account_releases_nothing(world, monkeypatch, reason):
    job(world, conversation_id='theirs')
    blocks(monkeypatch, reason)
    before = deepcopy(world.store.rows)
    assert release(world) is None and world.store.rows == before
    world.refused.labels.assert_called_with('unavailable')


@pytest.mark.parametrize('fields', [{'fresh_capture': True}, {'shadow': True}, {'source_alias_fallback': True}])
def test_only_ordinary_held_pieces_are_picked(world, fields):
    """Other lanes own these. They reach the page, so the pick itself has to leave them alone."""
    job(world, **fields)

    def pick(tx):
        return checks.next_piece(
            tx, {}, KEY, UID, NOW, world.facts, placement=lambda row: None, beyond_reach=lambda row, now: False
        )

    assert world.store.run(pick)[0]['segment_id'] == 'second'
    world.passed.labels.assert_called_once_with('not_ready')


def test_the_exclusion_list_has_a_size_limit():
    def parse(count):
        keys = [f'{n:064x}' for n in range(count)]
        row = {'schema_version': 1, 'owner_keys': [], 'piece_keys': keys, 'updated_at': NOW}
        return checks.Exclusions.parse(row, NOW)

    assert len(parse(checks.MAX_EXCLUDED).piece_keys) == checks.MAX_EXCLUDED
    assert parse(checks.MAX_EXCLUDED + 1) is None


@pytest.mark.parametrize(
    'fields,waits',
    [
        ({'enqueued_at': NOW - checks.MIN_WAIT_SECONDS}, True),
        ({'enqueued_at': NOW - checks.MIN_WAIT_SECONDS + 1}, False),  # Not backlog yet: today's path.
        ({'enqueued_at': NOW}, False),
        ({}, True),  # No upload time: it cannot be shown to be later.
        ({'enqueued_at': LONG_AGO, 'fresh_capture': True}, False),
        ({'enqueued_at': LONG_AGO, 'idle_backlog': {'period': '2026-11'}}, False),
    ],
)
def test_what_a_release_keeps_out_of_plain_order(fields, waits):
    assert checks.queued_behind({checks.FIELD: {'started_at': NOW}}, fields) is waits
    assert checks.queued_behind({}, fields) is checks.queued_behind({checks.FIELD: None}, fields) is False


@pytest.mark.parametrize('known_first', [True, False])
def test_two_copies_of_one_sound_leave_once_when_only_one_names_its_device(world, known_first):
    ready(world.store, 'copy', capture=1001)
    unnamed = world.store.rows['jobs', 'copy' if known_first else 'first']['projection_binding']
    del unnamed['client_device_id']
    named = world.store.rows['jobs', 'first' if known_first else 'copy']['projection_binding']
    named['client_device_id'] = PHONE
    assert released(world) == ['first', 'second']
    world.passed.labels.assert_called_once_with('recorded')


def test_no_more_pieces_wait_for_a_conversation_than_are_remembered(world):
    for n in range(checks.SPANS_KEPT + 3):
        ready(world.store, f'more-{n:02}', capture=9000 + 100 * n)
    world.store.rows['backlog_release', 'gate']['rate_per_hour'] = 100
    merge = OrderedMerge(world.store, catch_up_depth=1000, release_facts=world.facts)
    count = 0
    while merge.commit_next(UID, NOW):
        count += 1
    assert count == checks.SPANS_KEPT == len(world.store.rows['owners', KEY][checks.FIELD]['spans'])
    world.refused.labels.assert_called_with('projection')


def test_a_piece_refused_for_a_passing_reason_is_released_in_a_later_pass(world):
    job(world, enqueued_at=NOW - 71 * 3600)
    assert released(world) == ['second']
    later = NOW + 3600
    opened(world.store, later)
    exclude(world.store, later)
    merge = OrderedMerge(world.store, catch_up_depth=0, release_facts=world.facts)
    entry = merge.commit_next(UID, later)
    assert entry['segment_id'] == 'first' and entry['backlog_release'] is True


def test_a_second_pass_waits_and_does_not_circle(world):
    job(world, state='dead')
    assert released(world) == ['second']
    progress = deepcopy(world.store.rows['owners', KEY][checks.FIELD])
    assert progress['again'] == {'after': None, 'at': pytest.approx(NOW + checks.LOOK_AGAIN_SECONDS, abs=60)}
    assert [release(world) for _ in range(5)] == [None] * 5
    assert world.store.rows['owners', KEY][checks.FIELD] == progress
    world.refused.labels.assert_called_with('done')
    later = NOW + checks.LOOK_AGAIN_SECONDS + 60
    opened(world.store, later)
    exclude(world.store, later)
    merge = OrderedMerge(world.store, catch_up_depth=0, release_facts=world.facts)
    assert merge.commit_next(UID, later) is None
    assert world.store.rows['owners', KEY][checks.FIELD]['again']['at'] >= later + checks.LOOK_AGAIN_SECONDS


def gpu(world, name, **fields):
    ready(world.store, name, capture=fields.pop('capture'))
    world.store.rows['jobs', name].update(stt_route={'stt_route': 'parakeet'}, **fields)


@pytest.mark.parametrize('gate_state', ['open', 'closed'])
@pytest.mark.parametrize('stuck', [{'capture_time_trust': 'untrusted'}, {'state': 'dead'}, {'state': 'leased'}])
def test_a_later_upload_passes_a_piece_the_release_left_held(world, gate_state, stuck):
    del world.store.rows['jobs', 'second']
    gpu(world, 'refused', capture=1500, **stuck)
    assert released(world) == ['first']
    world.store.rows['backlog_release', 'gate']['state'] = gate_state
    gpu(world, 'later', capture=2000, enqueued_at=NOW + 1, ready_at=NOW - 3600)
    entry = release(world)
    assert entry['segment_id'] == 'later' and 'backlog_release' not in entry
    assert world.store.rows['jobs', 'refused']['merge_pending'] is True


@pytest.mark.parametrize('gate_state', ['open', 'closed'])
def test_an_upload_from_just_before_the_release_keeps_its_normal_way(world, gate_state):
    del world.store.rows['jobs', 'second']
    gpu(world, 'yesterday', capture=2000, enqueued_at=NOW - 86400)
    assert release(world)['segment_id'] == 'first'
    world.store.rows['backlog_release', 'gate']['state'] = gate_state
    entry = release(world)
    assert entry['segment_id'] == 'yesterday' and 'backlog_release' not in entry


def test_a_later_upload_passes_a_part_whose_earlier_part_stays_held(world):
    del world.store.rows['jobs', 'second']
    gpu(world, 'part-1', capture=1500, capture_time_trust='untrusted')
    assert released(world) == ['first']
    gpu(world, 'part-2', capture=1900, enqueued_at=NOW + 1, ready_at=NOW - 3600)
    own = {'native_record': True, 'segment_ids': ['part-1', 'part-2'], 'target_conversation_id': 'recording'}
    world.store.rows['jobs', 'part-2']['projection_binding'].update(own)
    gpu(world, 'later', capture=2000, enqueued_at=NOW + 1, ready_at=NOW - 3600)
    assert release(world)['segment_id'] == 'later'
    assert world.store.rows['jobs', 'part-1']['merge_pending'] is True
    assert release(world) is None and world.store.rows['jobs', 'part-2']['merge_pending'] is True


def test_what_the_allowance_parked_leaves_in_plain_order_as_before(world):
    del world.store.rows['jobs', 'second']
    gpu(world, 'parked', capture=2000, idle_backlog={'period': '2026-11'})
    assert release(world)['segment_id'] == 'first'
    entry = release(world)
    assert entry['segment_id'] == 'parked' and 'backlog_release' not in entry


def test_fresh_work_still_passes_a_piece_the_release_left_held(world):
    del world.store.rows['jobs', 'second']
    gpu(world, 'refused', capture=1500, capture_time_trust='untrusted')
    assert released(world) == ['first']
    ready(world.store, 'fresh', fresh=True, capture=NOW - 60)
    assert release(world)['segment_id'] == 'fresh'


def test_a_piece_the_release_left_held_is_not_a_depth_hold(world):
    del world.store.rows['jobs', 'second']
    gpu(world, 'refused', capture=1500, capture_time_trust='untrusted')
    merge = OrderedMerge(world.store, catch_up_depth=1, release_facts=world.facts)
    assert merge.commit_next(UID, NOW)['segment_id'] == 'first'
    assert merge.commit_next(UID, NOW) is None
    assert not any(table == 'merge_holds' for table, _ in world.store.rows)


def _began(world):
    """A release of this account began an hour ago, and the gate was closed again."""
    for name in ('first', 'second'):
        del world.store.rows['jobs', name]
    world.store.rows['backlog_release', 'gate']['state'] = 'closed'
    world.store.rows['owners', KEY] = {checks.FIELD: {'started_at': NOW - 3600}}


@pytest.mark.parametrize('stamped', [False, None])
def test_fresh_work_passes_a_held_piece_with_or_without_an_admission_class(world, stamped):
    _began(world)
    gpu(world, 'refused', capture=1500, fresh_capture=stamped)
    ready(world.store, 'fresh', fresh=True, capture=NOW - 60)
    assert release(world)['segment_id'] == 'fresh'
    assert release(world) is None


def test_fresh_work_passes_a_deleted_piece_and_a_held_one_behind_it(world):
    _began(world)
    store = in_store(world, DeletionStore())
    store.deleted.add('gone')
    gpu(world, 'deleted', capture=900, enqueued_at=NOW - 1, fresh_capture=None)
    gpu(world, 'refused', capture=950, fresh_capture=None)
    ready(store, 'fresh', fresh=True, capture=NOW - 60)
    for name, target in (('deleted', 'gone'), ('refused', 'kept'), ('fresh', 'new')):
        store.rows['jobs', name].update(conversation_id=target, privacy_generation=0)
    assert release(world)['segment_id'] == 'fresh'
    assert store.rows['jobs', 'refused']['merge_pending'] is True


def _blocked_part(world, monkeypatch):
    """In front: a part whose earlier part has no result yet. Behind it: a piece the release left held."""
    monkeypatch.setenv('RECORD_FRESH_MERGE_ENABLED', 'true')
    _began(world)
    gpu(world, 'part-2', capture=900, enqueued_at=NOW - 1)
    own = {'native_record': True, 'segment_ids': ['part-1', 'part-2'], 'target_conversation_id': 'recording'}
    world.store.rows['jobs', 'part-2']['projection_binding'].update(own)
    gpu(world, 'part-1', capture=990_000, enqueued_at=NOW - 1, state='leased', lease_until=NOW + 900)
    gpu(world, 'refused', capture=950)


def test_later_work_behind_a_blocked_part_is_not_hidden_by_a_held_piece(world, monkeypatch):
    _blocked_part(world, monkeypatch)
    gpu(world, 'later', capture=2000, enqueued_at=NOW - 1, ready_at=NOW - 3600)
    assert release(world)['segment_id'] == 'later'
    assert release(world) is None
    assert world.store.rows['jobs', 'refused']['merge_pending'] is True


def test_a_piece_nominated_just_before_the_release_began_stays_held(world, monkeypatch):
    _blocked_part(world, monkeypatch)
    started = world.store.rows['owners', KEY].pop(checks.FIELD)
    nominated = []

    class Begins(MemoryStore):
        def run(self, body):
            result = super().run(body)
            if body.__name__ == 'independent':
                nominated.extend(row['segment_id'] for row in result)
                self.rows['owners', KEY][checks.FIELD] = started
            return result

    in_store(world, Begins())
    assert release(world) is None
    assert nominated[0] == 'refused' and ('results', 'refused') not in world.store.rows


def test_an_account_that_left_this_log_releases_nothing(world):
    # The external marker is neither absent nor True: not even a reserved recording may commit here.
    pin = {'batch_engine': 'go', 'batch_engine_epoch': 1, EXTERNAL_PIN: False}
    world.store.rows['owners', KEY] = pin
    before = deepcopy(world.store.rows)
    assert release(world) is None and world.store.rows == before


def test_an_account_moved_to_go_releases_only_the_recordings_reserved_here(world):
    """The front piece is a reserved recording that is refused; the ordinary one behind it belongs to the Go log."""
    world.store.rows['owners', KEY] = {'batch_engine': 'go', 'batch_engine_epoch': 1}

    def reserve(name):
        row = world.store.rows['jobs', name]
        row.update(conversation_id=name, record_lane_owner='batch_sync_v1')
        row['projection_binding'].update(
            native_record=True, record_origin=True, target_conversation_id=name, segment_ids=[name]
        )

    reserve('first')
    job(world, capture_time_trust='untrusted')
    assert released(world) == []
    assert ('results', 'second') not in world.store.rows
    assert {c.args[0] for c in world.passed.labels.call_args_list} == {'before_connection', 'engine'}


def test_a_refused_account_of_the_front_piece_is_still_reported(world, monkeypatch):
    """The lane runs after a fence on the front piece, and without a release the caller sees that fence as before."""
    job(world, conversation_id='theirs')
    blocks(monkeypatch, 'recording_privacy_changed')
    world.store.rows['backlog_release', 'gate']['state'] = 'closed'
    world.store.rows['jobs', 'first'].update(stt_route={'stt_route': 'parakeet'})

    class Fenced(MemoryStore):
        def run(self, body):
            def attempt(tx):
                entry = body(tx)
                if isinstance(entry, dict) and entry.get('segment_id') == 'first':
                    raise BatchPrivacyBlocked('recording_privacy_changed')
                return entry

            return super().run(attempt)

    in_store(world, Fenced())
    with pytest.raises(BatchPrivacyBlocked):
        release(world)
    world.store.rows['backlog_release', 'gate']['state'] = 'open'
    assert release(world)['segment_id'] == 'second'


def test_damaged_recording_waits_only_for_its_own_window(world):
    row = recording(900, 1100, audio_files=[{'chunk_spans': 'z1:bad'}])
    world.facts.rows.append(row)
    assert released(world) == ['second']
    world.passed.labels.assert_called_once_with('damaged')
    assert world.store.rows['owners', KEY][checks.FIELD]['again'] is not None


def test_deleted_damage_does_not_hold_other_audio(world):
    world.facts.rows.append(recording(900, 1100, deleted=True, audio_files=[{'chunk_spans': 'z1:bad'}]))
    metric = 'omi_go_batch_session_audio_damaged_total'
    before = REGISTRY.get_sample_value(metric)
    assert released(world) == ['second']
    world.passed.labels.assert_called_once_with('damaged')
    assert REGISTRY.get_sample_value(metric) == before


def test_deleted_healthy_recording_still_counts_as_recorded(world):
    world.facts.rows.append(recording(900, 1100, deleted=True))
    assert released(world) == ['second']
    world.passed.labels.assert_called_once_with('recorded')


@pytest.mark.parametrize('keys', [[900, 1050], [900, 1020], ['bad']])
def test_damage_past_finished_at_is_not_released(keys):
    job = {
        'capture_at': 1050,
        'duration_seconds': 10,
        'conversation_id': 'own',
        'projection_binding': {'client_device_id': PHONE, 'target_conversation_id': 't'},
    }
    bad = {'started_at': 900, 'chunk_timestamps': keys, 'duration': 'bad', 'chunk_spans': 'z1:bad'}
    facts = Facts(rows=[recording(900, 1040, audio_files=[bad])])
    assert checks.already_recorded(facts, UID, job) is None
    assert checks.already_recorded(facts, UID, dict(job, capture_at=4600)) is False
    if keys == ['bad']:
        assert checks.already_recorded(facts, UID, dict(job, capture_at=1100)) is False
