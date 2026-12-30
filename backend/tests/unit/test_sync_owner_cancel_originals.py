"""Which stored originals an owner's delete may erase, and when the upload's other recordings may be sent again.

The bucket below keeps the two rules that matter: an original is written once per file, and a file sent again
under another upload reuses the stored object together with the tag of the upload that wrote it first.
"""

from copy import deepcopy
import json
from types import SimpleNamespace
from typing import Any, cast

import pytest

from database import archive_links
from database.batch_pipeline_purge import trimmed_intake
from tests.unit import test_sync_owner_cancel_legacy as legacy
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from tests.unit.test_sync_owner_cancel import CONTENT, JOB, OWNER, FakeEraser, admit, cancel, poll, publish, recognise
from utils.batch_pipeline.owner_cancel import CancelResult, OriginalsUnproven, Outcome
from utils.batch_pipeline.owner_cancel_erase import FirestoreEraser
from utils.batch_pipeline.scheduler import requeue_due_retry
from utils.other import storage

HOUR = 3600.0


class Bucket:
    def __init__(self):
        self.tags = {}

    def write(self, name, upload):
        path = f'raw-mobile-batch/{OWNER}/{name}/digest.bin'
        self.tags.setdefault(path, {'sync_job_id': upload.removeprefix('bp_')})
        return path

    def list_blobs(self, *, prefix, versions):
        def blob(path):
            delete = lambda **_: self.tags.pop(path)
            return SimpleNamespace(name=path, metadata=self.tags[path], generation=1, metageneration=1, delete=delete)

        return [blob(path) for path in list(self.tags) if path.startswith(prefix)]


@pytest.fixture
def bucket(monkeypatch):
    made = Bucket()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda _: made))
    return made


class _Rows:
    """The owner's conversations and deletion markers of a ``MemoryStore``, read the way the eraser reads them."""

    def __init__(self, store, path=()):
        self.store, self.path = store, path

    def collection(self, name):
        return _Rows(self.store, (*self.path, name))

    document = collection

    def get(self, _fields=None):
        _, uid, table, conversation_id = self.path
        return SimpleNamespace(to_dict=lambda: self.store.rows.get((table, f'{uid}/{conversation_id}')))


class StoredOriginals(FakeEraser):
    def erase_archives(self, uid, job_id, *what, **more):
        super().erase_archives(uid, job_id, *what, **more)  # The failures a test asks for.
        FirestoreEraser('synthetic', client=_Rows(self.store)).erase_archives(uid, job_id, *what, **more)


class LegacyStoredOriginals(legacy.FakeLegacyEraser):
    def erase_archives(self, uid, job_id, paths=()):
        FirestoreEraser('synthetic').erase_archives(uid, job_id, paths)


def upload_of_two(bucket, *, listed, names='ab', pieces='ab'):
    paths = [bucket.write(name, JOB) for name in names]
    store = MemoryStore()
    admit(store, list(pieces))
    store.rows['intakes', JOB].update(total_files=len(names), **({'raw_capture_paths': paths} if listed else {}))
    return store, paths


def of_two_files(bucket, reuse_key='file-a', **row):
    """Two recordings of one upload; the text of the first is in a conversation, and its file would be recognised."""
    store, paths = upload_of_two(bucket, listed=True, names=[f'omi_opus_16000_1_{at}.bin' for at in (10, 60)])
    store.rows['jobs', 'b'].update(capture_at=60, **row)
    publish(store, 'a', 'conversation', reuse_key=reuse_key)
    return store, paths


def of_one_file(bucket, **more):
    """One recording in two pieces; the text of the first is in a conversation."""
    store, (path,) = upload_of_two(bucket, listed=True, names=['omi_opus_16000_1_10.bin'])
    store.rows['content', f'{OWNER}/{CONTENT}']['batch_pipeline'] = {'segment_ids': ['a', 'b']}
    publish(store, 'a', 'conversation', **more)
    return store, path


def asked(store, **failure):
    """The first request is recorded, and its erasure fails."""
    failing = StoredOriginals(store, **(failure or {'fail_archives': 1}))
    assert cancel(store, failing).outcome is Outcome.IN_PROGRESS
    assert store.rows['intakes', JOB]['owner_cancelled_at'] == 100.0


def left_alone(store, bucket, **kwargs):
    """409: nothing of the upload was stopped, erased or recorded, so the phone sees an upload that goes on."""
    rows, tags = deepcopy(store.rows), deepcopy(bucket.tags)
    assert cancel(store, StoredOriginals(store), **kwargs).outcome is Outcome.IN_PROGRESS
    return (store.rows, bucket.tags) == (rows, tags)


def test_an_upload_without_a_list_is_released_once_nothing_names_it(bucket):
    store, (_, b) = upload_of_two(bucket, listed=False)
    other = bucket.write('other', 'another-upload')
    eraser = StoredOriginals(store)

    first = cancel(store, eraser)
    assert (first.outcome, first.erasure) == (Outcome.CANCELLED, 'pending')
    assert list(bucket.tags) == [other]
    assert poll(store)['status'] == 'failed'  # the phone sends b again

    assert bucket.write('b', 'sent-again') == b
    for day in range(1, 4):
        again = cancel(store, eraser, now=day * 24 * HOUR)
        assert (again.outcome, again.erasure) == (Outcome.CANCELLED, 'pending')
        assert set(bucket.tags) == {other, b}
        assert poll(store)['status'] == 'failed'
    for later in (dict(erase=False), dict(eraser=StoredOriginals(store, fail_archives=1))):  # A hold, a failure.
        again = cancel(store, **{'eraser': eraser, 'now': 98 * HOUR, **later})
        assert (again.outcome, again.erasure) == (Outcome.CANCELLED, 'pending')
        assert poll(store)['status'] == 'failed'

    for path in (other, b):  # both have their conversation now
        bucket.tags[path]['conversation_id'] = 'conversation'
    assert cancel(store, eraser, now=99 * HOUR).erasure == 'complete'
    assert set(bucket.tags) == {other, b}
    assert not {'owner_cancel_unproven', 'owner_cancel_shared'} & set(store.rows['intakes', JOB])


def test_an_upload_without_a_list_waits_while_an_original_of_its_own_cannot_be_read(bucket, monkeypatch):
    store, (a, b) = upload_of_two(bucket, listed=False)
    bucket.write('other', 'another-upload')
    linked = storage._archive_linked
    unreadable = {'on': True}
    monkeypatch.setattr(
        storage,
        '_archive_linked',
        lambda tags, skip: None if unreadable['on'] and tags is bucket.tags.get(b) else linked(tags, skip),
    )
    eraser = StoredOriginals(store)
    for hour in range(3):
        assert cancel(store, eraser, now=100 + hour * HOUR).outcome is Outcome.IN_PROGRESS
        assert a not in bucket.tags and b in bucket.tags
        assert poll(store)['status'] == 'processing'
    unreadable['on'] = False
    assert cancel(store, eraser, now=9 * HOUR).outcome is Outcome.CANCELLED
    assert b not in bucket.tags


def test_the_release_needs_the_fence(bucket):
    store, _ = upload_of_two(bucket, listed=False)
    bucket.write('other', 'another-upload')

    class Changed(StoredOriginals):
        def erase_archives(self, uid, job_id, *what, **more):
            store.rows['intakes', JOB]['owner_id'] = 'somebody-else'
            super().erase_archives(uid, job_id, *what, **more)

    assert cancel(store, Changed(store)).outcome is Outcome.IN_PROGRESS
    assert 'owner_cancel_unproven' not in store.rows['intakes', JOB]


LISTS = {'whole': 'ab', 'only the other one': 'b', 'empty': '', 'none': None}


def with_list(row, listed, paths):
    row.pop('raw_capture_paths', None)
    if listed is not None:
        row['raw_capture_paths'] = [path for path in paths if path.split('/')[2] in listed]


@pytest.mark.parametrize('listed', LISTS.values(), ids=LISTS)
@pytest.mark.parametrize('why', ['erasure failed', 'legal hold', 'still running'])
def test_nothing_is_sent_again_before_the_erasure_whatever_the_list_says(bucket, listed, why):
    store, paths = upload_of_two(bucket, listed=True)
    with_list(store.rows['intakes', JOB], listed, paths)
    if why == 'still running':
        store.rows['jobs', 'b'].update(state='leased', token='worker', lease_until=220.0)
    if why == 'erasure failed':
        asked(store, fail_units=1)
        assert poll(store)['status'] == 'processing'
    else:
        assert left_alone(store, bucket, erase=why != 'legal hold')
    assert set(bucket.tags) == set(paths)


@pytest.mark.parametrize('listed', LISTS.values(), ids=LISTS)
@pytest.mark.parametrize('why', ['erasure failed', 'legal hold'])
def test_a_legacy_upload_sends_nothing_again_before_its_originals_are_erased(bucket, listed, why):
    a, b = (bucket.write(name, legacy.JOB) for name in 'ab')
    store = legacy.MemoryLegacyStore()
    legacy.held_upload(store)
    with_list(store.rows['ledger', OWNER, legacy.CONTENT], listed, (a, b))
    eraser = LegacyStoredOriginals(store, fail_holds=1 if why == 'erasure failed' else 0)
    assert legacy.cancel(store, eraser, erase=why != 'legal hold').outcome is Outcome.IN_PROGRESS
    assert set(bucket.tags) == {a, b}
    second = legacy.cancel(store, eraser, now=legacy.NOW + 300)
    assert (second.outcome, second.erasure) == (Outcome.CANCELLED, 'complete')
    assert not bucket.tags


def test_a_legacy_upload_without_a_list_is_released_once_nothing_names_it(bucket):
    _, b = (bucket.write(name, legacy.JOB) for name in 'ab')
    other = bucket.write('other', 'another-upload')
    store = legacy.MemoryLegacyStore()
    legacy.held_upload(store)
    del store.rows['ledger', OWNER, legacy.CONTENT]['raw_capture_paths']
    eraser = LegacyStoredOriginals(store)
    for hour in range(3):
        result = legacy.cancel(store, eraser, now=legacy.NOW + hour * HOUR)
        assert (result.outcome, result.erasure) == (Outcome.CANCELLED, 'pending')
        assert bucket.write('b', 'sent-again') == b and set(bucket.tags) == {other, b}


@pytest.mark.parametrize('files', [1, 2])
def test_a_piece_that_waits_for_the_allowance_after_the_request_is_erased(bucket, files):
    names = 'ab'[:files]
    paths = [bucket.write(name, JOB) for name in names]
    store = MemoryStore()
    admit(store, list(names))
    store.rows['intakes', JOB].update(total_files=files, raw_capture_paths=paths)
    store.rows['jobs', 'a'].update(state='leased', token='worker', lease_until=220.0)
    eraser = StoredOriginals(store)
    assert cancel(store, eraser).outcome is (Outcome.IN_PROGRESS if files > 1 else Outcome.CANCELLED)

    held = {'outcome': 'held', 'reason': 'allowance_exhausted', 'at': 140.0}
    retry = {'state': 'retry', 'token': '', 'lease_until': 0.0, 'available_at': 150.0, 'merge_pending': True}
    store.rows['jobs', 'a'].update(retry, result=None, compute_decision=held)
    assert store.run(lambda tx: requeue_due_retry(tx, tx.get('jobs', 'a'), 160.0)) == 'allowance_parked'
    assert store.rows['jobs', 'a']['allowance_held_at'] is not None

    result = cancel(store, eraser, now=400.0)
    assert (result.outcome, result.erasure) == (Outcome.CANCELLED, 'complete')
    assert not bucket.tags and ('jobs', 'a') not in store.rows


def test_a_completed_mark_after_the_request_proves_nothing_about_the_other_recording(bucket):
    store, (a, b) = upload_of_two(bucket, listed=True)
    asked(store, fail_units=1)
    result = {'new_memories': ['one'], 'updated_memories': [], 'failed_segments': 0, 'total_segments': 2, 'errors': []}
    store.rows['content', f'{OWNER}/{CONTENT}'].update(status='completed', result=result)

    assert cancel(store, StoredOriginals(store, fail_units=1), now=200.0).outcome is Outcome.IN_PROGRESS
    assert set(bucket.tags) == {a, b}
    assert poll(store)['status'] == 'processing'  # the phone keeps b's file


def test_a_finished_erasure_with_text_never_calls_the_other_recording_synced(bucket):
    store, _ = of_two_files(bucket)
    eraser = StoredOriginals(store)
    cancel(store, eraser)
    assert store.rows['intakes', JOB]['owner_cancel_erased_at'] == 100.0
    store.rows['conversations', f'{OWNER}/conversation'] = {'deleted': True}
    result = cancel(store, eraser, now=200.0)
    assert (result.outcome, result.conversation_ids) == (Outcome.ALREADY_PROCESSED, ())
    status = poll(store)
    assert status['status'] == 'processing' and status['successful_segments'] == 0


@pytest.mark.parametrize('last, proven', [('another-upload', False), ('unreadable', True), (None, None)])
def test_the_last_look_at_the_bucket_decides(bucket, monkeypatch, last, proven):
    """An original of this upload is written while the first ones are erased, so the bucket is listed a third time."""
    bucket.write('a', 'upload')
    looks, listing, linked = [], bucket.list_blobs, storage._archive_linked

    def list_blobs(*, prefix, versions):
        if prefix.startswith('raw-mobile-batch/'):
            looks.append(prefix)
            if len(looks) == 2:
                bucket.write('late', 'upload')
            if len(looks) == 3 and last:
                bucket.write('last', 'upload' if last == 'unreadable' else last)
        return listing(prefix=prefix, versions=versions)

    monkeypatch.setattr(bucket, 'list_blobs', list_blobs)
    monkeypatch.setattr(
        storage,
        '_archive_linked',
        lambda tags, skip: None if last == 'unreadable' and len(looks) == 3 else linked(tags, skip),
    )
    if last is None:
        assert storage.delete_unlinked_upload_archives(OWNER, 'upload') == 2 and not bucket.tags
        return
    with pytest.raises(storage.ArchiveReceiptIncomplete) as refused:
        storage.delete_unlinked_upload_archives(OWNER, 'upload')
    assert len(looks) == 3 and len(bucket.tags) == 1
    assert isinstance(refused.value, storage.ArchiveOwnershipUnresolved) is not proven


COMPLETED = {'errors': [], 'failed_segments': 0, 'total_segments': 1}


@pytest.mark.parametrize('ended', [None, {'status': 'owner_cancelled'}, {'status': 'completed', 'result': COMPLETED}])
def test_an_open_request_leaves_the_original_to_a_later_upload_that_go_works_on(bucket, ended):
    """That upload has no units here. Only the content row names it."""
    path = bucket.write('omi_opus_16000_1_10.bin', JOB)
    store = MemoryStore()
    admit(store, ['a'])
    store.rows['intakes', JOB]['raw_capture_paths'] = [path]
    del store.rows['content', f'{OWNER}/{CONTENT}']
    assert cancel(store, StoredOriginals(store, fail_archives=1)).erasure == 'pending'
    later = {'status': 'processing', 'job_id': 'bp_go_later', 'engine': 'go'}
    store.rows['content', f'{OWNER}/{CONTENT}'] = dict(later)
    result = cancel(store, StoredOriginals(store), now=400.0)
    assert (result.outcome, result.erasure, list(bucket.tags)) == (Outcome.CANCELLED, 'pending', [path])
    assert store.rows['content', f'{OWNER}/{CONTENT}'] == later
    store.rows['content', f'{OWNER}/{CONTENT}'] = {**later, **ended} if ended else {}
    assert cancel(store, StoredOriginals(store), now=500.0).erasure == 'complete' and not bucket.tags


def after_the_end_dates(store):
    """Firestore removes every row whose ``expires_at`` has passed."""
    store.rows = {key: row for key, row in store.rows.items() if not row.get('expires_at')}


@pytest.mark.parametrize('again', ['legal hold', 'erasure failed'])
def test_an_open_request_never_ends_by_a_date_set_after_it(bucket, again):
    """The running piece closes without text after the request, and completion dates the rows of the upload."""
    store = MemoryStore()
    admit(store, ['a'])
    store.rows['intakes', JOB]['raw_capture_paths'] = [bucket.write('a', JOB)]
    store.rows['jobs', 'a'].update(state='leased', token='worker', lease_until=220.0)
    cancel(store, StoredOriginals(store), erase=again != 'legal hold')
    publish(store, 'a', None, disposition='superseded')
    for key in (('intakes', JOB), ('jobs', 'a'), ('results', 'a')):
        store.rows[key]['expires_at'] = 'in 45 days'

    failing = StoredOriginals(store, fail_units=1)
    for _ in range(2):  # The second time the piece is stopped already.
        failing.fail_units = 1
        assert cancel(store, failing, now=400.0, erase=again != 'legal hold').outcome is Outcome.CANCELLED
        assert 'expires_at' not in store.rows['intakes', JOB]
        if again == 'erasure failed':
            assert not any('expires_at' in store.rows[table, 'a'] for table in ('jobs', 'results'))
            store.rows['jobs', 'a']['expires_at'] = store.rows['results', 'a']['expires_at'] = 'by an older release'
            store.rows['intakes', JOB]['expires_at'] = 'by an older release'
    cancel(store, failing, now=500.0, erase=False)

    after_the_end_dates(store)
    last = cancel(store, StoredOriginals(store), now=9e6)
    assert (last.outcome, last.erasure) == (Outcome.CANCELLED, 'complete')
    assert not bucket.tags


@pytest.mark.parametrize('how', ['rows reached their end date', 'conversation deleted'])
def test_text_the_upload_once_had_is_remembered_while_the_request_waits(bucket, how):
    """Otherwise the phone would send the other recording again and its text would be there twice, or again."""
    store, _ = of_two_files(bucket)
    asked(store)
    if how == 'conversation deleted':
        store.rows['results', 'a'] = {'segment_id': 'a', 'projection_state': 'erased'}
        store.rows['conversations', f'{OWNER}/conversation'] = {'deleted': True}
    else:
        store.rows['jobs', 'a']['expires_at'] = store.rows['results', 'a']['expires_at'] = 'passed'
        after_the_end_dates(store)
    for _ in range(2):
        last = cancel(store, StoredOriginals(store), now=9e6)
        assert last.outcome is Outcome.ALREADY_PROCESSED
        assert last.conversation_ids == (() if how == 'conversation deleted' else ('conversation',))
        assert poll(store)['status'] == 'processing'


def test_two_requests_at_once_get_the_same_answer(bucket):
    store, _ = of_two_files(bucket)
    answers = []

    class Overtaken(StoredOriginals):
        def settle_siblings(self, uid, stopped, published):
            answers.append(cancel(store, StoredOriginals(store), now=200.0))
            super().settle_siblings(uid, stopped, published)

    answers.append(cancel(store, Overtaken(store)))
    assert answers == [CancelResult(Outcome.ALREADY_PROCESSED, ('conversation',))] * 2
    assert poll(store)['status'] == 'failed'
    assert store.rows['intakes', JOB]['owner_cancel_erased_at'] == 200.0  # The first to finish has the last word.
    assert 'expires_at' in store.rows['content', f'{OWNER}/{CONTENT}']


def purge(store, segment, conversation_id):
    """What the deletion of a conversation leaves of one unit (``database/batch_pipeline_purge.py``)."""
    del store.rows['jobs', segment]
    store.rows['results', segment] = {'segment_id': segment, 'projection_state': 'erased'}
    store.rows['conversations', f'{OWNER}/{conversation_id}'] = {'deleted': True}
    store.rows['intakes', JOB] = trimmed_intake(store.rows['intakes', JOB], {segment}, {})


@pytest.mark.parametrize('conversation', ['deleted', 'merged into another', 'its second one stays'])
def test_originals_without_a_list_go_with_the_text_only_when_all_of_it_was_deleted(bucket, conversation):
    store, paths = upload_of_two(bucket, listed=False, names='a')  # one recording in two pieces
    other = bucket.write('other', 'another-upload')
    publish(store, 'a', 'conversation', reuse_key='file-a')
    if conversation == 'its second one stays':
        parts = {part: {'conversation_id': cid} for part, cid in enumerate(('conversation', 'second'))}
        store.rows['results', 'a']['projection_parts'] = parts
        store.rows['conversations', f'{OWNER}/second'] = {'title': 'the rest'}
    asked(store, fail_units=1)
    purge(store, 'a', 'conversation')
    if conversation == 'merged into another':
        store.rows['conversations', f'{OWNER}/conversation']['sync_merged_into'] = 'survivor'
    store.rows['conversations', f'{OWNER}/survivor'] = {'title': 'both'}
    last = cancel(store, StoredOriginals(store), now=400.0)
    left = {'deleted': (), 'merged into another': ('survivor',), 'its second one stays': ('second',)}
    assert (last.outcome, last.conversation_ids) == (Outcome.ALREADY_PROCESSED, left[conversation])
    assert set(bucket.tags) == ({other} if conversation == 'deleted' else {other, *paths})
    assert poll(store)['status'] == 'processing'


def test_the_original_of_one_recording_goes_when_all_its_text_was_deleted(bucket):
    store, path = of_one_file(bucket)
    assert cancel(store, StoredOriginals(store)).outcome is Outcome.ALREADY_PROCESSED
    assert list(bucket.tags) == [path] == store.rows['intakes', JOB]['raw_capture_paths']

    store, path = of_one_file(bucket)
    asked(store)
    purge(store, 'a', 'conversation')
    assert cancel(store, StoredOriginals(store), now=400.0).outcome is Outcome.ALREADY_PROCESSED
    assert not bucket.tags and store.rows['intakes', JOB]['raw_capture_paths'] == []


DELETED, MOVED = {'erases_voice_samples': False}, {'erases_voice_samples': True, 'sync_merged_into': 'survivor'}
BY_HAND = {'erases_voice_samples': False, 'kept_by_merge': True}


@pytest.mark.parametrize(
    'markers, target, gone',
    [
        ([DELETED], None, True),
        ([DELETED, {'erases_voice_samples': True}], None, True),
        ([DELETED, None], None, False),
        ([{'deleted_at': 'some time'}], None, False),
        ([], None, False),
        ([MOVED], None, False),
        ([MOVED, {'survivor': DELETED}], None, True),
        ([MOVED, {'survivor': {**DELETED, 'sync_merged_into': 'c0'}}], None, False),  # a circle proves nothing
        ([BY_HAND], None, False),
        ([BY_HAND], 'survivor', False),
        ([BY_HAND, {'survivor': DELETED}], 'survivor', True),
    ],
)
def test_text_counts_as_deleted_only_when_the_owner_deleted_every_conversation(monkeypatch, markers, target, gone):
    store, ids = MemoryStore(), []
    for index, marker in enumerate(markers):
        if marker and 'survivor' in marker:
            store.rows['deleted_conversations', f'{OWNER}/survivor'] = marker['survivor']
            continue
        ids.append(f'c{index}')
        if marker:
            store.rows['deleted_conversations', f'{OWNER}/c{index}'] = marker
    monkeypatch.setattr(archive_links, 'manual_target', lambda client, uid, cid, tx: target)
    assert FirestoreEraser('synthetic', client=cast(Any, _Rows(store))).text_deleted(OWNER, ids) is gone


def file_under(bucket, *ids):
    """The follow-up of an upload files every original of it under all its conversations."""
    for tags in bucket.tags.values():
        tags[archive_links.FINAL] = json.dumps(sorted(ids))


@pytest.mark.parametrize(
    'filed, moved_to, goes',
    [
        (['conversation'], None, True),
        (['conversation', 'survivor'], 'survivor', True),
        (['conversation', 'of-another-upload'], None, False),
        (['survivor'], None, False),
        (['of-another-upload'], 'deleted', True),
    ],
)
def test_the_filing_of_the_whole_upload_does_not_keep_a_deleted_recording(bucket, filed, moved_to, goes):
    store, (a, b) = of_two_files(bucket)
    asked(store)
    if moved_to == 'deleted':
        store.rows['deleted_conversations', f'{OWNER}/of-another-upload'] = DELETED
    elif moved_to:
        store.rows['conversations', f'{OWNER}/conversation'] = {'deleted': True, 'sync_merged_into': moved_to}
        store.rows['conversations', f'{OWNER}/{moved_to}'] = {'title': 'both'}
    file_under(bucket, *filed)
    assert cancel(store, StoredOriginals(store), now=400.0).outcome is Outcome.ALREADY_PROCESSED
    assert set(bucket.tags) == ({a} if goes else {a, b})


def test_an_original_of_no_known_upload_is_judged_by_its_filing_alone(bucket):
    store, _ = upload_of_two(bucket, listed=False)
    other = bucket.write('other', 'another-upload')
    publish(store, 'a', 'conversation')
    file_under(bucket, 'conversation')
    before = set(bucket.tags)
    with pytest.raises(OriginalsUnproven):
        eraser = FirestoreEraser('synthetic', client=cast(Any, _Rows(store)))
        bucket.write('unfiled', 'another-upload')
        eraser.erase_archives(OWNER, JOB, own=('conversation',))
    assert set(bucket.tags) > before and other in before


@pytest.mark.parametrize('how', ['deleted', 'merged into another', 'the other one was deleted too'])
@pytest.mark.parametrize('marker', ['there', 'reached its end date'])
@pytest.mark.parametrize('filed', [True, False])
def test_a_conversation_deleted_before_the_request(bucket, monkeypatch, filed, marker, how):
    """Its piece is off the intake, and nothing there says whether the words are gone or in another conversation."""
    store, path = of_one_file(bucket, reuse_key='file-a')
    purge(store, 'a', 'conversation')
    if marker != 'there':
        del store.rows['results', 'a']
    store.rows['deleted_conversations', f'{OWNER}/conversation'] = DELETED if how == 'deleted' else BY_HAND
    monkeypatch.setattr(archive_links, 'manual_target', lambda *_: None if how == 'deleted' else 'survivor')
    if how == 'the other one was deleted too':
        store.rows['deleted_conversations', f'{OWNER}/survivor'] = DELETED
    if filed:
        file_under(bucket, 'conversation')
    asked(store)
    for now in (400.0, 500.0):
        last = cancel(store, StoredOriginals(store), now=now)
        assert (last.outcome, last.conversation_ids) == (Outcome.ALREADY_PROCESSED, ())
        assert poll(store)['status'] == 'processing'  # the deleted words are not sent again
    assert list(bucket.tags) == ([path] if filed and how == 'merged into another' else [])
    assert store.rows['intakes', JOB]['raw_capture_paths'] == [path]  # so an original that stayed can be found


@pytest.mark.parametrize('found', ['nothing yet', 'the follow-up', 'the purge', 'the purge and the end date'])
@pytest.mark.parametrize('how', ['deleted', 'merged'])
def test_words_deleted_before_the_request_do_not_come_back_with_the_other_recordings(bucket, found, how):
    """a's conversation is deleted, b was deleted on the phone, c waits. Sent again, the upload would bring a back."""
    names = [f'omi_opus_16000_1_{at}.bin' for at in (10, 9000, 20000)]
    store, _ = upload_of_two(bucket, listed=True, names=names, pieces='abc')
    store.rows['content', f'{OWNER}/{CONTENT}']['batch_pipeline'] = {'segment_ids': ['a', 'b', 'c']}
    store.rows['jobs', 'b']['capture_at'], store.rows['jobs', 'c']['capture_at'] = 9000, 20000
    publish(store, 'a', 'conversation', reuse_key='file-a')
    store.rows['deleted_conversations', f'{OWNER}/conversation'] = BY_HAND if how == 'merged' else DELETED
    if found.startswith('the purge'):
        purge(store, 'a', 'conversation')
        if found != 'the purge':
            del store.rows['results', 'a']
    elif found == 'the follow-up':
        deleted = {'conversation_id': None, 'disposition': 'output_deleted'}
        store.rows['results', 'a'].update(projection=deleted, projection_state='ready')
    store.rows['conversations', f'{OWNER}/conversation'] = {'deleted': True}
    for now in (100.0, 400.0):
        assert left_alone(store, bucket, now=now)
    for segment in 'bc':
        publish(store, segment, f'conversation-{segment}')
    result = {'new_memories': ['conversation-b', 'conversation-c'], 'updated_memories': [], 'errors': []}
    store.rows['content', f'{OWNER}/{CONTENT}'].update(
        status='completed', result={**result, 'failed_segments': 0, 'total_segments': 3}
    )
    last = cancel(store, StoredOriginals(store), now=900.0)
    assert (last.outcome, last.conversation_ids) == (
        Outcome.ALREADY_PROCESSED,
        ('conversation-b', 'conversation-c'),
    )
    assert 'owner_cancelled_at' not in store.rows['intakes', JOB]  # nothing ever asked the phone for a's file


@pytest.mark.parametrize('found', ['nothing yet', 'the follow-up', 'the purge, but not on the intake'])
@pytest.mark.parametrize('state', ['ready', 'quarantine_held'])
def test_a_deletion_counts_before_the_purge_of_the_conversation_is_done(bucket, found, state):
    """A deletion hides the conversation at once; the rows of its pieces go later."""
    store, _ = of_two_files(bucket)
    assert cancel(store, StoredOriginals(store)).outcome is Outcome.ALREADY_PROCESSED
    assert poll(store)['status'] == 'failed'
    store.rows['conversations', f'{OWNER}/conversation'] = {'deleted': True}
    store.rows['deleted_conversations', f'{OWNER}/conversation'] = DELETED
    if found == 'the follow-up':
        deleted = {'conversation_id': None, 'disposition': 'output_deleted'}
        store.rows['results', 'a'].update(projection=deleted, projection_state=state)
    elif found != 'nothing yet':
        intake = {**store.rows['intakes', JOB]}
        purge(store, 'a', 'conversation')
        store.rows['intakes', JOB] = intake
    for now in (400.0, 500.0):
        last = cancel(store, StoredOriginals(store), now=now)
        assert (last.outcome, last.conversation_ids) == (Outcome.ALREADY_PROCESSED, ())
        assert poll(store)['status'] == 'processing'  # ``failed`` would send the deleted words again


@pytest.mark.parametrize(
    'state, job', [('pending', {}), ('ready', {'speech_redrive': {'state': 'prepared'}, 'state': 'committed'})]
)
def test_a_piece_whose_follow_up_met_a_deletion_is_not_called_settled_while_it_runs(bucket, state, job):
    store, _ = of_one_file(bucket)
    store.rows['jobs', 'a'].update(job)
    store.rows['results', 'a'].update(
        projection_state=state, projection={'conversation_id': None, 'disposition': 'output_deleted'}
    )
    assert cancel(store, StoredOriginals(store)).erasure == 'pending'
    assert 'owner_cancel_erased_at' not in store.rows['intakes', JOB]


def test_nothing_is_sent_again_while_one_of_two_conversations_is_deleted(bucket):
    names = [f'omi_opus_16000_1_{at}.bin' for at in (10, 9000, 20000)]
    store, _ = upload_of_two(bucket, listed=True, names=names, pieces='abc')
    store.rows['jobs', 'b']['capture_at'], store.rows['jobs', 'c']['capture_at'] = 9000, 20000
    publish(store, 'a', 'conversation', reuse_key='file-a')
    publish(store, 'b', 'second', reuse_key='file-b')
    assert cancel(store, StoredOriginals(store)).conversation_ids == ('conversation', 'second')
    assert poll(store)['status'] == 'failed'  # the phone sends c again
    store.rows['conversations', f'{OWNER}/second'] = {'deleted': True}
    assert cancel(store, StoredOriginals(store), now=400.0).conversation_ids == ('conversation',)
    assert poll(store)['status'] == 'processing'


def test_a_piece_off_the_intake_whose_receipt_still_names_its_conversation_keeps_the_original(bucket):
    store, path = of_one_file(bucket)
    store.rows['intakes', JOB] = trimmed_intake(store.rows['intakes', JOB], {'a'}, {})
    del store.rows['jobs', 'a']
    for now in (100.0, 200.0):
        last = cancel(store, StoredOriginals(store), now=now)
    assert (last.outcome, last.conversation_ids) == (Outcome.ALREADY_PROCESSED, ('conversation',))
    assert list(bucket.tags) == [path]


def test_a_merge_while_the_request_waits_keeps_the_original_of_the_text(bucket):
    store, (a, _) = of_two_files(bucket)
    asked(store)
    purge(store, 'a', 'conversation')
    store.rows['conversations', f'{OWNER}/conversation']['sync_merged_into'] = 'survivor'
    assert cancel(store, StoredOriginals(store), now=400.0).outcome is Outcome.ALREADY_PROCESSED
    assert list(bucket.tags) == [a]


def test_a_stopped_piece_that_a_deleted_conversation_took_had_no_text(bucket):
    store, _ = upload_of_two(bucket, listed=True)
    store.rows['content', f'{OWNER}/{CONTENT}']['batch_pipeline'] = {'segment_ids': ['a', 'b']}
    asked(store, fail_units=1)
    purge(store, 'a', 'conversation')
    last = cancel(store, StoredOriginals(store), now=400.0)
    assert (last.outcome, last.erasure) == (Outcome.CANCELLED, 'complete') and not bucket.tags


@pytest.mark.parametrize('when', ['request open', 'request settled', 'rows ended'])
def test_a_deleted_conversation_is_not_sent_again(bucket, when):
    store, (a, _) = of_two_files(bucket)
    if when == 'request open':
        asked(store)
    else:
        assert cancel(store, StoredOriginals(store)).outcome is Outcome.ALREADY_PROCESSED
        assert poll(store)['status'] == 'failed'
    if when == 'rows ended':  # The unit's own end date: its conversation stays.
        del store.rows['jobs', 'a'], store.rows['results', 'a']
    else:
        purge(store, 'a', 'conversation')
    assert poll(store)['status'] == 'processing'
    last = cancel(store, StoredOriginals(store), now=400.0)
    assert last.outcome is Outcome.ALREADY_PROCESSED
    assert last.conversation_ids == (('conversation',) if when == 'rows ended' else ())
    assert poll(store)['status'] == 'processing'
    # An original kept by an earlier erasure is not looked at again here.
    assert list(bucket.tags) == ([] if when == 'request open' else [a])


def test_a_unit_with_some_text_in_a_deleted_conversation_is_remembered(bucket):
    """The unit still ran at the request, so the deletion of its conversation is all that ends it."""
    store, _ = of_one_file(bucket, state='projection_pending')
    store.rows['results', 'a']['projection_state'] = 'pending'
    assert cancel(store, StoredOriginals(store)).outcome is Outcome.IN_PROGRESS
    purge(store, 'a', 'conversation')
    last = cancel(store, StoredOriginals(store), now=400.0)
    assert (last.outcome, last.conversation_ids) == (Outcome.ALREADY_PROCESSED, ())
    assert poll(store)['status'] == 'processing'


def test_an_upload_whose_first_unit_reached_its_end_date_before_the_request(bucket):
    """Nothing says where the text of that unit is, so nothing would recognise the file sent again."""
    several, _ = of_two_files(bucket)
    del several.rows['jobs', 'a'], several.rows['results', 'a']
    assert left_alone(several, bucket)

    store, _ = of_one_file(bucket)
    del store.rows['jobs', 'a'], store.rows['results', 'a']
    result = cancel(store, StoredOriginals(store))
    assert (result.outcome, result.conversation_ids) == (Outcome.ALREADY_PROCESSED, ())
    assert poll(store)['status'] == 'processing'


def test_the_receipt_of_an_open_request_keeps_no_end_date(bucket):
    store, _ = of_two_files(bucket)
    ledger = f'{OWNER}/{CONTENT}'
    failing = StoredOriginals(store, fail_units=2)
    for now in (100.0, 400.0):
        assert cancel(store, failing, now=now).outcome is Outcome.IN_PROGRESS
        assert 'expires_at' not in store.rows['content', ledger]
        store.rows['content', ledger].update(status='completed', expires_at='in 45 days')
    del store.rows['projections', 'source-file-a']  # a would not be recognised any more
    assert cancel(store, failing, now=500.0).outcome is Outcome.ALREADY_PROCESSED
    assert 'expires_at' not in store.rows['content', ledger]  # nor does the intake: the phone keeps asking
    assert 'expires_at' not in store.rows['intakes', JOB]
