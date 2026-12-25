"""An original uploaded before its conversation existed gets its label once, when the whole upload is finished.

The archive writer, the linking, the projector's finish step, the purge and the later passes are the real code over the
local storage adapter. Conversation, intake and result rows are in memory.
"""

from types import SimpleNamespace
from unittest.mock import Mock

from google.api_core.exceptions import RetryError, ServiceUnavailable
from prometheus_client import REGISTRY
import pytest

from config.policy import ProjectionPolicy
from database import batch_pipeline_purge, session_audio_purge_jobs as later
from database.batch_pipeline_projection_protocol import ProjectionBlocked
from database.legal_holds import DestructiveOperationInProgress
from tests.unit.test_audio_purge_gate import UID, db  # noqa: F401 (fixture)
from tests.unit.test_merge_keeps_originals import BY_OWNER, lost_connection, marker, world  # noqa: F401 (fixtures)
from tests.unit.test_merge_own_audio import world as audio_world  # noqa: F401 (fixture)
from utils.batch_pipeline import owner_cancel_erase, retention, upload_originals
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.projection import Projector
from utils.other import storage
from utils.other.local_storage import LocalBlob

NAMESPACE = 'batch_pipeline_prod'
BINDING = {'projection_binding': {'segment_ids': ['unit-0', 'unit-1']}}  # What every unit knows of its upload.
NONE = ('unknown', None)  # What an original says before anybody knows its conversation.
LOST = ('multiple', '[]')  # And once nobody can say who needs it. Nothing erases it or links it again.


def part(conversation_id=None, **fields):
    return {'conversation_id': conversation_id, 'state': 'ready', **fields}


@pytest.fixture
def met():
    value = lambda outcome: REGISTRY.get_sample_value('omi_audio_purge_originals_total', {'outcome': outcome}) or 0
    before = {
        outcome: value(outcome)
        for outcome in ('linked', 'erased', 'still_used', 'awaited', 'unreadable', 'unnamed', 'lost')
    }
    return lambda: {outcome: value(outcome) - count for outcome, count in before.items() if value(outcome) != count}


@pytest.fixture
def phone(world, monkeypatch, tmp_path):  # noqa: F811
    """A phone that uploads recordings before the server has a conversation for them."""
    rows, merges = world.firestore.rows, world.merges
    monkeypatch.setattr(later, 'get_firestore_client', lambda: world.firestore)
    monkeypatch.setattr(storage.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: 'standard')
    monkeypatch.setattr(retention, 'expire_completed_segment', lambda *_args: True)

    def upload(job, *seconds, conversation_id=None, old=False):
        files = []
        for second in seconds:
            path = tmp_path / f'audio_omimobilebatch001_opus_16000_1_fs160_{second}.bin'
            path.write_bytes(f'recording {second}'.encode())
            files.append(str(path))
        details = {'sync_job_id': job, 'conversation_id': conversation_id}
        paths = storage.archive_mobile_batch_raw_files(UID, files, details)
        assert len(paths) == len(seconds)
        units = ['unit-0', 'unit-1']
        intake = {'segment_ids': units, 'raw_capture_paths': paths, 'conversation_id': conversation_id}
        if not old:
            intake['total_units'] = 2
        rows[f'{NAMESPACE}_intakes', job] = intake
        return paths

    def place(**units):
        for name, receipts in units.items():
            unit = name.replace('_', '-')
            placed = (
                {'projection_parts': {str(i): receipt for i, receipt in enumerate(receipts)}}
                if isinstance(receipts, list)
                else {'projection': receipts}
            )
            rows[f'{NAMESPACE}_results', unit] = {'projection_state': 'ready', **placed}
            rows[f'{NAMESPACE}_jobs', unit] = {'owner_id': UID, **BINDING}

    acknowledged, published = [], []
    ref = lambda table, key: world.firestore.collection(f'{NAMESPACE}_{table}').document(key)
    projector = object.__new__(Projector)
    projector.clock, projector.publish = lambda: 1.0, lambda _binding, result: published.append(result)
    projector.store = SimpleNamespace(
        store=None, ref=ref, acknowledge=lambda unit, *_args, **_kw: acknowledged.append(unit) or True
    )

    def finish(job, *new, updated=(), **fields):
        binding = ProjectionBinding(UID, job, 'content', ('unit-0', 'unit-1'))
        result = {'outcome': 'success', 'new_memories': list(new), 'updated_memories': list(updated), **fields}
        done = projector.publish_completion(binding, result, policy=None)
        rows[f'{NAMESPACE}_intakes', job].update(expires_at='later', originals_linked=True)
        return done

    def purge(job, *deleted):
        intake = rows[f'{NAMESPACE}_intakes', job]
        upload_originals.link_before_purge(world.firestore, NAMESPACE, UID, intake, deleted)
        del rows[f'{NAMESPACE}_intakes', job]

    def note(job, *conversations, units=1):
        # A purge took the first units off the row and left this note.
        row = rows[f'{NAMESPACE}_intakes', job]
        row['originals_also_used_by'] = {'units': units, 'conversations': list(conversations)}
        row['segment_ids'] = row['segment_ids'][units:]

    def label(path):
        blob = world.bucket.get_blob(path)
        return blob and (blob.metadata.get('conversation_id'), blob.metadata.get('conversation_ids'))

    def delete(cid):
        rows[marker(cid)] = BY_OWNER
        storage.delete_conversation_audio_files(UID, cid)
        rows.pop(('users', UID, 'conversations', cid), None)

    def refuse(job, error, **fields):
        def complete(*_args, **_kwargs):
            raise error

        projector.store.prepare_accounting = lambda *_args, **_kwargs: {'source_deleted': True}
        projector.store.complete = complete
        binding = ProjectionBinding(UID, job, 'content', ('unit-0', 'unit-1'), **fields)
        with pytest.raises(ProjectionBlocked) as refused:
            projector.complete_content('unit-1', binding, policy=ProjectionPolicy())
        assert refused.value is error and not published and not acknowledged

    return SimpleNamespace(
        world=world,
        rows=rows,
        merges=merges,
        upload=upload,
        place=place,
        finish=finish,
        refuse=refuse,
        purge=purge,
        note=note,
        label=label,
        delete=delete,
        published=published,
        acknowledged=acknowledged,
    )


def test_a_file_uploaded_before_its_conversation_is_erased_with_it(phone, met):
    (path,), (other,) = phone.upload('job', 1000), phone.upload('elsewhere', 2000)
    before = phone.world.bucket.get_blob(path)
    assert phone.label(path) == NONE
    phone.finish('job', 'conversation')
    blob = phone.world.bucket.get_blob(path)
    assert phone.label(path) == ('conversation', '["conversation"]')
    # Only the two label fields changed, and nothing else in the bucket.
    links = ('conversation_id', 'conversation_ids')
    assert {k: v for k, v in blob.metadata.items() if k not in links} == {
        k: v for k, v in before.metadata.items() if k not in links
    }
    assert blob.metadata['sync_job_id'] == 'job' and blob.download_as_bytes() == b'recording 1000'
    # The phone sends the same recording again, and stores nothing new.
    assert phone.upload('again', 1000) == [path] and phone.label(path) == ('conversation', '["conversation"]')
    phone.finish('again', 'conversation')
    phone.delete('conversation')
    assert phone.label(path) is None and phone.label(other) == NONE
    assert met() == {'linked': 1, 'erased': 1, 'unnamed': 1}


def test_a_file_of_two_conversations_waits_for_both_and_goes_with_the_last(phone):
    (path,) = phone.upload('job', 1000)
    phone.world.linked('second')
    phone.finish('job', 'first', updated=['second'])
    assert phone.label(path) == ('multiple', '["first", "second"]')
    phone.delete('first')
    assert phone.label(path) == ('second', '["second"]')
    phone.delete('second')
    assert phone.label(path) is None


def test_a_link_adds_to_the_conversation_the_phone_named(phone):
    (path,) = phone.upload('job', 1000, conversation_id='named')
    phone.finish('job', 'named')
    assert phone.label(path) == ('named', None)
    phone.finish('job', 'actual')
    assert phone.label(path) == ('multiple', '["actual", "named"]')


def test_a_file_stored_before_its_recording_was_known_takes_its_label_on_the_next_attempt(phone):
    """A stored file is not written again, so the upload route links it."""
    (path,) = phone.upload('first', 1000)
    assert phone.upload('again', 1000, conversation_id='recording') == [path] and phone.label(path) == NONE
    upload_originals.link(UID, [path], {'recording'})
    assert phone.label(path) == ('recording', '["recording"]')
    for job in ('first', 'again'):
        phone.finish(job, 'recording')
    phone.delete('recording')
    assert phone.label(path) is None


@pytest.mark.parametrize('last', ['finish', 'purge'])
def test_a_file_also_names_who_a_purge_of_one_part_left_on_the_row(phone, last):
    (path,) = phone.upload('job', 1000)
    phone.note('job', 'merged-source')
    phone.merges['merged-source'] = 'merged'
    phone.place(unit_0=part('conversation'), unit_1=part('conversation'))
    phone.finish('job', 'conversation') if last == 'finish' else phone.purge('job', 'conversation')
    assert phone.label(path) == ('multiple', '["conversation", "merged"]')


def test_a_file_whose_only_speech_was_in_a_part_deleted_earlier_is_erased(phone):
    """The rest of the upload had no speech, so its finish names nobody else."""
    (path,) = phone.upload('job', 1000)
    phone.note('job', 'conversation')
    phone.rows[marker('conversation')] = BY_OWNER
    phone.place(unit_0=part(), unit_1=part())
    phone.finish('job')
    assert phone.world.run_later() == ['erased'] and phone.label(path) is None


@pytest.mark.parametrize('answer', ['refused', 'lost'])
def test_a_finish_stopped_halfway_keeps_its_rows_and_the_next_one_links_the_rest(phone, monkeypatch, answer):
    paths = phone.upload('job', 1000, 2000)
    real, calls = LocalBlob.patch, []

    def patch(blob, **kwargs):
        calls.append(blob.name)
        if len(calls) != 2:
            return real(blob, **kwargs)
        if answer == 'lost':
            real(blob, **kwargs)
        raise ServiceUnavailable('storage unavailable')

    monkeypatch.setattr(LocalBlob, 'patch', patch)
    with pytest.raises(ProjectionBlocked, match='not linked yet'):
        phone.finish('job', 'conversation')
    # The owner sees the result, but nothing was retired, so the same step runs again.
    assert len(phone.published) == 1 and phone.acknowledged == []
    phone.finish('job', 'conversation')
    assert [phone.label(path) for path in paths] == [('conversation', '["conversation"]')] * 2
    assert phone.acknowledged == ['unit-0', 'unit-1'] and len(calls) == (3 if answer == 'refused' else 2)


def test_a_finish_that_meets_a_running_deletion_changes_no_label_and_runs_again(phone, monkeypatch):
    (path,) = phone.upload('job', 1000)

    def busy(uid, bucket):
        assert uid == UID and bucket.name == phone.world.bucket.name
        raise DestructiveOperationInProgress('another destructive operation owns the account gate')

    with monkeypatch.context() as deleting:
        deleting.setattr(storage, 'owner_storage_write_gate', busy)
        with pytest.raises(ProjectionBlocked, match='not linked yet'):
            phone.finish('job', 'conversation')
    assert phone.label(path) == NONE and phone.acknowledged == []
    phone.finish('job', 'conversation')
    assert phone.label(path) == ('conversation', '["conversation"]')


def test_a_live_recording_reads_nothing_to_link(phone):
    unread = SimpleNamespace(ref=lambda *_: pytest.fail('read a row'))
    binding = ProjectionBinding(UID, 'job', 'content', ('unit-0',), native_record=True)
    upload_originals.link_finished(unread, binding, {'new_memories': ['conversation']})


@pytest.mark.parametrize('parts', [False, True])
def test_a_conversation_deleted_before_its_upload_finished_still_takes_its_file(phone, met, parts):
    (path,) = phone.upload('job', 1000)
    phone.delete('conversation')
    gone = part(deleted_conversation_id='conversation', disposition='output_deleted')
    phone.place(unit_0=[gone, part()] if parts else gone, unit_1=part())
    phone.finish('job', reason_code='conversation_deleted')
    assert phone.label(path) == ('conversation', '["conversation"]')
    assert phone.world.run_later() == ['erased'] and phone.label(path) is None
    assert met() == {'unnamed': 1, 'linked': 1, 'erased': 1}


def test_a_purge_links_the_files_of_an_unfinished_upload_before_it_removes_the_list(phone):
    (path,) = phone.upload('job', 1000)
    phone.delete('conversation')
    phone.place(unit_0=part('conversation'))
    # Not transcribed yet, but the purge takes it because it was planned for the deleted conversation.
    phone.rows[f'{NAMESPACE}_jobs', 'unit-1'] = {'conversation_id': 'conversation', **BINDING}
    phone.purge('job', 'conversation')
    assert phone.label(path) == ('conversation', '["conversation"]')
    assert phone.world.run_later() == ['erased'] and phone.label(path) is None


def test_a_purge_takes_a_part_without_speech_as_placed(phone):
    (path,) = phone.upload('job', 1000)
    phone.rows[marker('conversation')] = BY_OWNER
    phone.place(unit_0=part('conversation'), unit_1=part())
    phone.purge('job', 'conversation')
    assert phone.label(path) == ('conversation', '["conversation"]')


@pytest.mark.parametrize('error', [ServiceUnavailable('names the file'), RetryError('names the file', None)])
def test_a_purge_that_cannot_reach_the_file_fails_without_naming_it(phone, monkeypatch, error):
    (path,) = phone.upload('job', 1000)
    phone.rows[marker('deleted')] = {}
    phone.place(unit_0=part('deleted'), unit_1=part('deleted'))
    monkeypatch.setattr(LocalBlob, 'patch', Mock(side_effect=error))
    with pytest.raises(RuntimeError, match=f'not linked: {type(error).__name__}$') as failed:
        phone.purge('job', 'deleted')
    assert failed.value.__suppress_context__
    assert phone.label(path) == NONE  # The purge has not removed the row, so it runs again.


def test_a_purge_names_every_conversation_of_the_upload(phone):
    (path,) = phone.upload('job', 1000)
    phone.delete('deleted')
    phone.world.linked('kept')
    phone.world.linked('next')  # Where the speech went on when ``kept`` was full.
    rolled_over = part('kept', size_rollover_outputs=[part('kept'), part('next')])
    phone.place(unit_0=[part('deleted'), part('kept')], unit_1=rolled_over)
    phone.purge('job', 'deleted')
    assert phone.label(path) == ('multiple', '["deleted", "kept", "next"]')
    assert phone.world.run_later() == ['erased'] and phone.label(path) == ('multiple', '["kept", "next"]')


@pytest.mark.parametrize('other', ['has no rows', 'is not placed', 'and this one are silent'])
def test_a_purge_that_cannot_tell_every_conversation_leaves_the_file_and_counts_it(phone, met, other):
    (path,) = phone.upload('job', 1000)
    phone.rows[marker('deleted')] = {}
    phone.place(unit_0=part() if other == 'and this one are silent' else part('deleted'))
    if other == 'is not placed':
        phone.rows[f'{NAMESPACE}_jobs', 'unit-1'] = {'conversation_id': 'somewhere', **BINDING}
        phone.rows[f'{NAMESPACE}_results', 'unit-1'] = {'projection_state': 'pending'}
    elif other != 'has no rows':
        phone.place(unit_1=part())
    phone.purge('job', 'deleted')
    silent = other == 'and this one are silent'
    assert phone.label(path) == (NONE if silent else LOST)
    assert phone.world.run_later() == [] and met() == ({'unnamed': 1} if silent else {'lost': 1})


@pytest.mark.parametrize('sign', ['its rows expire', 'a unit is completed'])
def test_a_purge_links_the_files_of_an_upload_that_finished_before_uploads_were_linked(phone, sign):
    (path,) = phone.upload('job', 1000, conversation_id='deleted')
    phone.rows[marker('deleted')] = BY_OWNER
    phone.world.linked('next')
    phone.place(unit_0=part('deleted', size_rollover_outputs=[part('deleted'), part('next')]))  # Unit 1 has expired.
    if sign == 'its rows expire':
        phone.rows[f'{NAMESPACE}_intakes', 'job']['expires_at'] = 'later'
    else:
        phone.rows[f'{NAMESPACE}_results', 'unit-0']['projection_state'] = 'completed'
    phone.purge('job', 'deleted')
    assert phone.label(path) == ('multiple', '["deleted", "next"]')
    assert phone.world.run_later() == ['erased'] and phone.label(path) == ('next', '["next"]')


def test_a_purge_leaves_the_files_of_a_linked_upload(phone, monkeypatch):
    (path,) = phone.upload('job', 1000)
    phone.finish('job', 'conversation')
    monkeypatch.setattr(upload_originals, 'link', Mock(side_effect=AssertionError('already linked')))
    phone.purge('job', 'conversation')
    assert phone.label(path) == ('conversation', '["conversation"]')


@pytest.mark.parametrize('named', [None, 'deleted'])
def test_a_file_that_lost_its_links_gets_none_back_from_another_upload(phone, met, named):
    (path,) = phone.upload('job', 1000, conversation_id=named)
    phone.rows[marker('deleted')] = BY_OWNER
    phone.place(unit_0=part('deleted'))
    phone.purge('job', 'deleted')  # Nobody can say where the speech of unit 1 went.
    assert phone.label(path) == LOST and met() == {'lost': 1}
    assert phone.upload('again', 1000) == [path]
    phone.finish('again', 'conversation')
    phone.delete('conversation')
    assert phone.label(path) == LOST


@pytest.fixture
def unfinished(phone):
    """The phone named a conversation. It was full, so its speech went on in ``next``, and a part still waits."""
    (path,) = phone.upload('job', 1000, conversation_id='named')
    phone.world.linked('next')
    phone.place(unit_0=part('named', size_rollover_outputs=[part('named'), part('next')]))
    return path


def test_a_file_waits_for_the_rest_of_its_upload_before_a_deletion_takes_it(phone, unfinished, met):
    phone.delete('named')
    assert phone.label(unfinished) == ('named', None) and met() == {'awaited': 1}
    phone.finish('job', 'next')
    assert phone.label(unfinished) == ('multiple', '["named", "next"]')
    assert phone.world.run_later() == ['erased'] and phone.label(unfinished) == ('next', '["next"]')
    phone.delete('next')
    assert phone.label(unfinished) is None


def test_a_file_waits_for_a_unit_that_only_repeats_an_earlier_upload(phone, met):
    """If what it repeats is deleted, the unit goes on with its own audio, to a conversation nobody knows yet."""
    (path,) = phone.upload('job', 1000, conversation_id='conversation')
    phone.place(unit_0=part('conversation'), unit_1=part('conversation', disposition='source_alias'))
    phone.delete('conversation')
    assert phone.label(path) == ('conversation', None) and met() == {'awaited': 1}
    phone.finish('job', 'conversation')
    assert phone.world.run_later() == ['erased'] and phone.label(path) is None


@pytest.mark.parametrize('waits_for, left', [('named', ('next', '["next"]')), ('somewhere', LOST)])
def test_a_purge_of_a_waiting_upload_keeps_the_file_for_who_else_needs_it(phone, unfinished, waits_for, left):
    phone.delete('named')
    phone.rows[f'{NAMESPACE}_jobs', 'unit-1'] = {'conversation_id': waits_for, **BINDING}
    phone.purge('job', 'named')
    phone.world.run_later()
    assert phone.label(unfinished) == left
    phone.delete('next')  # If nobody can say where the last part goes, nothing erases the file any more.
    assert (phone.label(unfinished) is None) is (waits_for == 'named')


@pytest.mark.parametrize('others', ['unit', 'purged unit'])
def test_an_upload_that_is_placed_but_never_finishes_names_its_conversations(phone, unfinished, met, others):
    """Its finish can be refused for good, so no file may wait for it."""
    phone.place(unit_0=part('named'), unit_1=part('next' if others == 'unit' else None))
    if others == 'purged unit':
        phone.note('job', 'next')
    phone.delete('named')
    assert phone.label(unfinished) == ('next', '["next"]') and met() == {'still_used': 1}
    phone.delete('next')
    assert phone.label(unfinished) is None


@pytest.mark.parametrize('sign', ['its files are linked', 'it has no units'])
def test_a_finished_upload_does_not_keep_a_file(phone, unfinished, sign):
    change = {'originals_linked': True} if sign == 'its files are linked' else {'segment_ids': []}
    phone.rows[f'{NAMESPACE}_intakes', 'job'].update(change)
    phone.delete('named')
    assert phone.label(unfinished) is None


@pytest.mark.parametrize('sign', ['its rows expire', 'a unit is completed'])
def test_an_upload_that_finished_before_uploads_were_linked_still_names_its_conversations(phone, unfinished, sign):
    """The label names only the conversation that the phone asked for."""
    if sign == 'its rows expire':
        phone.rows[f'{NAMESPACE}_intakes', 'job']['expires_at'] = 'later'
    else:
        phone.rows[f'{NAMESPACE}_results', 'unit-0']['projection_state'] = 'completed'
    phone.delete('named')
    assert phone.label(unfinished) == ('next', '["next"]')
    phone.delete('next')
    assert phone.label(unfinished) is None


def test_a_purge_reads_the_units_of_an_upload_once_for_all_its_files(phone, monkeypatch):
    paths = phone.upload('job', 1000, 2000, 3000, conversation_id='named')
    phone.place(unit_0=part('named'), unit_1=part('named'))
    real, read = batch_pipeline_purge.result_document, []
    monkeypatch.setattr(
        batch_pipeline_purge, 'result_document', lambda client, ns, unit: read.append(unit) or real(client, ns, unit)
    )
    storage.delete_conversation_originals(UID, ['named'])
    assert [phone.label(path) for path in paths] == [None] * 3 and read == ['unit-0', 'unit-1']


@pytest.mark.parametrize('deleted', [True, False])
def test_a_cancelled_upload_owes_the_file_that_waited_for_it(phone, deleted):
    (path,) = phone.upload('job', 1000, conversation_id='conversation')
    phone.finish('job', 'conversation')
    assert phone.upload('again', 1000) == [path]  # The same recording, and not placed yet.
    if deleted:
        phone.delete('conversation')
    assert phone.label(path) == ('conversation', None)
    owner_cancel_erase.FirestoreEraser(NAMESPACE).erase_archives(UID, 'bp_again', (path,))
    phone.rows[f'{NAMESPACE}_intakes', 'again']['raw_capture_paths'] = []
    assert phone.world.run_later() == (['erased'] if deleted else [])
    assert (phone.label(path) is None) is deleted


def test_a_file_stays_if_its_upload_cannot_be_read(phone, unfinished, monkeypatch, met):
    monkeypatch.setattr(batch_pipeline_purge, 'upload_users', Mock(side_effect=ServiceUnavailable('synthetic')))
    with pytest.raises(storage.StoragePrefixPurgeError, match='1 kept'):
        phone.delete('named')
    assert phone.label(unfinished) == ('named', None) and met() == {'unreadable': 1}


@pytest.mark.parametrize('named', [None, 'conversation'])
def test_a_unit_whose_purge_stopped_halfway_leaves_nobody_to_erase_the_file(phone, named):
    """The purge has erased where the unit's speech went, and not yet said so on the row of the upload."""
    (path,) = phone.upload('job', 1000, conversation_id=named)
    phone.rows[f'{NAMESPACE}_results', 'unit-0'] = {'projection_state': 'erased'}
    phone.place(unit_1=part('conversation'))
    phone.finish('job', 'conversation')
    assert phone.label(path) == LOST
    phone.delete('conversation')
    assert phone.label(path) == LOST


@pytest.mark.parametrize('again', [True, False])
def test_a_unit_whose_purge_stopped_halfway_keeps_the_file_of_a_finished_upload(phone, met, again):
    """A server from before uploads were linked finished it, so the file names only who the phone named."""
    (path,) = phone.upload('job', 1000, conversation_id='named')
    phone.rows[f'{NAMESPACE}_intakes', 'job']['expires_at'] = 'later'
    phone.rows[f'{NAMESPACE}_results', 'unit-0'] = {'projection_state': 'erased'}  # It had gone on in another one.
    phone.place(unit_1=part('named'))
    if again:
        phone.purge('job', 'named')
    phone.delete('named')
    assert phone.label(path) == (LOST if again else ('named', None))
    # The later purge meets it again, and only the first one counts it as lost.
    assert met() == ({'lost': 1, 'unnamed': 1} if again else {'awaited': 1})


@pytest.mark.parametrize('then', ['finish', 'purge', 'delete'])
def test_a_purged_unit_that_could_not_say_where_it_went_keeps_the_file(phone, then):
    (path,) = phone.upload('job', 1000, conversation_id='conversation')
    phone.rows[f'{NAMESPACE}_intakes', 'job'].update(originals_also_used_by=None, segment_ids=['unit-1'])
    phone.place(unit_1=part('conversation'))
    if then == 'finish':
        phone.finish('job', 'conversation')
    elif then == 'purge':
        phone.purge('job', 'conversation')
    phone.delete('conversation')
    assert phone.label(path) == (('conversation', None) if then == 'delete' else LOST)


@pytest.mark.parametrize('waits', ['next part', 'held part', 'only an earlier choice was deleted', 'nothing'])
@pytest.mark.parametrize('takes', ['row', 'unit'])
def test_a_unit_with_speech_left_to_place_keeps_the_file(phone, waits, takes):
    """One part went to the deleted conversation. The next can still go to one nobody knows yet."""
    (path,) = phone.upload('job', 1000)
    phone.place(unit_0=[part('conversation')], unit_1=part('conversation' if takes == 'row' else 'other'))
    result, job = (phone.rows[f'{NAMESPACE}_{table}', 'unit-0'] for table in ('results', 'jobs'))
    if waits == 'next part':
        result.update(projection_state='pending', projection_part_count=2)
    elif waits == 'held part':
        result['projection_state'] = 'persisted'
        result['projection_parts']['1'] = part(state='quarantined')
    elif waits != 'nothing':
        del phone.rows[f'{NAMESPACE}_results', 'unit-0']
        job['source_alias_fallback'] = {'prior_dependencies': ['conversation']}
    if takes == 'row':
        phone.purge('job', 'conversation')
        assert phone.label(path) == (LOST if waits != 'nothing' else ('conversation', '["conversation"]'))
        return
    used = upload_originals.still_needed_by(
        phone.world.firestore, NAMESPACE, UID, phone.rows[f'{NAMESPACE}_intakes', 'job'], {'unit-0'}, {'conversation'}
    )
    assert used == (None if waits != 'nothing' else {'conversation'})


@pytest.mark.parametrize('row', ['old', 'new'])
@pytest.mark.parametrize('then', ['finish', 'purge', 'delete'])
def test_a_unit_that_a_version_without_notes_purged_keeps_the_file(phone, met, row, then):
    """It can have filled a second conversation, and nothing says so. Also while two versions run side by side."""
    (path,) = phone.upload('job', 1000, conversation_id='conversation', old=row == 'old')
    phone.place(unit_1=part('conversation'))
    phone.rows[f'{NAMESPACE}_intakes', 'job']['segment_ids'] = ['unit-1']
    if then == 'finish':
        phone.finish('job', 'conversation')
    elif then == 'purge':
        phone.purge('job', 'conversation')
    phone.delete('conversation')
    assert phone.label(path) == (('conversation', None) if then == 'delete' else LOST)
    assert met()['awaited' if then == 'delete' else 'lost'] == 1


@pytest.mark.parametrize('then', ['finish', 'purge', 'delete'])
def test_an_upload_from_before_the_unit_count_still_gives_up_its_file(phone, then):
    (path,) = phone.upload('job', 1000, conversation_id='conversation', old=True)
    phone.place(unit_0=part('conversation'), unit_1=part('conversation'))
    if then == 'finish':
        phone.finish('job', 'conversation')
    elif then == 'purge':
        phone.purge('job', 'conversation')
    phone.delete('conversation')
    assert phone.label(path) is None


def test_a_purge_says_so_if_another_one_erased_the_unit_and_left_it_on_the_row(phone):
    phone.upload('job', 1000)
    intake = phone.rows[f'{NAMESPACE}_intakes', 'job']
    needed = lambda: upload_originals.still_needed_by(
        phone.world.firestore, NAMESPACE, UID, intake, {'unit-0', 'unit-1'}, {'conversation'}
    )
    phone.place(unit_0=part('conversation'), unit_1=part('next'))
    assert needed() == {'conversation', 'next'}
    phone.rows[f'{NAMESPACE}_results', 'unit-1'] = {'projection_state': 'erased'}
    assert needed() is None
    intake['originals_linked'] = True
    assert needed() == set()


def test_a_step_that_repeats_owes_one_more_look_and_not_many(phone):
    (path,) = phone.upload('job', 1000)
    phone.rows[marker('conversation')] = BY_OWNER
    owed = lambda: [dict(row) for key, row in phone.rows.items() if key[0] == later.SESSION_AUDIO_COLLECTION]
    phone.finish('job', 'conversation')
    first = owed()
    for _ in range(2):
        phone.finish('job', 'conversation')
    assert len(first) == 1 and owed() == first  # A repeat does not put the look off either.
    assert phone.world.run_later() == ['erased'] and phone.label(path) is None


def test_a_file_linked_while_the_last_look_runs_is_looked_at_once_more(phone):
    (path,) = phone.upload('job', 1000)
    phone.rows[marker('conversation')] = BY_OWNER
    later.owe_originals(UID, 'conversation')
    [owed] = [key for key in phone.rows if key[0] == later.SESSION_AUDIO_COLLECTION]
    look = phone.rows[owed]
    look.update(generation=1, armed_at=look['armed_at'] - later.PASSES[-1])

    def erase(*_args):  # It has listed the files before this one got its link.
        phone.finish('job', 'conversation')

    assert later.run(owed[1], 1, erase=erase, firestore_client=phone.world.firestore) == 'superseded'
    assert phone.world.run_later() == ['erased'] and phone.label(path) is None


def test_an_upload_without_speech_is_counted_and_left_alone(phone, met):
    (path,) = phone.upload('job', 1000)
    phone.place(unit_0=part(), unit_1=part())
    phone.finish('job', outcome='expected_silence')
    assert phone.label(path) == NONE and met() == {'unnamed': 1}


def test_a_file_that_is_gone_or_has_a_broken_list_does_not_hold_up_its_upload(phone, met):
    gone, broken, path = phone.upload('job', 1000, 2000, 3000)
    phone.world.bucket.blob(gone).delete()
    blob = phone.world.bucket.get_blob(broken)
    blob.metadata = {**blob.metadata, 'conversation_ids': '{'}
    blob.patch()
    phone.finish('job', 'conversation')
    assert phone.label(gone) is None and phone.label(broken)[1] == '{'
    assert phone.label(path) == ('conversation', '["conversation"]') and met() == {'linked': 1, 'unreadable': 1}


@pytest.fixture
def writes(monkeypatch):
    """Every list of conversations that is written on a file, and what happens right after each write."""
    real, lists = LocalBlob.patch, []
    seen = SimpleNamespace(lists=lists, after=lambda: None)

    def patch(blob, **kwargs):
        real(blob, **kwargs)
        if 'conversation_ids' in blob.metadata:
            lists.append(blob.metadata['conversation_ids'])
        seen.after()

    monkeypatch.setattr(LocalBlob, 'patch', patch)
    return seen


@pytest.mark.parametrize('named', [None, 'conversation', 'earlier'])
def test_a_conversation_merged_before_the_link_hands_its_file_to_the_merged_one(phone, writes, named):
    (path,) = phone.upload('job', 1000, conversation_id=named)
    phone.merges.update({'conversation': 'merged', 'earlier': 'merged', 'merged': 'merged-again'})
    phone.world.linked('merged-again')
    for _ in range(2):
        phone.finish('job', 'conversation')
    # One write. The merged-away ones leave the label: nobody can delete them any more.
    assert phone.label(path) == ('merged-again', '["merged-again"]') and writes.lists == ['["merged-again"]']
    phone.merges.clear()  # The record of a merge does not stay forever.
    phone.delete('merged-again')
    assert phone.label(path) is None


def test_a_finish_refused_after_a_merge_labels_the_file_and_still_refuses(phone, writes):
    (path,) = phone.upload('job', 1000)
    phone.place(unit_0=part('conversation'), unit_1=part('other'))
    phone.merges['conversation'] = 'merged'
    phone.world.linked('merged')
    for _ in range(2):  # The refused step repeats. Its label is written once.
        phone.refuse('job', ProjectionBlocked('projected conversation deleted'))
    assert phone.label(path) == ('multiple', '["merged", "other"]') and len(writes.lists) == 1
    phone.delete('other')
    assert phone.label(path) == ('merged', '["merged"]')
    phone.delete('merged')
    assert phone.label(path) is None


def test_a_merged_conversation_deleted_before_the_refused_finish_still_takes_the_file(phone):
    (path,) = phone.upload('job', 1000)
    phone.place(unit_0=part('conversation'), unit_1=part())
    phone.merges['conversation'] = 'merged'
    phone.delete('merged')
    assert phone.label(path) == NONE  # The upload was not finished, and none of its rows named the merged one.
    phone.refuse('job', ProjectionBlocked('projected conversation deleted'))
    assert phone.world.run_later() == ['erased'] and phone.label(path) is None


@pytest.mark.parametrize('state', ['pending', 'quarantine_held', 'erased'])
def test_a_refused_finish_with_a_part_not_placed_leaves_the_file(phone, state):
    (path,) = phone.upload('job', 1000)
    phone.place(unit_0=part('conversation'), unit_1=part('other'))
    phone.rows[f'{NAMESPACE}_results', 'unit-1']['projection_state'] = state
    phone.refuse('job', ProjectionBlocked('sibling binding mismatch'))
    assert phone.label(path) == NONE


def test_a_label_that_fails_does_not_change_the_refusal(phone, monkeypatch, caplog):
    (path,) = phone.upload('job', 1000)
    phone.place(unit_0=part('conversation'), unit_1=part('other'))
    monkeypatch.setattr(LocalBlob, 'patch', lost_connection)
    phone.refuse('job', ProjectionBlocked('projected conversation deleted'))
    assert phone.label(path) == NONE
    [line] = [row.getMessage() for row in caplog.records if 'link_refused' in row.getMessage()]
    assert line == 'event=batch_projection action=link_refused exception_type=RuntimeError'


def test_a_refused_live_recording_reads_nothing(phone, monkeypatch):
    monkeypatch.setattr(phone.world.firestore, 'collection', lambda _name: pytest.fail('nothing to link'))
    phone.refuse('job', ProjectionBlocked('content ledger owner lost'), native_record=True)


def test_a_merge_that_becomes_final_during_the_link_still_gets_the_file(phone, writes):
    (path,) = phone.upload('job', 1000)
    writes.after = lambda: phone.merges.update({'conversation': 'merged'})
    phone.finish('job', 'conversation')
    assert phone.label(path) == ('merged', '["merged"]')


def test_a_link_for_a_conversation_that_is_already_deleted_owes_only_its_audio(phone):
    """The upload route calls this for the conversation the phone named."""
    (path,) = phone.upload('job', 1000, conversation_id='conversation')
    del phone.rows[f'{NAMESPACE}_intakes', 'job']  # It comes later, or not at all.
    phone.rows[marker('conversation')] = BY_OWNER
    upload_originals.follow(UID, [path], ['conversation'])
    assert {row[0] for row in phone.rows if row[0].endswith('_jobs')} == {later.SESSION_AUDIO_COLLECTION}
    assert phone.world.run_later() == ['erased'] and phone.label(path) is None


def test_a_file_for_a_live_session_that_was_removed_as_empty_is_kept(phone):
    (path,) = phone.upload('job', 1000, conversation_id='conversation')
    phone.rows[marker('conversation')] = {'deleted_at': 1}
    upload_originals.follow(UID, [path], ['conversation'])
    assert phone.world.run_later() == [] and phone.label(path) == ('conversation', None)


def test_a_file_for_a_recording_whose_last_conversation_was_deleted_is_erased(phone):
    """Its marker can be from before such markers said that a person deleted it."""
    (path,) = phone.upload('job', 1000, conversation_id='recording')
    del phone.rows[f'{NAMESPACE}_intakes', 'job']
    phone.rows[marker('recording')] = {'deleted_at': 1}
    phone.world.linked('recording', deleted=True, v3_audio_erased=True)
    upload_originals.follow(UID, [path], ['recording'])
    assert phone.world.run_later() == ['erased'] and phone.label(path) is None


def test_a_file_of_another_owner_is_never_linked(phone):
    (path,) = phone.upload('job', 1000)
    with pytest.raises(ValueError, match='owner'):
        upload_originals.link('someone-else', [path], {'conversation'})
