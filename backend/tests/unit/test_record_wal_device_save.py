"""SCA-9435: an upload refused only for its device id is kept as an exact copy, and is still refused."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path

from google.api_core.exceptions import PreconditionFailed
import pytest

from config.record_audio import record_identity
from config.record_wal_duplicate import has_retained_custody, holds_original
from database import conversations_v3, record_wal_capacity as capacity, record_wal_handoff as receipts, record_wal_merge
from tests.unit.test_record_wal_device_shadow import NEW_ID, counts, phone  # noqa: F401
from tests.unit.test_record_wal_handoff import CID, NS, ROW_PATH, UID, Blob, world  # noqa: F401
from tests.unit.test_record_wal_packet_diff import _make_opus_pack_bytes
from tests.unit.test_record_wal_rollover import DEVICE, FIRST, ORIGIN, OWNER, client, rollover, session  # noqa: F401
from utils.batch_pipeline import record_wal_cleanup, record_wal_device_save as save
from utils.sync.lanes import parse_sync_filename_timestamp

REFUSAL = {'code': 'record_capture_conflict', 'detail': 'Retain local audio', 'retryable': False}
IDS = 'record_wal_device_original_ids_v1'
MARK = 'record_wal_device_original_v1'
PERCENT = 'RECORD_WAL_DEVICE_SAVE_PERCENT'
# Packets the recording never received.
MISSED = _make_opus_pack_bytes([bytes((0xF8, 200 + i)) for i in range(10)])


@pytest.fixture
def changed(phone, world, monkeypatch):  # noqa: F811
    """A phone whose id changed, sending audio its recording lacks. The recording did not roll over."""
    monkeypatch.setenv(PERCENT, '100')
    phone.rows[session(ORIGIN)]['conversation_id'] = CID
    phone.capture = datetime.fromtimestamp(parse_sync_filename_timestamp(phone.name), timezone.utc)
    phone.rows[ROW_PATH].update(
        started_at=phone.capture - timedelta(minutes=1), finished_at=phone.capture + timedelta(minutes=1)
    )

    def write(self, raw, **options):
        existing = self.bucket.rows.get(self.name)
        if options['if_generation_match'] != (existing or {}).get('generation', 0):
            raise PreconditionFailed('generation mismatch')
        if raw:
            assert existing and not existing['raw']
            self.bucket.attempts += 1
            if self.bucket.attempts == self.bucket.fail_at:
                raise OSError('write failed')
        self.bucket.rows[self.name] = dict(raw=raw, metadata=deepcopy(self.metadata), generation=2 if raw else 1)
        self.reload()
        if raw and self.bucket.after_upload:
            self.bucket.after_upload()

    monkeypatch.setattr(Blob, 'upload_from_string', write)
    phone.bucket, phone.client = world.bucket, world.client
    phone.send = lambda data=MISSED, headers=None, **kw: phone.post(data, headers={**NEW_ID, **(headers or {})}, **kw)
    return phone


def outcome(action):
    before = counts(save.results, 'result')
    response = action()
    after = counts(save.results, 'result')
    return response, [key[0] for key in after if after[key] != before.get(key, 0)]


def refused(response, *saved):
    assert response.status_code == 409, response.text
    if saved:
        digests = [hashlib.sha256(raw).hexdigest() for raw in saved]
        assert response.json() == {**REFUSAL, 'saved_sha256': digests}
        assert response.headers['X-Omi-Original-Saved'] == '1'
    else:
        assert response.json() == REFUSAL
        assert 'X-Omi-Original-Saved' not in response.headers


def nothing_saved(case, before):
    assert not case.bucket.rows and case.rows == before


def test_missing_audio_is_saved_read_back_and_still_refused(changed):
    before = deepcopy(changed.rows)
    response, result = outcome(changed.send)
    refused(response, MISSED)
    assert result == ['saved'] and len(changed.bucket.rows) == 1

    row = changed.rows[ROW_PATH]
    (job,) = row[IDS]
    # Only the marker and the private index change: no transcript, minutes or playback entry.
    assert row == {**before[ROW_PATH], MARK: 1, IDS: [job]}
    assert receipts.published_ids(row) == []
    for key, value in before.items():
        if key != ROW_PATH:
            assert changed.rows[key] == value
    stored = changed.rows[(NS + '_intakes', job)]
    assert stored['state'] == 'accepted' and stored['receipt']['sha256'] == hashlib.sha256(MISSED).hexdigest()
    # The copy belongs to the recording's own id. The phone's new one is kept beside it.
    assert stored['client_device_id'] == DEVICE
    assert stored['device_changed_upload']['client_device_id'].endswith('87654321')
    assert not {'outbox', 'obligation', 'quota_bytes', 'original_cleanup_at'} & stored.keys()
    assert capacity.sample(changed.client) == dict(bytes=0, files=0)


@pytest.mark.parametrize('redis_kept', [True, False])
def test_a_daily_retry_writes_nothing_more(changed, redis_kept):
    changed.send()
    before = deepcopy(changed.rows)
    if not redis_kept:
        changed.memo.clear()
    response, result = outcome(changed.send)
    refused(response, MISSED)
    assert result == ['already'] and changed.rows == before and changed.bucket.attempts == 1


def test_a_second_id_change_finds_the_same_copy(changed):
    changed.send()
    response, result = outcome(lambda: changed.send(headers={'X-Device-Id-Hash': 'abcdef01'}))
    refused(response, MISSED)
    assert result == ['already'] and changed.bucket.attempts == 1


def test_audio_the_recording_already_holds_is_not_copied(changed):
    before = deepcopy(changed.rows)
    response, result = outcome(lambda: changed.send(None))
    refused(response)
    assert result == ['held']
    nothing_saved(changed, before)
    # Within the count's memo the comparison is skipped. That must not be read as missing audio.
    response, result = outcome(lambda: changed.send(None))
    refused(response)
    assert result == ['repeat']
    nothing_saved(changed, before)


def test_several_files_count_as_saved_only_together(changed):
    second = _make_opus_pack_bytes([bytes((0xF8, 100 + i)) for i in range(10)])
    stamp = int(changed.capture.timestamp()) + 10
    extra = [('files', (f'audio_omi_opus_16000_1_fs320_{stamp}.bin', second, 'application/octet-stream'))]
    changed.bucket.fail_at = 2
    response, result = outcome(lambda: changed.send(extra=extra))
    refused(response)
    assert result == ['failed'] and len(changed.rows[ROW_PATH][IDS]) == 1
    # The next daily retry adds only the file that failed.
    changed.memo.clear()
    response, result = outcome(lambda: changed.send(extra=extra))
    refused(response, MISSED, second)
    assert result == ['saved'] and len(changed.rows[ROW_PATH][IDS]) == 2 and changed.bucket.attempts == 3


@pytest.mark.parametrize('percent', ['0', 'nonsense', '101', 'nan'])
def test_off_is_the_plain_refusal(changed, monkeypatch, percent):
    before = deepcopy(changed.rows)
    monkeypatch.setenv(PERCENT, percent)
    response, result = outcome(changed.send)
    refused(response)
    assert not result
    nothing_saved(changed, before)


@pytest.mark.parametrize(
    'change, expected',
    [
        (lambda rows: rows[ROW_PATH].update(external_data=None), ['skip_origin']),
        (lambda rows: rows.pop(session(ORIGIN)), ['skip_origin']),
        (lambda rows: rows[ROW_PATH].update(discarded=True), ['skip_lifecycle']),
        (lambda rows: rows[ROW_PATH].update(deleted_spans=[[1, 2]]), ['skip_lifecycle']),
        (lambda rows: rows[ROW_PATH].update(is_locked=True), ['skip_lifecycle']),
        (lambda rows: rows[ROW_PATH].update(merge_job_id='merging'), ['skip_lifecycle']),
        (lambda rows: rows[ROW_PATH].update(v3_audio_purge_pending=True), ['skip_lifecycle']),
        # Refused earlier, as own-key audio.
        (lambda rows: rows[ROW_PATH].update(uses_custom_stt=True), []),
        (lambda rows: rows[ROW_PATH].update(private_cloud_sync_enabled=False), ['skip_privacy']),
        (lambda rows: rows['users', UID].update(private_cloud_sync_enabled=False), ['skip_privacy']),
        (lambda rows: rows[ROW_PATH].pop('private_cloud_sync_enabled'), ['skip_privacy']),
        (lambda rows: rows[ROW_PATH].update(record_audio_closed=False), ['skip_open']),
        (lambda rows: rows[ROW_PATH].update(v3_derived=True), ['skip_owner']),
        (lambda rows: rows[ROW_PATH].update(started_at=None), ['skip_window']),
        (lambda rows: rows[ROW_PATH].update(finished_at=rows[ROW_PATH]['started_at'] - timedelta(1)), ['skip_window']),
        (
            lambda rows: rows.update({('users', UID, 'deleted_conversations', CID): {'conversation_id': CID}}),
            ['skip_privacy'],
        ),
    ],
)
def test_nothing_is_saved_without_every_check(changed, change, expected):
    change(changed.rows)
    before = deepcopy(changed.rows)
    response, result = outcome(changed.send)
    assert response.status_code == 409 and 'saved_sha256' not in response.json()
    assert result == expected
    nothing_saved(changed, before)


def test_another_platform_or_recording_id_is_not_saved(changed):
    before = deepcopy(changed.rows)
    response, result = outcome(lambda: changed.send(headers={'X-App-Platform': 'ios'}))
    refused(response)
    assert result == ['skip_platform']
    params = dict(conversation_id=CID, recording_session_id='second-phone')
    response, result = outcome(lambda: changed.send(params=params))
    refused(response)
    assert result == ['skip_origin']
    nothing_saved(changed, before)


def test_an_account_that_never_chose_follows_its_recordings_explicit_setting(changed):
    # The storage rule for every other upload: an absent account field means on, a recording must say so itself.
    del changed.rows['users', UID]['private_cloud_sync_enabled']
    response, result = outcome(changed.send)
    refused(response, MISSED)
    assert result == ['saved']


@pytest.mark.parametrize('held_by_go', [True, False])
def test_only_a_recording_go_holds_is_left_to_go(changed, world, held_by_go):  # noqa: F811
    changed.rows[OWNER]['batch_engine'] = 'go'
    if held_by_go:
        key = f'{UID}/{record_identity(UID, CID)[0]}'
        world.store.run(lambda tx: tx.put('content', key, {'engine': 'go'}))
    before = deepcopy(changed.rows)
    response, result = outcome(changed.send)
    assert response.status_code == 409
    assert ('saved_sha256' in response.json()) is not held_by_go
    if held_by_go:
        assert 'saved' not in result
        nothing_saved(changed, before)


@pytest.mark.parametrize('rolls_over', [False, True])
@pytest.mark.parametrize(
    'start, end, fits',
    [
        (0, 0.2, True),  # the file is 0.2 s long and starts at 0
        (0.1, 60, False),  # crosses the start
        (-60, 0.1, False),  # crosses the end
        (1, 60, False),  # just before the recording, where a deleted one may have been
        (-60, -1, False),  # just after it, where a later one may be
    ],
)
def test_only_audio_inside_the_recording_is_saved(changed, start, end, fits, rolls_over):
    if rolls_over:
        rolled_over(changed, changed.capture - timedelta(hours=1))
    changed.rows[ROW_PATH].update(
        started_at=changed.capture + timedelta(seconds=start), finished_at=changed.capture + timedelta(seconds=end)
    )
    before = deepcopy(changed.rows)
    response, result = outcome(changed.send)
    if fits:
        refused(response, MISSED)
        assert result == ['saved']
    else:
        refused(response)
        assert result == ['skip_window']
        nothing_saved(changed, before)


def rolled_over(case, earlier_end):
    """The recording id began in an earlier recording, whose own audio ends at ``earlier_end``."""
    case.rows[session(ORIGIN)]['conversation_id'] = ORIGIN
    case.rows[FIRST].update(started_at=earlier_end - timedelta(hours=1), finished_at=earlier_end)


def test_after_a_rollover_audio_clear_of_the_earlier_recording_is_saved(changed):
    rolled_over(changed, changed.capture - timedelta(minutes=3))
    response, result = outcome(changed.send)
    refused(response, MISSED)
    assert result == ['saved']


@pytest.mark.parametrize(
    'why, expected', [('overlaps', 'skip_window'), ('deleted', 'skip_privacy'), ('part_deleted', 'skip_window')]
)
def test_audio_of_an_earlier_recording_is_never_kept_under_a_later_one(changed, why, expected):
    rolled_over(changed, changed.capture - (timedelta(seconds=30) if why == 'overlaps' else timedelta(minutes=3)))
    if why == 'deleted':
        changed.rows[('users', UID, 'deleted_conversations', ORIGIN)] = {'conversation_id': ORIGIN}
    elif why == 'part_deleted':
        changed.rows[FIRST]['deleted_spans'] = [[1, 2]]
    before = deepcopy(changed.rows)
    response, result = outcome(changed.send)
    refused(response)
    assert result == [expected]
    nothing_saved(changed, before)


@pytest.mark.parametrize('failure', [('bad_checksum', True), ('size_delta', 1), ('fail_at', 1)])
def test_an_unverified_copy_is_never_reported(changed, monkeypatch, failure):
    with monkeypatch.context() as patch:
        patch.setattr(changed.bucket, *failure)
        response, result = outcome(changed.send)
        refused(response)
        assert result == ['failed'] and IDS not in changed.rows[ROW_PATH]
    changed.memo.clear()
    response, result = outcome(changed.send)
    refused(response, MISSED)
    assert result == ['saved'] and capacity.sample(changed.client) == dict(bytes=0, files=0)


@pytest.mark.parametrize('change', ['consent', 'conversation', 'removal', 'switch', 'recording'])
def test_erasure_or_refusal_during_a_save_leaves_no_copy(changed, monkeypatch, change):
    def mutate():
        if change == 'consent':
            changed.rows['users', UID]['private_cloud_sync_enabled'] = False
        elif change == 'conversation':
            changed.rows[('users', UID, 'deleted_conversations', CID)] = {'conversation_id': CID}
        elif change == 'removal':
            changed.rows[ROW_PATH]['v3_audio_purge_pending'] = True
        elif change == 'switch':
            monkeypatch.setenv(PERCENT, '0')
        else:
            changed.rows[ROW_PATH]['client_device_id'] = 'android_another1'

    changed.bucket.after_upload = mutate
    response, result = outcome(changed.send)
    refused(response)
    assert result and result != ['saved']
    assert not changed.bucket.rows and IDS not in changed.rows[ROW_PATH]
    assert capacity.sample(changed.client)['files'] == 0


def test_removing_the_audio_clears_the_saved_copies(changed):
    changed.send()
    row = changed.rows[ROW_PATH]
    # A merge would move the conversation away from its saved audio, so it waits.
    with pytest.raises(record_wal_merge.RetainedMergeDeferred):
        record_wal_merge.plan_retention({CID: row})
    row.update(recording=True, v3_audio_purge_pending=True)
    claim = conversations_v3.claim_audio_purge(UID, CID, firestore_client=changed.client)
    assert claim.custody_invalidated and claim.intakes == 'inline'
    # The fake client keeps the sentinel; Firestore removes the field.
    deleted = conversations_v3.firestore.DELETE_FIELD
    assert changed.rows[ROW_PATH][MARK] is deleted and changed.rows[ROW_PATH][IDS] is deleted


def test_a_merge_works_again_once_the_mark_clears(changed):
    changed.send()
    row = changed.rows[ROW_PATH]
    (job,) = row[IDS]
    with pytest.raises(record_wal_merge.RetainedMergeDeferred):
        record_wal_merge.plan_retention({CID: row})
    # The refusal wrote nothing, so the copy is still there.
    assert changed.rows[(NS + '_intakes', job)]['state'] == 'accepted' and len(changed.bucket.rows) == 1
    cleared = {key: value for key, value in row.items() if key not in (MARK, IDS)}
    assert record_wal_merge.plan_retention({CID: cleared}) == {}


def test_only_merges_and_erasure_see_the_mark(changed):
    """Finishing, retry and repair paths ask ``has_retained_custody`` or read #29729's own count. Neither may see a
    saved copy, or the conversation could be left unfinished."""
    changed.send()
    row = changed.rows[ROW_PATH]
    assert holds_original(row) and not has_retained_custody(row) and 'record_wal_original_v1' not in row
    receipts._require_unsettled(row)

    root = Path(save.__file__).parents[2]
    names = ('DEVICE_ORIGINAL', 'has_device_original', 'holds_original', 'record_wal_device_original')
    readers = {
        str(path.relative_to(root))
        for folder in ('config', 'database', 'models', 'routers', 'services', 'utils')
        for path in (root / folder).rglob('*.py')
        if any(name in path.read_text() for name in names)
    }
    assert readers == {
        # The fields, the store, its cleanup and the save itself.
        'config/record_wal_duplicate.py',
        'database/record_wal_handoff.py',
        'utils/batch_pipeline/record_wal_original.py',
        'utils/batch_pipeline/record_wal_cleanup.py',
        'utils/batch_pipeline/record_wal_device_save.py',
        # Erasure and merges. Add a path here only if refusing it cannot lose audio or leave a conversation unfinished.
        'database/conversations_v3.py',
        'database/record_audio.py',
        'database/record_wal_merge.py',
        'database/smart_merge.py',
        'utils/sync/assignment.py',
    }


def test_limits_leave_the_audio_on_the_phone(changed, monkeypatch):
    before = deepcopy(changed.rows)
    with monkeypatch.context() as patch:
        patch.setenv('RECORD_WAL_PENDING_OWNER_FILES', '0')
        response, result = outcome(changed.send)
        refused(response)
        assert result == ['capacity']
        nothing_saved(changed, before)
    changed.rows[ROW_PATH][MARK] = save.MAX_ORIGINALS
    changed.memo.clear()
    response, result = outcome(changed.send)
    refused(response)
    assert result == ['conversation_full'] and not changed.bucket.rows


def test_past_the_deadline_no_file_is_started(changed, monkeypatch):
    before = deepcopy(changed.rows)
    monkeypatch.setattr(save, 'DEADLINE_SECONDS', -1)
    monkeypatch.setattr(save.shadow, 'observe', lambda **_: _answer('partial'))
    response, result = outcome(changed.send)
    refused(response)
    assert result in ([], ['incomplete'], ['timed_out'])
    nothing_saved(changed, before)


async def _answer(value):
    return value


def test_cleanup_reclaims_an_interrupted_save(changed, world):  # noqa: F811
    changed.bucket.fail_at = 1
    changed.send()
    (reservation,) = [row for row in changed.rows.values() if row.get('state') == 'preparing']
    assert reservation['original_cleanup_at'] and changed.rows[ROW_PATH][MARK] == 1
    record_wal_cleanup.discard(world.store, deepcopy(reservation))
    assert not changed.bucket.rows and capacity.sample(changed.client)['files'] == 0


@pytest.mark.parametrize('percent, saved', [('100', True), ('0', False)])
def test_the_receipts_route_answers_the_same(changed, monkeypatch, percent, saved):
    monkeypatch.setenv(PERCENT, percent)
    response = changed.send(route='receipt')
    assert response.status_code == 409
    assert ('saved_sha256' in response.json()) is saved
