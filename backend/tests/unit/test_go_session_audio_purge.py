"""What a delete and a playable-audio save owe for audio that lands late, and what runs that debt.

The save, the owner's delete, the obligations and their runner are the real ones. The bucket is in memory.
"""

import asyncio
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from google.api_core.exceptions import ServiceUnavailable
import pytest

from config.conversation_purge_switches import DELAYED_CEILING
from config.record_wal_duplicate import MERGE_TARGET_FIELD
from database import conversation_batch_purge_jobs, conversation_tombstones, session_audio_purge_jobs as jobs
from database.legal_holds import DestructiveOperationInProgress, LegalHoldActive
from routers import conversations as conversations_router
from routers import users as users_router
from tests.support.purge_dispatch import purge_tasks  # noqa: F401  (pytest fixture)
from tests.unit.test_go_session_audio import (
    Bucket,
    CID,
    SESSION,
    UID,
    of_first,
    save,
    stored_metadata,
    world,
)  # noqa: F401
from utils import cloud_tasks
from utils.batch_pipeline import go_session_audio
from utils.conversations import deletion_batch_purge
from utils.other import storage

FIRST, LAST = 1_790_000_000.0, 1_790_000_010.0


def _conversation(cid):
    return ('users', UID, 'conversations', cid)


def _tombstone(cid):
    return ('users', UID, 'deleted_conversations', cid)


class Killed(BaseException):
    """The process dies: nothing after this point runs."""


@pytest.fixture
def bucket(world, monkeypatch):
    held = world.bucket
    monkeypatch.setattr(conversations_router, 'delete_privacy_conversation_audio', held.purge)
    held.gate = Mock(side_effect=lambda uid: nullcontext())
    monkeypatch.setattr(storage, 'audio_purge_gate', held.gate)
    return held


def _owed(world, collection=conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION):
    return {path[1]: row for path, row in world.client.rows.items() if path[0] == collection}


def _run(world, job, erase=go_session_audio.erase_saved_audio):
    generation = int(_owed(world)[job].get('generation') or 0)
    return jobs.run(job, generation, erase=erase, owe_saves=go_session_audio.owe_saves)


def _run_all(world):
    return [_run(world, job) for job in list(_owed(world))]


def _owed_by_saves(world):
    """A save's row has a random id of its own, a delete's one id for each conversation."""
    return {job: row for job, row in _owed(world).items() if len(job) == 32}


def _pass_at(world, age):
    """Run every owed row as if it had been written ``age`` ago."""
    for row in _owed(world).values():
        row['armed_at'] = jobs._now() - age
    return _run_all(world)


def _drain(world):
    """Both passes of every owed row. Returns the outcomes of the first."""
    outcomes = _pass_at(world, jobs.PASSES[0])
    assert all(row['due_at'] == row['armed_at'] + jobs.PASSES[1] for row in _owed(world).values())
    _pass_at(world, jobs.PASSES[1])
    assert _owed(world) == {}
    return outcomes


def _remove(world, cid, sources=()):
    """What a delete commits, then the removal of the row."""
    world.client.rows[_tombstone(cid)] = {'conversation_id': cid}
    transaction = world.client.transaction()
    covered = jobs.covered_by_delete(transaction, world.client, UID, cid)
    jobs.schedule(transaction, world.client, UID, sources, cid, covered)
    world.client.rows.pop(_conversation(cid), None)


def _delete_with_cascade(world, cid=CID):
    """The app's delete, by its own audio steps in their order: owe, tombstone and row, purge, settle."""
    revision = conversation_tombstones.owe_audio_purge(
        UID, cid, source_ids=[], due_in_seconds=conversations_router.AUDIO_PURGE_REDRIVE_SECONDS
    )
    _remove(world, cid)
    conversations_router._delete_privacy_audio_after_response(UID, cid, source_ids=[], owed_revision=revision)


def _delete_without_cascade(world, bucket, cid=CID):
    _remove(world, cid)
    bucket.purge(UID, cid)


def _merge(world, target='S', **row):
    """The Go conversation as a redirect to ``target``, which is not Go's and holds its words."""
    source = world.row
    survivor = {**source, 'id': target, 'sync_merged_from': [CID], **row}
    survivor.pop('sync_batch_session_id')
    world.client.rows[_conversation(target)] = survivor
    redirect = {'id': CID, 'deleted': True, 'discarded': True, 'sync_merged_into': target}
    world.client.rows[_conversation(CID)] = {**redirect, 'sync_batch_session_id': SESSION}
    return survivor


def _at(timestamp, action):
    """Run ``action`` once, when the chunk that starts at ``timestamp`` is uploaded."""
    done = []

    def hook(cid, start):
        if start == timestamp and not done:
            done.append(start)
            action()

    return hook


def _die():
    raise Killed


def test_a_finished_save_owes_nothing_and_never_uses_the_delete_paths_obligation(world, bucket):
    owed = []
    bucket.before = lambda *_args: owed.append((len(_owed(world)), _owed(world, 'conversation_erasure_jobs')))
    assert save() == {'stored': 2, 'saved': 1}
    assert owed == [(1, {}), (1, {})]  # Written before the first upload, one for the whole save.
    assert _owed(world) == {}
    assert save() == {'saved': 1} and _owed(world) == {}  # Nothing written, nothing owed.


@pytest.mark.parametrize('cascade', [True, False])
@pytest.mark.parametrize('when', [FIRST, LAST])
def test_a_delete_during_an_upload_leaves_no_audio(world, bucket, cascade, when):
    delete = lambda: _delete_with_cascade(world) if cascade else _delete_without_cascade(world, bucket)
    bucket.before = _at(when, delete)
    assert save()['target_changed'] == 1
    assert bucket.names and _owed(world, 'conversation_erasure_jobs') == {}  # The delete settled its own.
    assert save() == {'gone': 1} and world.finished == 1
    assert set(_drain(world)) == {'erased'} and bucket.names == set()


class _Version(SimpleNamespace):
    """One stored version. Like the SDK's blob, a delete without a generation only hides the live version."""

    def delete(self, *, if_generation_match=None, if_metageneration_match=None, **_options):
        assert if_generation_match == self.generation and if_metageneration_match == 1
        self.bucket.held.pop((self.name, self.generation), None)
        self.bucket.names = {name for name, _ in self.bucket.held}


class VersionedBucket(Bucket):
    """The private bucket as it is in production: a version stays until exactly that version is deleted."""

    def __init__(self):
        super().__init__()
        self.held = {}

    def blob(self, name):
        blob = super().blob(name)
        upload = blob.upload_from_string

        def stored(*args, **options):
            hook, self.after = self.after, None
            try:
                upload(*args, **options)
                self.held[name, blob.generation] = True
            finally:
                self.after = hook
            if hook:
                hook(name.split('/')[2], float(name.split('/')[3].split('.opus')[0]))

        blob.upload_from_string = stored
        blob.delete = lambda **options: self._version(name, blob.generation).delete(**options)
        return blob

    def _version(self, name, generation):
        return _Version(bucket=self, name=name, generation=generation, metageneration=1, metadata={}, size=1)

    def list_blobs(self, prefix, versions=False, **_options):
        assert versions, 'a purge that lists only live objects leaves the older versions behind'
        return [self._version(*key) for key in sorted(self.held) if key[0].startswith(prefix)]


VersionedBucket.__module__ = 'google.cloud.storage.bucket'  # ``storage.uses_real_gcs_bucket``: the production path.


@pytest.mark.parametrize('when', [FIRST, LAST])
@pytest.mark.parametrize('moment', ['before', 'after'])
@pytest.mark.parametrize('change', ['delete', 'sync_off'])
def test_the_saver_leaves_no_version_behind_when_the_owner_erases_during_a_save(
    world, monkeypatch, when, moment, change
):
    monkeypatch.setenv('GO_BATCH_AUDIO_SAVER_CHUNKS_ONLY', 'true')
    world.bucket = held = VersionedBucket()
    monkeypatch.setattr(storage, 'audio_purge_gate', lambda _uid: nullcontext())
    purge = lambda uid, cid, **_options: storage.delete_conversation_chunks(uid, cid)
    monkeypatch.setattr(conversations_router, 'delete_privacy_conversation_audio', purge)
    if change == 'delete':
        setattr(held, moment, _at(when, lambda: _delete_with_cascade(world)))
        assert save()['target_changed'] == 1
        _drain(world)
        assert held.held == {}
        return
    setattr(held, moment, _at(when, lambda: world.user.update(private_cloud_sync_enabled=False)))
    assert save()['sync_off'] == 1
    # Only what was saved while sync was on is left, and no hidden version of anything else.
    assert len(held.held) == len(world.stored) == (0 if when == FIRST else 1)


@pytest.mark.parametrize('when', ['before', 'after'])
def test_a_delete_outside_the_uploads_is_the_deletes_own_work(world, bucket, when):
    if when == 'after':
        save()
    _delete_with_cascade(world)
    assert save() == {'gone': 1}
    assert bucket.names == set() and _owed_by_saves(world) == {}


def test_overlapping_saves_retire_only_their_own_obligation(world, bucket):
    def overlap():
        assert save()['saved'] == 1
        assert len(_owed(world)) == 1  # The first save still owes.
        _delete_without_cascade(world, bucket)

    bucket.before = _at(LAST, overlap)
    assert save()['target_changed'] == 1
    _drain(world)
    assert bucket.names == set()


def test_an_older_obligation_that_runs_during_a_later_save_changes_nothing(world, bucket):
    bucket.after = _at(FIRST, _die)
    with pytest.raises(Killed):
        save()
    (older,) = _owed(world)
    world.outcome = None

    def older_runs_then_delete():
        world.outcome = _run(world, older)
        _delete_without_cascade(world, bucket)

    bucket.before = _at(LAST, older_runs_then_delete)
    assert save()['target_changed'] == 1 and world.outcome == 'kept'
    _drain(world)
    assert bucket.names == set()


def _clock(monkeypatch):
    """Seconds since the start, as the obligations see them."""
    start, seconds = jobs._now(), [0.0]
    monkeypatch.setattr(jobs, '_now', lambda: start + timedelta(seconds=seconds[0]))
    return seconds


@pytest.mark.parametrize('sent_before_the_delete', [timedelta(seconds=1), timedelta(minutes=15), timedelta(hours=30)])
@pytest.mark.parametrize('lands_after', [timedelta(minutes=59), timedelta(minutes=61), timedelta(hours=23)])
def test_an_upload_that_outlives_its_dead_process_is_erased_a_day_after_the_delete_at_the_latest(
    world, bucket, monkeypatch, sent_before_the_delete, lands_after
):
    seconds = _clock(monkeypatch)
    deleted_at = sent_before_the_delete.total_seconds()

    def run_due(until):
        while due := [row['due_at'] for row in _owed(world).values()]:
            at = (min(due) - jobs._now()).total_seconds() + seconds[0]
            if at > until:
                break
            seconds[0] = at
            for job, row in list(_owed(world).items()):
                if row['due_at'] <= jobs._now():
                    _run(world, job)
        seconds[0] = until

    def stalled():  # The process stalls between sending the last upload and its landing.
        run_due(deleted_at)
        _delete_without_cascade(world, bucket)
        run_due(deleted_at + lands_after.total_seconds())
        assert bucket.names == set()

    bucket.before, bucket.after = _at(LAST, stalled), _at(LAST, _die)
    with pytest.raises(Killed):
        save()
    assert save() == {'gone': 1} and bucket.names
    run_due(deleted_at + jobs.PASSES[-1].total_seconds())
    assert bucket.names == set() and _owed(world) == {}


def test_a_repeated_task_never_uses_up_the_last_pass(world, bucket, monkeypatch):
    seconds = _clock(monkeypatch)
    save()
    _delete_without_cascade(world, bucket)
    (job,) = _owed(world)
    seconds[0] = jobs.PASSES[0].total_seconds()
    for _delivery in range(3):
        assert _run(world, job) == 'erased'
        assert _owed(world)[job]['due_at'] == _owed(world)[job]['armed_at'] + jobs.PASSES[1]
        seconds[0] += 5
    bucket.names.add(f'chunks/{UID}/{CID}/1790000000.000.opus')
    seconds[0] = jobs.PASSES[1].total_seconds() - 1
    assert _run(world, job) == 'erased' and job in _owed(world)
    seconds[0] += 1
    assert _run(world, job) == 'erased' and _owed(world) == {} and bucket.names == set()


def test_a_pass_that_runs_past_the_next_due_time_does_not_stand_in_for_it(world, bucket, monkeypatch):
    seconds = _clock(monkeypatch)
    _remove(world, CID)
    (job,) = _owed(world)

    def slow(*_args):
        seconds[0] = jobs.PASSES[1].total_seconds() + 1

    seconds[0] = jobs.PASSES[0].total_seconds()
    assert _run(world, job, erase=slow) == 'erased' and _owed(world)[job]['due_at'] <= jobs._now()
    assert _run(world, job) == 'erased' and _owed(world) == {}


def test_a_repeated_delete_only_adds_ids_and_keeps_the_clocks(world, monkeypatch):
    seconds = _clock(monkeypatch)
    _remove(world, CID, ['b', 'z'])
    (job,) = _owed(world)
    first = dict(_owed(world)[job], generation=3)
    _owed(world)[job]['generation'] = 3
    seconds[0] = 600
    _remove(world, CID)  # The conversation is gone, and what it was merged from with it.
    assert _owed(world) == {job: first}
    _remove(world, CID, ['z', 'late'])
    assert _owed(world) == {job: {**first, 'conversation_ids': ['b', 'z', 'late', CID]}}


@pytest.mark.parametrize('added', [[], ['late']])
def test_a_repeated_delete_during_the_last_pass_leaves_only_what_it_added_owed(world, bucket, monkeypatch, added):
    seconds = _clock(monkeypatch)
    _remove(world, CID)
    (job,) = _owed(world)
    seconds[0] = jobs.PASSES[1].total_seconds()
    outcome = _run(world, job, erase=lambda *_args: _remove(world, CID, added))
    assert outcome == ('superseded' if added else 'erased') and bool(_owed(world)) == bool(added)
    if added:
        erased = []
        assert _run(world, job, erase=lambda _uid, ids: erased.extend(ids)) == 'erased'
        assert erased == ['late', CID] and _owed(world) == {}


@pytest.mark.parametrize('deleted', [True, False])
@pytest.mark.parametrize(
    'step', ['owe', 'first upload', 'first landed', 'last upload', 'last landed', 'last check', 'retire', 'acknowledge']
)
def test_a_save_killed_at_any_step_leaves_no_audio_of_a_deleted_conversation_and_loses_none_of_a_live_one(
    world, bucket, monkeypatch, step, deleted
):
    with monkeypatch.context() as patch:
        if step == 'owe':
            patch.setattr(jobs, 'owe', lambda *_args, **_kwargs: _die())
        elif step == 'last check':
            target, calls = go_session_audio._target, []
            check = lambda *args: _die() if calls else calls.append(1) or target(*args)
            patch.setattr(go_session_audio, '_target', check)
        elif step == 'retire':
            patch.setattr(jobs, 'retire', lambda _job: _die())
        elif step == 'acknowledge':
            world.on_settle = _die
        else:
            chunk, moment = step.split()
            hook = _at(FIRST if chunk == 'first' else LAST, _die)
            setattr(bucket, 'before' if moment == 'upload' else 'after', hook)
        with pytest.raises(Killed):
            save()
    world.on_settle = None
    # Workerd records what was written before the save gives up its obligation, never after.
    assert world.finished == 0 and list(world.states.values()) == (['saved'] * 2 if step == 'retire' else [])
    assert bool(_owed(world)) == (step not in ('owe', 'acknowledge'))
    if deleted:
        _delete_without_cascade(world, bucket)
        landed_late = f'chunks/{UID}/{CID}/1790000000.000.opus'
        if _owed(world):
            bucket.names.add(landed_late)  # The dead process's last request can still land after the purge.
        assert save() == {'gone': 1}
        assert set(_drain(world)) <= {'erased'} and bucket.names == set()
    else:
        kept = set(bucket.names)
        assert set(_drain(world)) <= {'kept'} and bucket.names == kept
        assert save()['saved'] == 1 and len(bucket.names) == 2 and world.finished == 1
        assert world.projected[-1] == (UID, CID)


def test_a_transient_error_after_a_delete_still_ends_with_no_audio(world, bucket):
    bucket.after = _at(FIRST, lambda: _delete_with_cascade(world))
    world.on_fetch = lambda: (
        (_ for _ in ()).throw(ServiceUnavailable('later')) if _tombstone(CID) in world.client.rows else None
    )
    with pytest.raises(ServiceUnavailable):
        save()
    world.on_fetch = None
    bucket.names.add(f'chunks/{UID}/{CID}/1790000000.000.opus')  # Landed after the delete's purge.
    assert save() == {'gone': 1}
    assert set(_drain(world)) == {'erased'} and bucket.names == set()


def test_a_survivor_deleted_after_a_killed_save_keeps_no_audio(world, bucket):
    _merge(world)
    bucket.after = _at(FIRST, _die)
    with pytest.raises(Killed):
        save()
    _delete_without_cascade(world, bucket, 'S')
    bucket.names.add(f'chunks/{UID}/S/1790000010.000.opus')
    assert save() == {'redirect_unresolved': 1} and world.finished == 0  # Its sources are not deleted yet.
    _remove(world, CID)
    assert save() == {'gone': 1}
    assert set(_drain(world)) == {'erased'} and bucket.names == set()


def test_audio_under_a_survivor_that_was_merged_away_is_erased_and_its_new_home_kept(world, bucket):
    survivor = _merge(world)

    def merged_into_t():  # The merge removes S without a tombstone or a redirect, because S is not Go's.
        world.client.rows[_conversation('T')] = {**survivor, 'id': 'T'}
        bucket.purge(UID, 'S')
        world.row['sync_merged_into'] = 'T'
        del world.client.rows[_conversation('S')]

    bucket.before = _at(LAST, merged_into_t)
    assert save()['target_changed'] == 1 and bucket.held_by() == {'S'}
    assert save() == {'stored': 2, 'saved': 1} and bucket.held_by() == {'S', 'T'}
    assert set(_drain(world)) == {'erased'} and bucket.held_by() == {'T'}


def test_a_tombstone_on_a_middle_hop_is_not_the_owners_deletion(world, bucket):
    survivor = _merge(world, 'bridge')
    world.client.rows[_conversation('B')] = {**survivor, 'id': 'B', 'status': 'merging', 'merge_job_id': 'job'}
    world.client.rows[_conversation('bridge')] = {'id': 'bridge', 'deleted': True, 'sync_merged_into': 'B'}
    world.client.rows[_tombstone('bridge')] = {'conversation_id': 'bridge'}
    assert save() == {'redirect_unresolved': 1} and world.finished == 0 and bucket.names == set()
    # The merge then points the Go conversation at the row that holds its words.
    world.client.rows[_conversation('U')] = {**survivor, 'id': 'U'}
    world.row['sync_merged_into'] = 'U'
    assert save() == {'stored': 2, 'saved': 1} and bucket.held_by() == {'U'}


def _seed(world, cid=CID, **row):
    job = jobs.owe(UID, cid, due_in_seconds=0)
    _owed(world)[job].update(row)
    return job


def test_a_run_keeps_the_audio_of_a_conversation_that_is_still_there(world, bucket):
    save()
    job = _seed(world)
    world.row.update(status='merging', merge_job_id='job')
    assert _run(world, job) == 'kept'
    row = _owed(world)[job]
    assert row['due_at'] == row['armed_at'] + jobs.PASSES[0] and row['overdue_at'] > row['due_at']
    assert _drain(world) == ['kept'] and len(bucket.names) == 2


def test_a_run_keeps_the_audio_of_a_redirect_even_with_a_tombstone(world, bucket):
    """A merge can tombstone a source whose audio its survivor still plays."""
    save()
    _merge(world)
    world.client.rows[_tombstone(CID)] = {'conversation_id': CID}
    assert _run(world, _seed(world)) == 'kept' and len(bucket.names) == 2


KEPT = {
    # What became of the source ``CID`` and the deleted conversation ``S``, and which of them a pass may erase.
    'nothing': {CID, 'S'},
    'the source is not marked': {'S'},
    'the source is live': {'S'},
    'the source has another card': {'S'},
    'the source is backfilled': {'S'},
    'the source has speech to place': {'S'},
    'the source is in other custody': {'S'},
    'the source leads to a live conversation': set(),
    'the deleted conversation is restored': set(),
    'the deleted conversation has a card': {CID},
    'both rows are gone': {CID, 'S'},
}


@pytest.mark.parametrize('case', KEPT)
@pytest.mark.parametrize('age', jobs.PASSES)
def test_every_pass_proves_again_who_owns_the_audio(world, bucket, age, case):
    _merge(world)
    rows, source, deleted = world.client.rows, world.row, world.client.rows[_conversation('S')]
    source['v3_audio_erased'] = deleted['deleted'] = deleted['v3_audio_erased'] = True
    rows[_tombstone('S')] = {'conversation_id': 'S'}
    jobs.schedule(world.client.transaction(), world.client, UID, [CID], 'S', [])
    card = [{'conversation_id': 'card'}]
    if case == 'the source is not marked':
        del source['v3_audio_erased']
    elif case == 'the source is live':
        source['deleted'] = False
    elif case == 'the source has another card':
        source['claims'] = card
    elif case == 'the source is backfilled':
        source['v3_backfill_run'] = 'run'
    elif case == 'the source has speech to place':
        source['v3_pending'] = True
    elif case == 'the source is in other custody':
        source[MERGE_TARGET_FIELD] = 'other'
    elif case == 'the source leads to a live conversation':  # Two hops away.
        deleted['sync_merged_into'] = 'T'
        rows[_conversation('T')] = {'id': 'T', 'status': 'completed'}
    elif case == 'the deleted conversation is restored':
        deleted.update(deleted=False, v3_audio_erased=False)
        del rows[_tombstone('S')]
    elif case == 'the deleted conversation has a card':
        deleted['claims'] = card
    elif case == 'both rows are gone':
        del rows[_conversation(CID)], rows[_conversation('S')]
    bucket.names = {f'chunks/{UID}/{cid}/1.000.opus' for cid in (CID, 'S')}
    before = {path: dict(row) for path, row in rows.items() if path[0] == 'users'}

    assert _pass_at(world, age) == ['erased' if KEPT[case] else 'kept']
    assert bucket.held_by() == {CID, 'S'} - KEPT[case]
    assert {path: row for path, row in rows.items() if path[0] == 'users'} == before
    assert bool(_owed(world)) == (age != jobs.PASSES[-1])


def test_a_pass_erases_the_sources_before_the_conversation_they_merged_into(world, bucket):
    _remove(world, 'S', sources=['A', 'B', 'A', '', 'x/y', None, 'S'])
    (row,) = _owed(world).values()
    assert row['conversation_ids'] == ['A', 'B', 'S']
    listed, real = [], bucket.list_blobs
    bucket.list_blobs = lambda prefix, **options: listed.append(prefix.split('/')[2]) or real(prefix, **options)
    assert _run_all(world) == ['erased'] and list(dict.fromkeys(listed)) == ['A', 'B', 'S']
    bucket.gate.assert_called_once_with(UID)


def test_a_run_erases_saved_chunks_and_nothing_else(world, bucket):
    save()
    others = {f'chunks/{UID}/other/1.000.opus', f'chunks/{UID}/{CID}x/1.000.opus', f'raw-sync/{UID}/{CID}/original'}
    bucket.names |= others
    world.client.rows[_tombstone(CID)] = {'conversation_id': CID}
    before = {p: r for p, r in world.client.rows.items() if p[0] == 'users'}
    assert _run(world, _seed(world)) == 'erased'
    assert bucket.names == others
    assert {p: r for p, r in world.client.rows.items() if p[0] == 'users'} == before
    bucket.gate.assert_called_once_with(UID)


@pytest.mark.parametrize('age', jobs.PASSES)
def test_a_legal_hold_keeps_the_audio_and_the_obligation_on_every_pass(world, bucket, age):
    save()
    _remove(world, CID)
    (job,) = _owed(world)
    bucket.gate.side_effect = LegalHoldActive('hold')
    assert _pass_at(world, age) == ['held'] and len(bucket.names) == 2
    assert _owed(world)[job]['overdue_at'] > _owed(world)[job]['due_at'] > jobs._now()
    bucket.gate.side_effect = lambda uid: nullcontext()
    assert _pass_at(world, age) == ['erased'] and bucket.names == set()


def test_a_busy_or_failing_run_stays_owed_and_becomes_overdue(world, bucket, monkeypatch):
    _remove(world, CID)
    job = _seed(world)
    overdue = _owed(world)[job]['overdue_at']
    bucket.gate.side_effect = DestructiveOperationInProgress('peer')
    lost_to_peer = Mock(return_value=True)
    monkeypatch.setattr(jobs, 'lost_gate_to_peer', lost_to_peer)
    assert _run(world, job) == 'busy'
    lost_to_peer.return_value = False  # An account wipe, for one.
    with pytest.raises(DestructiveOperationInProgress):
        _run(world, job)
    assert _owed(world)[job]['overdue_at'] == overdue


def test_an_old_or_finished_task_does_nothing(world, bucket):
    _remove(world, CID)
    job = _seed(world, generation=2)
    erase = Mock()
    assert jobs.run(job, 1, erase=erase, owe_saves=erase) == 'superseded'
    assert jobs.run('unknown', 1, erase=erase, owe_saves=erase) == 'missing'
    erase.assert_not_called()

    def retired_meanwhile(*_args):
        jobs.retire(job)

    assert jobs.run(job, 2, erase=retired_meanwhile, owe_saves=erase) == 'superseded'


@pytest.fixture
def dispatch(world, monkeypatch, purge_tasks):  # noqa: F811  (pytest fixture)
    due = lambda limit, collection=None, **_options: [
        SimpleNamespace(id=job, to_dict=lambda row=row: dict(row))
        for job, row in _owed(world).items()
        if collection == conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION and row['due_at'] <= jobs._now()
    ][:limit]
    monkeypatch.setattr(conversation_batch_purge_jobs, 'due_jobs', due)
    monkeypatch.setattr(conversation_batch_purge_jobs, 'get_firestore_client', lambda: world.client)
    return purge_tasks


def _handle(payload):
    async def body():
        return payload

    return asyncio.run(users_router.run_conversation_batch_purge(SimpleNamespace(json=body), 0))


def test_the_reconciler_dispatches_it_and_the_handler_runs_only_the_audio_eraser(world, bucket, dispatch, monkeypatch):
    save()
    _remove(world, CID)
    job = _seed(world)
    assert deletion_batch_purge.reconcile_conversation_batch_purges()['dispatched'] == 1
    assert dispatch == [{'job_id': job, 'generation': 1, 'session_audio': True}]
    cascade = MagicMock(side_effect=AssertionError('not a delete'))
    monkeypatch.setattr(conversations_router, 'erase_accepted_conversation', cascade)
    assert b'erased' in _handle({'job_id': job, 'generation': 1, 'kind': 'session_audio'}).body
    assert bucket.names == set() and _owed(world)[job]['last_outcome'] == 'erased'


def test_a_consumer_without_the_kind_changes_nothing_and_it_is_sent_again(world, bucket, dispatch):
    save()
    _remove(world, CID)
    job = _seed(world)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    # A consumer that does not know a kind drops the task.
    assert b'dropped' in _handle({'job_id': job, 'generation': 1, 'kind': 'a-later-kind'}).body
    assert len(bucket.names) == 2 and len(dispatch) == 1
    _owed(world)[job]['due_at'] = jobs._now()
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert [task['generation'] for task in dispatch] == [1, 2]


def test_one_pass_sends_a_few_so_that_deletes_never_wait(world, dispatch):
    for index in range(deletion_batch_purge.MAX_SESSION_AUDIO_PER_PASS + 5):
        _seed(world, f'c{index}')
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert len(dispatch) == deletion_batch_purge.MAX_SESSION_AUDIO_PER_PASS


def test_twice_the_busiest_hour_drains_in_an_hour_and_every_other_kind_is_sent_first(world, dispatch, monkeypatch):
    """1,641 deletes in the busiest hour, each due a first run and one of the day before due its last."""
    now, audio = jobs._now(), conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION
    waiting = [
        SimpleNamespace(id=f'{age}-{n}', to_dict=lambda age=age: {'armed_at': now - age})
        for n in range(2 * 1641)
        for age in jobs.PASSES
    ]
    others = {
        None: [SimpleNamespace(id=f'purge-{n}', to_dict=dict) for n in range(50)],
        conversation_batch_purge_jobs.ERASURE_COLLECTION: [
            SimpleNamespace(id=f'erasure-{n}', to_dict=lambda n=n: {'uid': f'owner-{n}'}) for n in range(50)
        ],
        conversation_batch_purge_jobs.PARTIAL_ERASURE_COLLECTION: [],
    }
    late = [
        SimpleNamespace(id=f'late-{n}', to_dict=lambda n=n: {'uid': f'owner-{n}', 'post_window': True})
        for n in range(DELAYED_CEILING)
    ]

    def due(limit, collection=None):
        return (waiting if collection == audio else others[collection])[:limit]

    monkeypatch.setattr(conversation_batch_purge_jobs, 'due_jobs', due)
    # Delayed runs go last, and never more than their ceiling.
    monkeypatch.setattr(deletion_batch_purge, '_choose_delayed', lambda *_args: (late, {}))
    monkeypatch.setattr(conversation_batch_purge_jobs, 'claim_dispatch', lambda *_args, **_options: (1, 1))
    passes = 0
    while waiting:
        dispatch.clear()
        deletion_batch_purge.reconcile_conversation_batch_purges()
        kinds = [next((kind for kind in ('erasure', 'session_audio') if kind in task), 'purge') for task in dispatch]
        sent = kinds.count('session_audio')
        assert kinds == ['purge'] * 50 + ['erasure'] * 50 + ['session_audio'] * sent + ['purge'] * DELAYED_CEILING
        assert len(kinds) <= 5 * 60  # What the queue starts in the minute until the next pass.
        del waiting[:sent]
        passes += 1
    assert passes <= 60  # One a minute.


def test_the_task_carries_its_own_name_and_kind(monkeypatch):
    sent = Mock()
    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', sent)
    monkeypatch.setattr(cloud_tasks, 'conversation_erasure_queues', lambda: ('conversation-erasure',))
    cloud_tasks.enqueue_conversation_batch_purge('j1', 3, session_audio=True)
    queue, _url, name, payload = sent.call_args.args
    assert (queue, name) == ('conversation-erasure', 'session-audio-purge-j1-g3')
    assert payload == {'job_id': 'j1', 'generation': 3, 'kind': 'session_audio'}


def test_audio_scan_runs_even_when_another_queue_fails(dispatch, monkeypatch):
    scans = []

    def scan(*, collection=None, **kwargs):
        scans.append(collection)
        if collection is None:
            raise RuntimeError('other queue')
        return []

    monkeypatch.setattr(conversation_batch_purge_jobs, 'due_jobs', scan)
    with pytest.raises(RuntimeError, match='other queue'):
        deletion_batch_purge.reconcile_conversation_batch_purges()
    assert scans[0] == conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION


def test_delete_during_tail_upload_erases_original_and_tail(world, bucket):
    stored_metadata(world, **of_first(80000))
    bucket.before = _at(FIRST + 5, lambda: _delete_without_cascade(world, bucket))
    assert save()['target_changed'] == 1
    assert not world.states and any('1790000005.000' in name for name in bucket.names)
    assert set(_drain(world)) == {'erased'} and not bucket.names
