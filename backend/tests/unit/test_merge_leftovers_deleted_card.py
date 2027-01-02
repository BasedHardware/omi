"""The owner's own delete of a merged ID erases its sound, and keeps no copy that lands afterwards."""

from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import conversation_merge_jobs as jobs, legal_holds, raw_live_route_writes
from database.conversation_merge_policy import TARGET_JOB
from tests.unit.test_audio_durable_outbox import remote  # noqa: F401 (fixture)
from tests.unit.test_merge_carries_raw_audio import checksums, really_delete  # noqa: F401 (fixture)
from tests.unit.test_merge_keeps_skipped_audio import UID, world  # noqa: F401 (fixture)
from tests.unit.test_merge_leftovers import cleanup  # noqa: F401 (fixture)
from tests.unit.test_merge_stopped_copies import stopped  # noqa: F401 (fixture)
from utils.conversations import merge_leftovers
from utils.other import storage


@pytest.fixture
def everywhere(cleanup, monkeypatch):  # noqa: F811
    """Copies in all six folders of each bucket that a merge or playback writes them to."""
    target, buckets = cleanup.stopped.target, {cleanup.bucket.name: cleanup.bucket}
    for name in ('derived', 'regional'):
        buckets[name] = type(cleanup.bucket)()
        buckets[name].name = name
    monkeypatch.setenv('BUCKET_AUDIO_DERIVED', 'derived')
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'regional')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=buckets.__getitem__))
    monkeypatch.setattr(storage, 'audio_purge_gate', lambda uid: nullcontext())
    monkeypatch.setattr(storage, 'delegated_audio_prefixes', lambda uid: nullcontext())
    monkeypatch.setattr(storage, 'invalidate_pack_index', lambda *a: None)
    monkeypatch.setattr(raw_live_route_writes, 'delete_conversation_routes', lambda *a: cleanup.routes.clear())
    really_delete(SimpleNamespace(delete_source=MagicMock()), monkeypatch)

    def store():
        for name, bucket in buckets.items():
            # Only live packs go to the regional bucket (raw_live_route_writes.reserve).
            for folder in merge_leftovers.PREFIXES if name != 'regional' else ('raw-live', 'audio-outbox'):
                bucket.blob(f'{folder}/{UID}/{target}/{name}.bin').upload_from_string(b'x', if_generation_match=0)
        return len(merge_leftovers.listed(UID, target))

    cleanup.store = store
    return cleanup


@pytest.mark.parametrize('row_left', [True, False])
def test_the_deleted_cards_own_erasure_takes_every_copy_and_the_job_ends(everywhere, row_left):
    """The erasure goes by the ID, so it doesn't matter that the card's row is gone."""
    assert everywhere.store() >= 14
    everywhere.rows[everywhere.row('deleted_conversations')] = {TARGET_JOB: everywhere.stopped.job['job_id']}
    everywhere.routes.append({'path': 'raw-live/x'})
    if row_left:
        everywhere.rows[everywhere.row('conversations')] = {'deleted': True}
    storage.delete_privacy_conversation_audio(UID, everywhere.stopped.target)
    everywhere.rows.pop(everywhere.row('conversations'), None)
    assert merge_leftovers.listed(UID, everywhere.stopped.target) == [] and not everywhere.routes
    assert everywhere.run() == 'done' and jobs.LEFTOVERS not in everywhere.job


def late_copy(cleanup, decided=True):
    """The erasure of the deleted card ran, and then a slow write landed under its ID.

    The mark has no job ID, as when the ID was deleted before the card was saved. A person then decided whose it was.
    """
    cleanup.rows[cleanup.row('deleted_conversations')] = {'conversation_id': 'merged', 'has_merged_sources': True}
    if decided is not None:
        cleanup.job[jobs.CARD_DELETED] = decided
    storage.delete_privacy_conversation_audio(UID, cleanup.stopped.target)
    assert cleanup.store() >= 14
    return lambda: len(merge_leftovers.listed(UID, cleanup.stopped.target))


def test_a_copy_that_lands_after_the_owners_erasure_is_removed_and_the_job_ends(everywhere):
    left = late_copy(everywhere)
    assert everywhere.run() == 'done' and left() == 0
    assert jobs.LEFTOVERS not in everywhere.job and everywhere.run(timedelta(days=1)) == 'not_due'


@pytest.mark.parametrize('decided', [None, False], ids=['not decided', "another recording's"])
def test_a_mark_that_is_not_proven_to_be_this_cards_keeps_every_copy(everywhere, decided):
    left = late_copy(everywhere, decided)
    before = left()
    assert everywhere.run() == 'referenced' and left() == before and everywhere.job[jobs.LEFTOVERS] is True


@pytest.mark.parametrize(
    'case', ['taken in by another merge', 'kept by a merge', 'listen session', 'route', 'forward link', 'row']
)
def test_the_owners_delete_lifts_no_other_protection(everywhere, case):
    left = late_copy(everywhere)
    if case == 'taken in by another merge':
        everywhere.rows[everywhere.row('deleted_conversations')]['sync_merged_into'] = 'survivor'
    elif case == 'kept by a merge':
        everywhere.rows[everywhere.row('deleted_conversations')]['kept_by_merge'] = True
    elif case == 'route':
        everywhere.routes.append({'path': 'raw-live/x'})
    elif case == 'forward link':
        everywhere.rows[everywhere.row('conversations', 'a')][
            'transcript_corrections_moved_to'
        ] = everywhere.stopped.target
    else:
        everywhere.rows[everywhere.row('recording_sessions' if case == 'listen session' else 'conversations')] = {
            'x': 1
        }
    before = left()
    assert everywhere.run() == 'referenced' and left() == before


def test_a_hold_on_the_deleted_card_still_waits(everywhere):
    left = late_copy(everywhere)
    before = left()
    legal_holds.place_legal_hold(UID, issuer='admin', firestore_client=everywhere.stopped.rows)
    assert everywhere.run() == 'held' and left() == before and everywhere.job[jobs.LEFTOVERS] is True
    del everywhere.rows[('legal_holds', UID)]
    assert everywhere.run(timedelta(days=1)) == 'done' and left() == 0


def test_owner_delete_during_stall_keeps_cleanup_due_until_erasure(stopped, monkeypatch):  # noqa: F811
    from tests.unit.test_merge_leftovers import Cleanup

    rows = stopped.rows.rows
    target = ('users', UID, 'conversations', stopped.target)
    rows[target] = {'deleted': True, TARGET_JOB: stopped.job['job_id']}
    rows[('users', UID, 'deleted_conversations', stopped.target)] = {TARGET_JOB: stopped.job['job_id']}
    monkeypatch.setattr('utils.conversations.merge_conversations_job._delete_sources', MagicMock())
    pending = Cleanup(stopped, monkeypatch)
    assert pending.job[jobs.LEFTOVERS] is True and 'expires_at' not in pending.job
    assert pending.run() == 'referenced' and pending.copies == stopped.copies
    assert pending.due_in() == timedelta(days=1)
    del rows[target]
    pending.bucket.blob(f'playback/{UID}/{stopped.target}/late.bin').upload_from_string(b'late', if_generation_match=0)
    assert pending.run(timedelta(days=1)) == 'done' and not pending.copies
    assert jobs.LEFTOVERS not in pending.job


@pytest.mark.parametrize('binding', ['own', 'other', 'missing'])
def test_only_the_deleted_jobs_own_row_waits_for_erasure(everywhere, binding):
    left = late_copy(everywhere)
    row = {'deleted': True}
    if binding != 'missing':
        row[TARGET_JOB] = everywhere.stopped.job['job_id'] if binding == 'own' else 'another'
    everywhere.rows[everywhere.row('conversations')] = row
    before = left()
    assert everywhere.run() == 'referenced' and left() == before
    assert (jobs.LEFTOVERS in everywhere.job) is (binding == 'own')
    if binding == 'own':
        del everywhere.rows[everywhere.row('conversations')]
        assert everywhere.run(timedelta(days=1)) == 'done' and left() == 0
