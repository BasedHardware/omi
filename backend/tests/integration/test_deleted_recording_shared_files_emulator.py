"""Batch files that a deleted recording shares with others, judged at every step, on the Firestore emulator."""

from google.cloud import firestore
import pytest

from database import batch_pipeline_conversation_purge as resumable_purge
from database import batch_unlabelled_originals as unlabelled
from database import conversation_batch_purge_jobs as purge_jobs
from database import conversations_v3 as store, conversations_v3_text_erasure as text_erasure, legal_holds
from database.batch_kept_files import KEPT_FIELD, STATE_FIELD
from tests.integration.test_conversation_batch_purge_emulator import _quick, _reconcile, plane, route  # noqa: F401
from tests.integration.test_deleted_recording_text_emulator import (  # noqa: F401
    ALL,
    OTHER,
    RID,
    SECRET,
    _batch,
    _batch_left,
    _card,
    _claim,
    _due,
    _encoded,
    _finish,
    _first_pass,
    _hold,
    _job,
    _line,
    _marked,
    _pending,
    _purge,
    _recording,
    _row,
    _run_batch_purges,
    _said,
    delete,
    world,
)
from tests.integration.test_session_audio_purge_emulator import bucket  # noqa: F401
from tests.integration.test_unlabelled_originals_emulator import _original, _spoken, _upload, archive  # noqa: F401
from tests.support.pre_coalescing_worker import load_worker
from utils import cloud_tasks
from utils.conversations.v3 import recording_text

pytestmark = pytest.mark.integration
BOTH_PATHS = pytest.mark.parametrize('dispatched', [True, False], ids=['runner', 'inline'])


@pytest.fixture
def path(world, monkeypatch, dispatched):  # noqa: F811
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: dispatched)


def _table(plane, table, key='unit'):
    return plane.client.collection(f'batch_pipeline_prod_{table}').document(key)


def _two(plane):
    """A recording to delete, a living one, and a finished unit of the first."""
    for rid, cid in ((RID, 'card'), (OTHER, 'living')):
        _recording(plane, [_claim(cid, 0, 5)], [_line(rid, 0)], rid=rid)
        _card(plane, cid, 0, 5, recordings=(rid,))
    _batch(plane, plane.files, RID, 'unit')


def _state(plane, rid=RID):
    row = _row(plane, rid).get().to_dict()
    return row[STATE_FIELD], [link['reason'] for link in row.get(KEPT_FIELD, ())]


def _never_landed(plane, target=RID, kind='conversation'):
    """An upload sent to ``target`` whose speech has no ``conversation_ids`` yet."""
    sent = {'conversation_id': RID, 'conversation_ids': firestore.DELETE_FIELD}
    binding = {'target_conversation_id': target, 'owner_id': plane.uid}
    _table(plane, 'jobs').update({**sent, 'unit_kind': kind, 'state': 'committed', 'projection_binding': binding})
    _table(plane, 'results').update({**sent, 'projection_state': 'ready'})
    _table(plane, 'artifacts', 'unit-result').update({'conversation_ids': [RID]})


NAMES = {
    'job target': ('jobs', 'unit', {'projection_binding': {'target_conversation_id': OTHER}}),
    'job source': ('jobs', 'unit', {'source_conversation_id': OTHER}),
    'job sources': ('jobs', 'unit', {'source_conversation_ids': [OTHER]}),
    'job capture source': ('jobs', 'unit', {'capture_source_conversation_id': OTHER}),
    'job item': ('jobs', 'unit', {'item': {'capture_source_conversation_id': OTHER}}),
    'job prior dependencies': ('jobs', 'unit', {'source_alias_fallback': {'prior_dependencies': [OTHER]}}),
    'result sources': ('results', 'unit', {'source_conversation_ids': [OTHER]}),
    'result projection': ('results', 'unit', {'projection': {'conversation_id': OTHER}}),
    'result parts': ('results', 'unit', {'projection_parts': {'0': {'conversation_id': OTHER}}}),
    'intake': ('intakes', 'bp_unit', {'conversation_id': OTHER}),
    'artifact': ('artifacts', 'unit-result', {'conversation_ids': [RID, OTHER]}),
    'artifact sources': ('artifacts', 'unit-result', {'source_conversation_ids': [OTHER]}),
}


@BOTH_PATHS
@pytest.mark.parametrize('name', [None, *NAMES])
def test_one_field_that_names_a_living_recording_keeps_the_whole_unit(world, path, delete, monkeypatch, name):
    _two(world)
    _never_landed(world)
    if name:
        table, key, fields = NAMES[name]
        _table(world, table, key).set(fields, merge=True)
    delete('card')
    _finish(world, monkeypatch)
    assert SECRET not in _said(world) and SECRET in _said(world, OTHER)
    if name:
        assert _batch_left(world, world.files, 'unit') == ALL('unit')
        assert _state(world) == ('files_kept', ['kept_other_conversation'])
    else:
        assert _batch_left(world, world.files, 'unit') == set() and _state(world) == ('erased', [])


@BOTH_PATHS
@pytest.mark.parametrize('sent', [{'target': None}, {'kind': 'capture_span'}, {'target': None, 'kind': 'capture_span'}])
def test_without_a_place_a_unit_goes_only_if_it_was_sent_to_the_recording(world, path, delete, monkeypatch, sent):
    _two(world)
    _never_landed(world, **sent)
    delete('card')
    _finish(world, monkeypatch)
    assert _batch_left(world, world.files, 'unit') == ALL('unit')
    assert _state(world) == ('files_kept', ['kept_unproven'])


PLACED = {'conversation_id': RID, 'state': 'ready', 'part_index': 0}
HELD = {'conversation_id': None, 'state': 'quarantined', 'disposition': 'ambiguous_generation'}


@BOTH_PATHS
@pytest.mark.parametrize(
    'second, state, stays',
    [
        (None, 'pending', True),
        (HELD, 'quarantine_held', True),
        ({**HELD, 'conversation_id': RID}, 'quarantine_held', True),
        ({'conversation_id': None, 'state': 'ready', 'disposition': 'superseded'}, 'ready', False),
        ({**PLACED, 'part_index': 1}, 'ready', False),
    ],
    ids=['not placed yet', 'held', 'held with an id', 'superseded', 'placed here'],
)
def test_a_part_without_a_place_keeps_its_unit(world, path, delete, monkeypatch, second, state, stays):
    _two(world)
    parts = {'0': PLACED, **({'1': second} if second else {})}
    entry = {'projection_parts': parts, 'projection_part_count': 2, 'projection_state': state}
    _table(world, 'results').update(entry)
    delete('card')
    _finish(world, monkeypatch)
    assert _batch_left(world, world.files, 'unit') == (ALL('unit') if stays else set())
    assert _state(world) == (('files_kept', ['kept_unproven']) if stays else ('erased', []))


def test_a_unit_that_gains_a_living_recording_after_it_was_found_stays(world, delete, monkeypatch):
    """The run stops between finding the unit and erasing it. Meanwhile another part of it finds its place."""
    _two(world)
    delete('card')
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    checkpoint = purge_jobs.RunProgress.checkpoint

    def stop_after_discover(self, position, **kwargs):
        checkpoint(self, position, **kwargs)
        if position.get('phase') == 'dependents':
            raise resumable_purge.PurgeCheckpointed()

    with monkeypatch.context() as during:
        during.setattr(purge_jobs.RunProgress, 'checkpoint', stop_after_discover)
        assert 'checkpointed' in _run_batch_purges(monkeypatch, world)
    for table in ('jobs', 'results'):
        _table(world, table).update({'conversation_ids': firestore.ArrayUnion([OTHER])})
    _finish(world, monkeypatch)
    assert _batch_left(world, world.files, 'unit') == ALL('unit')
    assert _state(world) == ('files_kept', ['kept_other_conversation'])


@pytest.mark.parametrize('between', ['a hold', 'another upload'])
def test_an_original_is_judged_again_right_before_it_goes(world, archive, delete, monkeypatch, between):  # noqa: F811
    _two(world)
    original = _original(world, archive)
    _upload(world, original, [RID])
    delete('card')
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    judge = unlabelled.UnlabelledOriginals.judge
    seen = []

    def judged(self, name):
        found = judge(self, name)
        if not seen:
            if between == 'a hold':
                _hold(world)
            else:
                _batch(world, world.files, OTHER, 'again')
                _upload(world, original, [OTHER], segment='again')
        seen.append(found[0])
        return found

    monkeypatch.setattr(unlabelled.UnlabelledOriginals, 'judge', judged)
    _run_batch_purges(monkeypatch, world)
    assert seen[0] == 'erased' and original.exists()


@BOTH_PATHS
def test_a_deletion_paused_by_the_switch_goes_on_when_it_is_back(world, path, delete, monkeypatch, dispatched):
    _marked(world, delete, monkeypatch)
    with monkeypatch.context() as off:
        off.setenv(purge_jobs.TEXT_ERASURE_ENV, 'false')
        with pytest.raises(recording_text.RecordingTextPaused):
            _purge(world)
        assert _pending(world) is True and SECRET in _said(world) and _state(world) == ('owed', [])
        assert _batch_left(world, world.files, 'unit') == ALL('unit')
    _finish(world, monkeypatch)
    assert SECRET not in _said(world) and _state(world) == ('erased', [])


@pytest.mark.parametrize('delayed', [False, True])
def test_a_purge_queued_before_the_switch_went_off_waits(world, delete, monkeypatch, delayed):
    _two(world)
    delete('card')
    if delayed:
        _first_pass(world, monkeypatch)
        _batch(world, world.files, RID, 'unit')
    else:
        with pytest.raises(recording_text.RecordingFilesPending):
            _purge(world)
    job = _job(world, RID, delayed)
    past = purge_jobs._now() - 3 * purge_jobs.POST_WINDOW_LIMIT
    job.reference.update({'recording_due_at': past, **({'post_window_started_at': past} if delayed else {})})
    name, generation = job.id, dict(_reconcile(monkeypatch))[job.id]
    with monkeypatch.context() as off:
        off.setenv(purge_jobs.TEXT_ERASURE_ENV, 'false')
        assert _quick(name, generation) == 'paused' and name not in dict(_reconcile(monkeypatch))
    assert _batch_left(world, world.files, 'unit') == ALL('unit') and _job(world, RID, delayed).exists
    assert _quick(name, generation) == 'purged' and _batch_left(world, world.files, 'unit') == set()


def test_a_worker_from_before_the_check_never_runs_these_purges(world, delete, monkeypatch):
    """The older worker finds due jobs by ``due_at``, and claims none whose ``lease_until`` is ahead."""
    _two(world)
    delete('card')
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    ordinary = (
        purge_jobs.job_ref(world.client, world.uid, RID),
        purge_jobs.post_window_job(world.client, world.uid, RID)[0],
    )
    assert not any(ref.get().exists for ref in ordinary)
    older, late = load_worker().jobs, purge_jobs._now() + 10 * purge_jobs.POST_WINDOW_LIMIT
    monkeypatch.setattr(older, '_now', lambda: late)
    for delayed in (False, True):
        job = _job(world, RID, delayed)
        assert job.id not in {row.id for row in older.due_jobs(now=late, firestore_client=world.client)}
        assert not {'due_at', 'post_window_due_at'} & set(job.to_dict())
        # Even a task that this version queued finds the job taken.
        generation = purge_jobs.claim_dispatch(job.id, now=late, firestore_client=world.client)[0]
        assert older.run_job(job.id, generation, firestore_client=world.client) == 'in_progress'
        assert _job(world, RID, delayed).exists
    assert _batch_left(world, world.files, 'unit') == ALL('unit')


def test_a_deletion_that_an_older_version_closed_between_mark_and_erase_is_opened_again(world, delete, monkeypatch):
    """The older sweep knows no ``owed``. The delayed purge finds the words still there and erases no file."""
    _marked(world, delete, monkeypatch)
    _row(world, RID).update({'v3_audio_purge_pending': False})
    assert 'reopened' in _due(world, monkeypatch, delayed=True) and not _job(world, RID, delayed=True).exists
    assert _pending(world) is True and SECRET in _said(world)
    assert _batch_left(world, world.files, 'unit') == ALL('unit')
    _finish(world, monkeypatch)
    assert SECRET not in _said(world) and _state(world) == ('erased', [])


def test_no_file_goes_while_words_that_landed_after_the_decision_stay(world, delete, monkeypatch):
    _marked(world, delete, monkeypatch)
    _batch(world, world.files, RID, 'late')
    encoded = _encoded(world.uid, {'id': RID, 'transcript_segments': [_line(RID, 0), _line('late', 400)]})
    _row(world, RID).update({'transcript_segments': encoded['transcript_segments']})
    with pytest.raises(text_erasure.WordsLanded):
        _purge(world)
    _run_batch_purges(monkeypatch, world)
    assert f'{SECRET} 400' in _said(world) and _pending(world) is True
    for unit in ('unit', 'late'):
        assert _batch_left(world, world.files, unit) == ALL(unit)


def test_the_last_write_takes_no_words_off_a_row(world, delete, monkeypatch):
    """A writer that ignores the mark leaves a title, then a hold begins. Only ``empty_row``, which reads it, erases."""
    _marked(world, delete, monkeypatch)
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    _run_batch_purges(monkeypatch, world)
    settle = text_erasure.settle

    def held(*args, **kwargs):
        _row(world, RID).update({'structured': {'title': SECRET}})
        _hold(world)
        return settle(*args, **kwargs)

    with monkeypatch.context() as during:
        during.setattr(text_erasure, 'settle', held)
        with pytest.raises(store.Conflict):
            _purge(world)
    assert SECRET in _said(world) and _pending(world) is True
    with pytest.raises(legal_holds.LegalHoldActive):
        _purge(world)
    assert SECRET in _said(world)


def test_words_that_return_before_the_delayed_purge_reopen_the_deletion(world, delete, monkeypatch):
    _marked(world, delete, monkeypatch)
    _first_pass(world, monkeypatch)
    _row(world, RID).update({'structured': {'title': SECRET}})
    _due(world, monkeypatch, delayed=True)
    assert _state(world) == ('files_owed', []) and _pending(world) is True
    _due(world, monkeypatch)
    _purge(world) if _pending(world) else None
    assert SECRET not in _said(world) and _state(world) == ('erased', []) and _pending(world) is False


def test_an_older_file_that_cannot_be_judged_holds_up_no_later_deletion(  # noqa: F811
    world, archive, delete, monkeypatch
):
    _spoken(world, RID, 'card', 'unit')
    _spoken(world, OTHER, 'unrelated', 'other-unit')
    _upload(world, _original(world, archive), [RID], failed_segments=1)
    delete('card')
    _finish(world, monkeypatch)

    def judge(_self, _path):
        raise TimeoutError('synthetic listing timeout')

    failed = unlabelled.ORIGINALS.labels('failed')._value.get()
    monkeypatch.setattr(unlabelled.UnlabelledOriginals, 'judge', judge)
    delete('unrelated')
    _finish(world, monkeypatch, OTHER)
    assert _pending(world, OTHER) is False and _state(world, OTHER) == ('erased', [])
    assert _state(world)[0] == 'files_kept' and unlabelled.ORIGINALS.labels('failed')._value.get() > failed


def test_two_deletions_at_once_leave_nothing_of_a_shared_unit(world, delete, monkeypatch):
    _two(world)
    for table in ('jobs', 'results'):
        _table(world, table).update({'conversation_ids': [RID, OTHER]})
    delete('card')
    delete('living')
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    _run_batch_purges(monkeypatch, world)  # The other one is deleted and not emptied yet.
    _finish(world, monkeypatch, OTHER)
    _finish(world, monkeypatch)
    assert _batch_left(world, world.files, 'unit') == set()
    assert [_state(world, rid) for rid in (RID, OTHER)] == [('erased', [])] * 2


@BOTH_PATHS
def test_an_upload_that_reused_a_transcript_keeps_its_own_files(world, path, delete, monkeypatch):
    """It holds its own sound and falls back to it, so the unit whose transcript it reused may go."""
    _two(world)
    _never_landed(world)
    _batch(world, world.files, OTHER, 'alias')
    alias = {'source_alias_of': 'unit', 'source_alias': {'segment_id': 'unit'}, 'conversation_id': OTHER}
    _table(world, 'jobs', 'alias').update({**alias, 'source_conversation_ids': [RID]})
    delete('card')
    _finish(world, monkeypatch)
    assert _batch_left(world, world.files, 'unit') == set()
    assert _batch_left(world, world.files, 'alias') == ALL('alias')
