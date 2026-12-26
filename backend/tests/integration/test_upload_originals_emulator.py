"""An upload's original follows its speech into conversations that appear later, on the Firestore emulator.

The archive writer, the projector, the conversation purge, the links and the later passes are the real code. The
bucket is local storage. Run as ``test_batch_pipeline_projection_firestore.py`` says.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import functools
import json
from types import SimpleNamespace

from google.api_core.exceptions import ServiceUnavailable
from google.cloud import firestore
import pytest

from database import _client, batch_pipeline_conversation_purge as conversation_purge, batch_pipeline_purge
from database import conversation_merge_jobs, raw_live_route_writes, session_audio_purge_jobs as later
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_projection_protocol import ProjectionBlocked
from tests.integration.test_batch_pipeline_projection_firestore import active_rows, lane, multipart  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import bucket, merge  # noqa: F401  (pytest fixtures)
from tests.unit.test_conversation_purge_artifact_union import _Progress
from tests.unit.test_upload_originals import met  # noqa: F401  (pytest fixture)
from utils.batch_pipeline import go_session_audio, projection, upload_originals
from utils.other import storage
from utils.other.local_storage import LocalBlob

pytestmark = pytest.mark.integration
NONE = ('unknown', None)


@pytest.fixture
def phone(lane, bucket, monkeypatch, tmp_path):  # noqa: F811
    lane.user.set({'data_protection_level': 'standard', 'private_cloud_sync_enabled': True})
    for module in (conversation_purge, batch_pipeline_purge):
        monkeypatch.setattr(module, 'NAMESPACES', (lane.store.namespace,))
    monkeypatch.setattr(batch_pipeline_purge, 'get_data_plane_firestore_client', lambda: lane.client)
    audio = tmp_path / 'audio_omimobilebatch001_opus_16000_1_fs160_1000.bin'
    audio.write_bytes(b'recording')

    def upload(batch, named=None):
        """What the upload route stored for this upload: the file, and the row that lists it."""
        details = {'sync_job_id': batch.binding.job_id, 'conversation_id': named}
        [path] = storage.archive_mobile_batch_raw_files(lane.uid, [str(audio)], details)
        lane.projector.store.ref('intakes', batch.binding.job_id).set(
            {
                'owner_id': lane.uid,
                'owner_key': privacy_owner_key(lane.uid),
                'content_id': batch.binding.content_id,
                'conversation_id': None,
                'segment_ids': list(batch.ids),
                'total_units': len(batch.ids),
                'raw_capture_paths': [path],
            }
        )
        return path

    def label(path):
        blob = bucket.get_blob(path)
        assert blob is None or blob.metadata['sync_job_id'].startswith('job-')
        return blob and (blob.metadata.get('conversation_id'), blob.metadata.get('conversation_ids'))

    def tombstone(cid):
        lane.user.collection('deleted_conversations').document(cid).set({'client_session_id': None})

    def delete(cid):
        tombstone(cid)
        conversation_purge.purge_conversation(
            lane.uid, cid, _Progress(), firestore_client=lane.client, delete_uri=lambda *_: None
        )
        storage.delete_conversation_audio_files(lane.uid, cid)
        lane.user.collection('conversations').document(cid).delete()

    def run_later():
        owed = [row.id for row in lane.client.collection(later.SESSION_AUDIO_COLLECTION).stream()]
        erase = go_session_audio.erase_saved_audio
        return {later.run(job, 0, erase=erase, firestore_client=lane.client) for job in owed}

    return SimpleNamespace(upload=upload, label=label, tombstone=tombstone, delete=delete, run_later=run_later)


def test_the_conversation_appears_after_the_upload_and_takes_its_file_when_deleted(lane, phone):  # noqa: F811
    batch = lane.seed(('a', 'b'))
    path = phone.upload(batch)
    lane.finish(batch, 0)
    assert lane.projector.project(batch.ids[0]) is None
    [row] = active_rows(lane)
    assert phone.label(path) == NONE  # The rest of the upload may still go somewhere else.
    lane.finish(batch, 1)
    assert lane.projector.project(batch.ids[1])['new_memories'] == [row['id']]
    assert phone.label(path) == (row['id'], f'["{row["id"]}"]')
    assert lane.projector.store.ref('intakes', batch.binding.job_id).get().to_dict()['originals_linked'] is True
    assert phone.run_later() == set()
    phone.delete(row['id'])
    assert phone.label(path) is None


def test_a_file_that_fed_two_conversations_goes_with_the_last_of_them(lane, phone):  # noqa: F811
    batch = multipart(lane, 2)
    path = phone.upload(batch)
    lane.projector.project(batch.ids[0])
    first, last = sorted(row['id'] for row in active_rows(lane))
    assert phone.label(path) == ('multiple', f'["{first}", "{last}"]')
    phone.delete(first)
    assert phone.label(path) == (last, f'["{last}"]')
    phone.delete(last)
    assert phone.label(path) is None


def test_a_conversation_deleted_before_it_appears_takes_the_file_in_a_later_pass(lane, phone):  # noqa: F811
    batch = lane.seed()
    path = phone.upload(batch)
    lane.finish(batch)
    phone.tombstone(batch.items[0].conversation_id)
    assert lane.projector.project(batch.ids[0])['reason_code'] == 'conversation_deleted'
    assert not active_rows(lane)
    assert phone.label(path) == (batch.items[0].conversation_id, f'["{batch.items[0].conversation_id}"]')
    assert phone.run_later() == {'erased'} and phone.label(path) is None


@pytest.mark.parametrize('placed', [True, False])
def test_a_purge_of_an_unfinished_upload_takes_its_file_in_a_later_pass(lane, phone, placed):  # noqa: F811
    batch = lane.seed(('a', 'b'))
    path = phone.upload(batch)
    if placed:
        lane.finish(batch, 0)
        assert lane.projector.project(batch.ids[0]) is None
    # Both parts were recorded within one conversation, and the purge takes the whole upload.
    phone.tombstone(batch.items[1].conversation_id)
    phone.delete(batch.items[0].conversation_id)
    phone.delete(batch.items[1].conversation_id)
    assert not lane.projector.store.ref('intakes', batch.binding.job_id).get().exists
    assert phone.run_later() == {'erased'} and phone.label(path) is None


@pytest.mark.parametrize('named', [False, True])
def test_a_purge_of_one_part_leaves_the_file_to_the_finish_of_the_rest(lane, phone, met, named):  # noqa: F811
    batch = lane.seed(('a', 'b'), capture_at=1180.0)  # Each part belongs to its own conversation.
    path = phone.upload(batch, batch.items[0].conversation_id if named else None)
    lane.finish(batch, 0)
    assert lane.projector.project(batch.ids[0]) is None
    [first] = active_rows(lane)
    phone.delete(first['id'])
    intake = lane.projector.store.ref('intakes', batch.binding.job_id).get().to_dict()
    assert intake['segment_ids'] == [batch.ids[1]] and intake['originals_also_used_by'] == {
        'units': 1,
        'conversations': [first['id']],
    }
    # Met by the erasure of the stored audio. The upload has not given the file up.
    assert phone.label(path) == ((first['id'], None) if named else NONE)
    assert met() == {'awaited' if named else 'unnamed': 1}
    lane.finish(batch, 1)
    lane.projector.project(batch.ids[1])
    [rest] = active_rows(lane)
    assert phone.label(path) == ('multiple', json.dumps(sorted([first['id'], rest['id']])))
    phone.run_later()  # The deleted one is found on the label, and only it is taken off.
    assert phone.label(path) == (rest['id'], f'["{rest["id"]}"]')
    phone.delete(rest['id'])
    assert phone.label(path) is None


def test_a_merge_while_a_part_still_waits_moves_the_file_although_the_finish_refuses(lane, phone, met):  # noqa: F811
    batch = lane.seed(('a', 'b'), capture_at=1180.0)  # Each part belongs to its own conversation.
    path = phone.upload(batch)
    lane.finish(batch, 0)
    assert lane.projector.project(batch.ids[0]) is None
    [first] = active_rows(lane)
    # What a finished merge leaves: its own job, no source row and no tombstone.
    source, merged = lane.user.collection('conversations').document(first['id']), f'{first["id"]}-merged'
    lane.client.collection(conversation_merge_jobs.COLLECTION).add(
        {
            'kind': conversation_merge_jobs.KIND,
            'uid': lane.uid,
            'conversation_ids': [first['id'], 'another-source'],
            'merge_target_id': merged,
            'status': 'completed',
        }
    )
    lane.user.collection('conversations').document(merged).set({**source.get().to_dict(), 'id': merged})
    source.delete()
    lane.finish(batch, 1)
    for _ in range(2):  # The refusal repeats, the label is written once.
        with pytest.raises(ProjectionBlocked, match='projected conversation deleted'):
            lane.projector.project(batch.ids[1])
    assert [row['id'] for row in active_rows(lane)] == [merged]  # The second part went there itself.
    assert phone.label(path) == (merged, json.dumps([merged])) and met() == {'linked': 1}
    phone.delete(merged)
    assert phone.label(path) is None


@pytest.fixture
def join_then_merge(lane, merge, monkeypatch):  # noqa: F811
    """The sync route joins a conversation into another one, and its owner merges that one by hand."""
    purge = functools.partial(
        batch_pipeline_purge.purge_batch_owner, namespaces=(lane.store.namespace,), delete_uri=lambda *_: None
    )
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', purge)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', lane.client)
    monkeypatch.setattr(raw_live_route_writes, 'delete_conversation_routes', lambda *_: None)
    conversations = lane.user.collection('conversations')

    def run(donor):
        row, past = conversations.document(donor).get().to_dict(), datetime(1965, 1, 1, tzinfo=timezone.utc)
        joined = {'sync_merged_from': [donor], 'status': 'merging', 'merge_job_id': 'job'}
        conversations.document('survivor').set({**row, 'id': 'survivor', **joined})
        conversations.document(donor).update({'deleted': True, 'discarded': True, 'sync_merged_into': 'survivor'})
        # Long ago, so that no waiting part of the upload goes there.
        times = dict.fromkeys(('started_at', 'finished_at', 'created_at'), past)
        conversations.document('merged').set({**row, 'id': 'merged', **times})
        lane.client.collection(conversation_merge_jobs.COLLECTION).document('job').set(
            {
                'kind': conversation_merge_jobs.KIND,
                'uid': lane.uid,
                'conversation_ids': ['survivor', 'another-source'],
                'merge_target_id': 'merged',
                'status': 'completed',
            }
        )
        merge.delete_merged_source(lane.uid, 'survivor', 'merged')

    return run


@pytest.mark.parametrize('waiting_part_too', [True, False])
def test_a_merge_that_removes_an_uploads_rows_leaves_its_file_to_the_merged_conversation(
    lane, phone, join_then_merge, waiting_part_too  # noqa: F811
):
    batch = lane.seed(('a', 'b'), capture_at=1180.0)  # Each part belongs to its own conversation.
    path = phone.upload(batch)
    lane.finish(batch, 0)
    assert lane.projector.project(batch.ids[0]) is None
    [donor] = active_rows(lane)
    if waiting_part_too:
        lane.projector.store.ref('jobs', batch.ids[1]).update({'conversation_id': donor['id']})
    join_then_merge(donor['id'])
    left = lane.projector.store.ref('intakes', batch.binding.job_id).get()
    if waiting_part_too:
        assert not left.exists  # Nothing else lists the file any more.
    else:
        assert left.to_dict()['segment_ids'] == [batch.ids[1]] and phone.label(path) == NONE
        lane.finish(batch, 1)
        lane.projector.project(batch.ids[1])
        [rest] = [row['id'] for row in active_rows(lane) if row['id'] != 'merged']
        phone.delete(rest)
    phone.run_later()
    assert 'merged' in json.loads(phone.label(path)[1])
    phone.delete('merged')
    phone.run_later()
    assert phone.label(path) is None


def test_a_purge_of_the_conversation_the_phone_named_links_where_the_speech_went(lane, phone, met):  # noqa: F811
    batch = lane.seed(('a', 'b'))
    path = phone.upload(batch)
    lane.projector.store.ref('intakes', batch.binding.job_id).update({'conversation_id': 'named'})
    lane.finish(batch, 0)
    assert lane.projector.project(batch.ids[0]) is None
    [row] = active_rows(lane)
    lane.projector.store.ref('results', batch.ids[1]).set({'projection_state': 'ready', 'projection': {}})
    phone.delete('named')
    assert not lane.projector.store.ref('intakes', batch.binding.job_id).get().exists
    assert phone.label(path) == (row['id'], f'["{row["id"]}"]') and met()['linked'] == 1


@pytest.mark.parametrize('waiting', [False, True])
def test_a_new_protection_level_links_the_file_before_it_removes_the_upload(lane, phone, waiting):  # noqa: F811
    """The conversations and their audio stay, and nothing lists the file any more."""
    batch = lane.seed(('a', 'b'), capture_at=1180.0)  # Each part belongs to its own conversation.
    path = phone.upload(batch, batch.items[0].conversation_id)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    if not waiting:
        placed = {'projection_state': 'ready', 'projection': {'conversation_id': 'second'}}
        lane.projector.store.ref('results', batch.ids[1]).set(placed)
    lane.user.collection('conversations').document('second').set({'id': 'second'})
    purge(lane, reason='data_protection')
    assert not lane.projector.store.ref('intakes', batch.binding.job_id).get().exists
    named = batch.items[0].conversation_id
    # Nobody can say where a waiting part would have gone, so nothing erases the file.
    assert phone.label(path) == ('multiple', '[]' if waiting else json.dumps(sorted([named, 'second'])))
    phone.delete(named)
    assert phone.label(path) == (('multiple', '[]') if waiting else ('second', '["second"]'))


def purge(lane, **scope):  # noqa: F811
    client, spaces = lane.client, (lane.store.namespace,)
    batch_pipeline_purge.purge_batch_owner(
        lane.uid, **scope, firestore_client=client, namespaces=spaces, delete_uri=lambda *_: None
    )


@pytest.fixture
def stops(monkeypatch):
    """Runs a purge that stops when it comes to ``table``."""
    read = batch_pipeline_purge.queries.owner_documents

    def run(table, *args, **scope):
        def fail(client, namespace, name, key, **page):
            if name == table:
                raise ServiceUnavailable('synthetic')
            return read(client, namespace, name, key, **page)

        with monkeypatch.context() as once:
            once.setattr(batch_pipeline_purge.queries, 'owner_documents', fail)
            with pytest.raises(ServiceUnavailable):
                purge(*args, **scope)

    return run


@pytest.fixture
def finished(lane, phone):  # noqa: F811
    """A server from before uploads were linked finished it. The file names one of its two conversations."""
    batch = lane.seed(('a', 'b'), capture_at=1180.0)  # Each part belongs to its own conversation.
    named = batch.items[0].conversation_id
    path = phone.upload(batch, named)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    owner = {'segment_id': batch.ids[1], 'owner_key': privacy_owner_key(lane.uid), 'projection_state': 'ready'}
    lane.projector.store.ref('results', batch.ids[1]).set({**owner, 'projection': {'conversation_id': 'second'}})
    lane.projector.store.ref('intakes', batch.binding.job_id).update(
        {'expires_at': datetime.now(timezone.utc), 'total_units': firestore.DELETE_FIELD}
    )
    lane.user.collection('conversations').document('second').set({'id': 'second'})
    return SimpleNamespace(batch=batch, named=named, path=path)


@pytest.mark.parametrize('table', ['jobs', 'results', 'artifacts', 'projections', 'shadow_jobs'])
@pytest.mark.parametrize('repeats', [True, False])
def test_a_new_protection_level_that_stops_halfway_keeps_who_needs_the_file(
    lane, phone, stops, finished, table, repeats  # noqa: F811
):
    stops(table, lane, reason='data_protection')
    if repeats:
        purge(lane, reason='data_protection')
    phone.delete(finished.named)
    assert phone.label(finished.path) == ('second', '["second"]')
    phone.delete('second')
    assert phone.label(finished.path) is None


@pytest.mark.parametrize('named', [True, False])
def test_a_purge_of_one_conversation_that_stops_halfway_keeps_the_file(
    lane, phone, stops, finished, named  # noqa: F811
):
    """The first part went on in the second conversation, and the purge erased that before it reached the upload."""
    first, last = (lane.projector.store.ref('results', unit) for unit in finished.batch.ids)
    went_on = [{'conversation_id': finished.named}, {'conversation_id': 'second'}]
    first.update({'projection': {'conversation_id': finished.named, 'size_rollover_outputs': went_on}})
    first.update({'projection_parts': firestore.DELETE_FIELD})
    last.update({'projection': {'conversation_id': finished.named}})
    intake = lane.projector.store.ref('intakes', finished.batch.binding.job_id)
    if named:
        intake.update({'conversation_id': finished.named})
    phone.tombstone(finished.named)
    stops('projections', lane, conversation_id=finished.named)
    purge(lane, conversation_id=finished.named)
    assert intake.get().exists is not named  # Only its own name still leads the second attempt to it.
    phone.delete(finished.named)
    assert phone.label(finished.path) == (('multiple', '[]') if named else (finished.named, None))


class Waits(_Progress):
    """``meanwhile`` happens once, where a real run waits for the account gate."""

    meanwhile = None

    @contextmanager
    def unit(self):
        happens, self.meanwhile = self.meanwhile, None
        if happens:
            happens()
        with super().unit() as authority:
            yield authority


@pytest.fixture
def two_parts(lane, phone):  # noqa: F811
    """The first part went to ``first`` and on in ``next``, the second one to ``last``."""

    def make(named=None):
        batch = lane.seed(('a', 'b'), capture_at=1180.0)
        path = phone.upload(batch, named)
        for unit, went_to in zip(batch.ids, (('first', 'next'), ('last',))):
            parts = {str(n): {'state': 'ready', 'conversation_id': cid} for n, cid in enumerate(went_to)}
            row = {'segment_id': unit, 'owner_key': privacy_owner_key(lane.uid), 'projection_state': 'ready'}
            lane.projector.store.ref('results', unit).set({**row, 'projection': parts['0'], 'projection_parts': parts})
        for cid in ('first', 'next', 'last'):
            lane.user.collection('conversations').document(cid).set({'id': cid})
        return batch, path

    return make


@pytest.mark.parametrize('named', [None, 'first'])
def test_two_deletions_that_meet_on_one_upload_keep_the_file_for_the_third_conversation(
    lane, phone, two_parts, named  # noqa: F811
):
    batch, path = two_parts(named)

    def run(cid, progress):
        conversation_purge.purge_conversation(
            lane.uid, cid, progress, firestore_client=lane.client, delete_uri=lambda *_: None
        )

    phone.tombstone('first'), phone.tombstone('last')
    last = Waits()
    last.meanwhile = lambda: run('first', Waits())
    with pytest.raises(conversation_purge.PurgeCheckpointed):
        run('last', last)  # It had seen both parts on the row.
    assert lane.projector.store.ref('intakes', batch.binding.job_id).get().exists and phone.label(path) is not None
    run('last', last)
    assert phone.label(path) == ('multiple', '["first", "last", "next"]')
    for cid in ('first', 'last'):
        phone.delete(cid)
    assert phone.label(path) == ('next', '["next"]')
    phone.delete('next')
    assert phone.label(path) is None


def test_a_deletion_that_resumes_after_another_one_stopped_halfway_keeps_the_file(
    lane, phone, stops, two_parts  # noqa: F811
):
    batch, path = two_parts()
    # Planned for ``planned``, so both purges take the first part.
    lane.projector.store.ref('jobs', batch.ids[0]).update({'conversation_id': 'planned'})
    phone.tombstone('first'), phone.tombstone('planned')
    resumed = Waits()
    resumed.meanwhile = lambda: stops('artifacts', lane, conversation_id='first')
    args, kwargs = (lane.uid, 'planned', resumed), {'firestore_client': lane.client, 'delete_uri': lambda *_: None}
    conversation_purge.purge_conversation(*args, **kwargs)
    upload_originals.link_finished(lane.projector.store, batch.binding, {'new_memories': ['last']})
    phone.delete('last')
    assert phone.label(path) == ('multiple', '[]')


class BetweenTables(_Progress):
    """``meanwhile`` happens once, after the pass over the upload rows and before the units go."""

    meanwhile = None

    def pending_segments(self, namespace, limit):
        happens, self.meanwhile = self.meanwhile, None
        if happens:
            happens()
        return super().pending_segments(namespace, limit)


def joined(lane, names):  # noqa: F811
    """A conversation, and an upload whose first speech joins it. Its next speech is too late for that."""
    old = lane.seed(('old',), capture_at=1000.0)
    lane.finish(old)
    lane.projector.project(old.ids[0])
    [existing] = active_rows(lane)
    batch = lane.seed(names, capture_at=1060.0, duration_seconds=160)
    lane.payload.update(
        audio_seconds=160,
        speech_seconds=2.0,
        speech_spans=[{'start': at, 'end': at + 1} for at in (0, 150)],
        words=[{'word': f'Synthetic {at}.', 'timestamp': [at, at + 1]} for at in (0, 150)],
        diarization={'turns': [{'start': 0, 'end': 160, 'speaker': 'SPEAKER_00'}]},
    )
    lane.finish(batch)
    return existing['id'], batch


@pytest.mark.parametrize('names', [('a',), ('a', 'b')])
def test_a_deletion_while_the_next_part_of_a_unit_waits_keeps_the_file(
    lane, phone, met, monkeypatch, names  # noqa: F811
):
    """The next part is placed in a new conversation after the purge has read where the unit's speech went."""
    existing, batch = joined(lane, names)
    path = phone.upload(batch)
    build, built = projection.build_incoming, []

    def stops_at_the_second(*args, **kwargs):
        built.append(1)
        if len(built) == 2:
            raise RuntimeError('between two parts')
        return build(*args, **kwargs)

    with monkeypatch.context() as once:
        once.setattr(projection, 'build_incoming', stops_at_the_second)
        with pytest.raises(RuntimeError, match='between two parts'):
            lane.projector.project(batch.ids[0])
    assert [row['id'] for row in active_rows(lane)] == [existing]
    if len(names) == 2:
        # It belongs to another conversation, so the row stays with a note of the first unit.
        lane.projector.store.ref('jobs', batch.ids[1]).update({'conversation_id': 'last'})
    progress = BetweenTables()
    progress.meanwhile = lambda: lane.projector.project(batch.ids[0])
    phone.tombstone(existing)
    conversation_purge.purge_conversation(
        lane.uid, existing, progress, firestore_client=lane.client, delete_uri=lambda *_: None
    )
    [new] = [row['id'] for row in active_rows(lane) if row['id'] != existing]
    if len(names) == 2:
        note = lane.projector.store.ref('intakes', batch.binding.job_id).get().to_dict()
        assert note['originals_also_used_by'] is None and note['total_units'] == 2
        lane.user.collection('conversations').document('last').set({'id': 'last'})
        lane.finish(batch, 1)
        lane.projector.store.ref('results', batch.ids[1]).update(
            {'projection_state': 'ready', 'projection': {'state': 'ready', 'conversation_id': 'last'}}
        )
        upload_originals.link_finished(lane.projector.store, batch.binding, {'new_memories': ['last']})
        phone.delete('last')
    phone.delete(existing)
    phone.run_later()
    assert phone.label(path) == ('multiple', '[]') and met()['lost'] == 1
    assert new in {row['id'] for row in active_rows(lane)}


def test_a_deletion_of_only_an_earlier_choice_keeps_the_file_of_a_waiting_unit(lane, phone):  # noqa: F811
    """The purge takes the unit for it, and the projector still places it."""
    batch = lane.seed(capture_at=1060.0)
    path = phone.upload(batch)
    lane.finish(batch)
    choice = {'source_segment_id': 's', 'started_at': 1.0, 'prior_dependencies': ['earlier'], 'log_slot': {}}
    lane.projector.store.ref('jobs', batch.ids[0]).update({'source_alias_fallback': choice})
    phone.tombstone('earlier')
    progress = BetweenTables()
    progress.meanwhile = lambda: lane.projector.project(batch.ids[0])
    conversation_purge.purge_conversation(
        lane.uid, 'earlier', progress, firestore_client=lane.client, delete_uri=lambda *_: None
    )
    phone.delete('earlier')
    phone.run_later()
    assert active_rows(lane) and phone.label(path) == ('multiple', '[]')


def test_a_unit_that_is_placed_after_an_inline_purge_has_read_it_keeps_its_file(lane, phone):  # noqa: F811
    batch = lane.seed(('a', 'b'), capture_at=1060.0)
    path = phone.upload(batch)
    lane.finish(batch, 0)
    first, last = (lane.projector.store.ref('jobs', unit) for unit in batch.ids)
    for job in (first, last):
        job.update({'conversation_id': 'earlier'})
    phone.tombstone('earlier')
    audio = first.get().get('audio_uri')
    choice = {'source_segment_id': 's', 'started_at': 1.0, 'prior_dependencies': ['earlier'], 'log_slot': {}}

    def meanwhile(_uid, uri):
        if uri == audio and not active_rows(lane):
            first.update({'conversation_id': None, 'source_alias_fallback': choice})
            lane.projector.project(batch.ids[0])

    batch_pipeline_purge.purge_batch_owner(
        lane.uid,
        conversation_id='earlier',
        firestore_client=lane.client,
        namespaces=(lane.store.namespace,),
        delete_uri=meanwhile,
    )
    phone.delete('earlier')
    phone.run_later()
    [new] = active_rows(lane)
    assert phone.label(path) == (new['id'], f'["{new["id"]}"]')


def test_the_end_of_an_account_links_nothing(lane, phone):  # noqa: F811
    batch = lane.seed()
    path = phone.upload(batch)
    purge(lane)
    assert phone.label(path) == NONE


@pytest.mark.parametrize('marked', [True, False])
def test_a_shared_file_stays_with_the_conversation_its_other_one_was_merged_into(lane, phone, marked):  # noqa: F811
    batch = multipart(lane, 2)
    path = phone.upload(batch)
    lane.projector.project(batch.ids[0])
    first, last = sorted(row['id'] for row in active_rows(lane))
    conversations = lane.user.collection('conversations')
    conversations.document('merged').set({**conversations.document(first).get().to_dict(), 'id': 'merged'})
    if marked:
        lane.user.collection('deleted_conversations').document(first).set({'sync_merged_into': 'merged'})
    else:
        lane.client.collection(conversation_merge_jobs.COLLECTION).add(
            {
                'kind': conversation_merge_jobs.KIND,
                'uid': lane.uid,
                'conversation_ids': [first, 'another-source'],
                'merge_target_id': 'merged',
                'status': 'completed',
            }
        )
    conversations.document(first).delete()
    phone.delete(last)
    assert phone.label(path) == ('merged', '["merged"]')
    phone.delete('merged')
    assert phone.label(path) is None


def test_a_rolled_back_merge_returns_the_file_of_an_upload_that_finished_into_it(lane, phone, merge):  # noqa: F811
    batch = lane.seed()
    path = phone.upload(batch)
    lane.finish(batch)
    lane.projector.project(batch.ids[0])
    [target] = active_rows(lane)
    lane.user.collection('conversations').document(target['id']).update(
        {'external_data': {'merge_metadata': {'source_conversation_ids': ['one', 'two']}}}
    )
    assert merge.cleanup_failed_merge_target(lane.uid, target['id'])
    assert not active_rows(lane) and phone.label(path) == ('multiple', '["one", "two"]')


@pytest.mark.parametrize('answer', ['refused', 'lost'])
def test_a_link_that_fails_is_repeated_and_the_upload_finishes_once(lane, phone, monkeypatch, answer):  # noqa: F811
    batch = lane.seed()
    path = phone.upload(batch)
    lane.finish(batch)
    real = LocalBlob.patch

    def patch(blob, **kwargs):
        if answer == 'lost':
            real(blob, **kwargs)
        raise ServiceUnavailable('storage unavailable')

    monkeypatch.setattr(LocalBlob, 'patch', patch)
    with pytest.raises(ProjectionBlocked, match='not linked yet'):
        lane.projector.project(batch.ids[0])
    unit = lane.projector.store.ref('results', batch.ids[0]).get().to_dict()
    assert unit['projection_state'] == 'ready' and 'result' in unit  # Nothing was retired.
    monkeypatch.setattr(LocalBlob, 'patch', real)
    lane.projector.project(batch.ids[0])
    [row] = active_rows(lane)
    assert phone.label(path) == (row['id'], f'["{row["id"]}"]')
    assert row['sync_content_revision'] == 1 and len(lane.tasks) == 1
    unit = lane.projector.store.ref('results', batch.ids[0]).get().to_dict()
    assert unit['projection_state'] == 'completed'
