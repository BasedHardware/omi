"""A silent unit of a partial record settles without changing text, also when the conversation is full."""

from copy import deepcopy
from dataclasses import asdict, replace

import pytest

from database import conversations
from tests.unit.test_batch_pipeline_hold_recovery import (  # noqa: F401 (real_projection is a fixture)
    AUTOMATIC_DISCARDS,
    _automatically_discarded,
    _projected_segments,
    real_projection,
)
from utils.conversations.silent_redrive import is_silent_redrive
from utils.conversations.v3.policy import awaiting_batch_transcript
from utils.sync import assignment

TEXT = {'id': 'earlier', 'text': 'Synthetic speech.', 'start': 1, 'end': 3, 'speaker_id': 0, 'is_user': False}
SEALED_BATCH = {'recording': True, 'record_lane_owner': 'batch_sync_v1', 'status': 'completed'}


@pytest.fixture
def silent(real_projection):  # noqa: F811
    lane = real_projection
    partial = replace(lane.binding, partial_record=True, native_record=True)
    lane.client.rows[(lane.namespace + '_jobs', 'unit')]['projection_binding'] = asdict(partial)
    for table in ('jobs', 'results'):
        lane.client.rows[(lane.namespace + '_' + table, 'unit')]['result'] = {'outcome': 'silence'}
    lane.client.rows[lane.target_key] = {
        **deepcopy(lane.target),
        'transcript_segments': [deepcopy(TEXT)],
        'record_projection_revision': 1,
    }
    return lane


def result(lane):
    return lane.client.rows[(lane.namespace + '_results', 'unit')]


def owner_conversations(lane):
    return {key: deepcopy(row) for key, row in lane.client.rows.items() if key[:3] == lane.target_key[:3]}


def fill(monkeypatch, lane, proof):
    """Full by the estimate, or proven full by a refused commit."""
    if proof == 'estimate':
        monkeypatch.setattr(assignment, 'SYNC_CONVERSATION_BYTE_BUDGET', 0)
        return
    run = conversations.run_sync_assignment
    monkeypatch.setattr(
        conversations,
        'run_sync_assignment',
        lambda client, assign, full_ids, **options: run(client, assign, full_ids | {'target'}, **options),
    )


def test_silent_partial_unit_keeps_text_in_its_own_stretch(silent):
    silent.assign()
    assert result(silent)['projection']['state'] == 'persisted'
    assert [segment['text'] for segment in _projected_segments(silent)] == [TEXT['text']]


def test_silent_partial_unit_leaves_a_finished_conversation_alone(silent):
    """A new revision would redo the notes, or drop the ones that are being written for the current one."""
    silent.client.rows[silent.target_key].update(
        structured={'title': 'Synthetic title', 'overview': 'Synthetic.', 'action_items': [{'description': 'Do it'}]},
        summary_completed_at=5,
        sync_content_revision=4,
    )
    before = owner_conversations(silent)
    silent.assign()
    receipt = result(silent)['projection']
    assert receipt['state'] == 'persisted' and receipt['conversation_id'] == 'target'
    assert receipt['enrichment_required'] is False
    assert owner_conversations(silent) == before


@pytest.mark.parametrize('missing', ['transcript_segments', 'record_projection_revision'])
def test_silent_partial_unit_still_records_itself_before_the_transcript_landed(silent, missing):
    row = silent.client.rows[silent.target_key]
    row[missing] = [] if missing == 'transcript_segments' else 0
    before = row.get('record_projection_revision')
    silent.assign()
    assert silent.client.rows[silent.target_key]['record_projection_revision'] == before + 1
    assert result(silent)['projection']['enrichment_required'] is True


def test_spoken_partial_unit_beside_a_full_conversation_gets_its_own(silent, monkeypatch):
    fill(monkeypatch, silent, 'refused_commit')
    for table in ('jobs', 'results'):
        silent.client.rows[(silent.namespace + '_' + table, 'unit')]['result'] = {
            'outcome': 'success',
            'result_uri': 'gs://synthetic/result',
        }
    silent.client.rows[silent.target_key]['transcript_segments'][0].update(start=8, end=9.5)
    before = owner_conversations(silent)
    silent.assign()
    after = owner_conversations(silent)
    receipt = result(silent)['projection']
    assert receipt['state'] == 'persisted' and receipt['enrichment_required'] is True
    (created,) = set(after) - set(before)
    assert receipt['conversation_id'] == created[-1] and receipt['incoming_segment_count'] == 1
    assert after[silent.target_key]['transcript_segments'] == before[silent.target_key]['transcript_segments']


@pytest.mark.parametrize('full', [False, True])
@pytest.mark.parametrize('revision', [None, 4])
def test_silent_repair_of_a_repeated_unit_leaves_no_mark(silent, monkeypatch, full, revision):
    if full:
        fill(monkeypatch, silent, 'estimate')
    row = silent.client.rows[silent.target_key]
    row.pop('sync_content_revision', None)
    if revision:
        row['sync_content_revision'] = revision
    silent.client.rows[(silent.namespace + '_jobs', 'unit')]['speech_redrive'] = {'silent': True, 'state': 'completed'}
    before = owner_conversations(silent)
    silent.assign()
    assert result(silent)['projection']['state'] == 'persisted'
    assert owner_conversations(silent) == before


@pytest.mark.parametrize('second_full', [False, True])
@pytest.mark.parametrize('proof', ['estimate', 'refused_commit'])
def test_silent_partial_unit_settles_beside_full_conversations(silent, monkeypatch, proof, second_full):
    fill(monkeypatch, silent, proof)
    if second_full:
        second = {**deepcopy(silent.client.rows[silent.target_key]), 'id': 'second', 'sync_content_revision': 1}
        silent.client.rows[(*silent.target_key[:3], 'second')] = second
    before = owner_conversations(silent)
    silent.assign()
    receipt = result(silent)['projection']
    assert receipt['state'] == 'persisted' and receipt['conversation_id'] == 'target'
    assert receipt['enrichment_required'] is False
    assert not silent.client.rows[(silent.namespace + '_jobs', 'unit')].get('recovery_state')
    assert owner_conversations(silent) == before
    settled = deepcopy(result(silent))
    silent.assign()  # receipt replay
    assert result(silent) == settled and owner_conversations(silent) == before


def test_silent_partial_unit_keeps_an_automatic_discard_of_a_full_conversation(silent, monkeypatch):
    fill(monkeypatch, silent, 'estimate')
    silent.client.rows[silent.target_key] = {
        **_automatically_discarded(silent, AUTOMATIC_DISCARDS[0]),
        'record_projection_revision': 1,
    }
    before = owner_conversations(silent)
    silent.assign()
    assert result(silent)['projection']['state'] == 'persisted'
    assert owner_conversations(silent) == before


def test_first_silent_unit_of_a_full_conversation_writes_only_its_receipt(silent, monkeypatch):
    fill(monkeypatch, silent, 'estimate')
    row = silent.client.rows[silent.target_key]
    del row['record_projection_revision']
    row.update(transcript_segments=[], **SEALED_BATCH)
    assert awaiting_batch_transcript(row)
    before = deepcopy(row)
    silent.assign()
    after = silent.client.rows[silent.target_key]
    assert not awaiting_batch_transcript(after)
    receipt = {
        key: after[key] for key in ('record_projection_revision', 'record_landed_units', 'record_transcription_empty')
    }
    assert after == {**before, **receipt}
    assert receipt['record_projection_revision'] == receipt['record_transcription_empty']['projection_revision'] == 1


def test_a_refused_commit_leaves_even_the_first_receipt_out(silent, monkeypatch):
    fill(monkeypatch, silent, 'refused_commit')
    del silent.client.rows[silent.target_key]['record_projection_revision']
    before = owner_conversations(silent)
    silent.assign()
    assert result(silent)['projection']['state'] == 'persisted'
    assert owner_conversations(silent) == before


@pytest.mark.parametrize('full', [False, True])
def test_silent_partial_unit_never_brings_a_deleted_conversation_back(silent, monkeypatch, full):
    if full:
        fill(monkeypatch, silent, 'estimate')
    del silent.client.rows[silent.target_key]
    silent.client.rows[('users', silent.binding.owner_id, 'deleted_conversations', 'target')] = {'deleted': True}
    silent.assign()
    assert not owner_conversations(silent)
    receipt = result(silent)['projection']
    assert (receipt['disposition'], receipt['privacy_reason']) == ('superseded', 'conversation_deleted')


@pytest.mark.parametrize('full', [False, True])
def test_silent_partial_unit_leaves_a_merged_conversation_and_its_survivor_alone(silent, monkeypatch, full):
    if full:
        fill(monkeypatch, silent, 'estimate')
    survivor = {**deepcopy(silent.client.rows[silent.target_key]), 'id': 'survivor'}
    silent.client.rows[(*silent.target_key[:3], 'survivor')] = survivor
    silent.client.rows[silent.target_key].update(deleted=True, sync_merged_into='survivor')
    before = owner_conversations(silent)
    silent.assign()
    assert owner_conversations(silent) == before
    assert result(silent)['projection_state'] == 'quarantine_held'  # as for every retired target


def test_silent_unit_of_a_complete_record_still_replaces_provisional_text(silent):
    silent.client.rows[(silent.namespace + '_jobs', 'unit')]['projection_binding']['partial_record'] = False
    silent.assign()
    assert not _projected_segments(silent)


@pytest.mark.parametrize('decision', AUTOMATIC_DISCARDS)
def test_silent_repair_of_a_complete_recording_keeps_its_mark_on_an_automatic_discard(
    real_projection, decision
):  # noqa: F811
    """The row gets a new revision here, so the enrichment must still see that the repair was silent."""
    lane = real_projection
    lane.client.rows[lane.target_key] = _automatically_discarded(lane, decision)
    for table in ('jobs', 'results'):
        lane.client.rows[(lane.namespace + '_' + table, 'unit')]['result'] = {'outcome': 'silence'}
    lane.client.rows[(lane.namespace + '_jobs', 'unit')]['speech_redrive'] = {'silent': True, 'state': 'completed'}
    lane.assign()
    row = lane.client.rows[lane.target_key]
    assert row['sync_content_revision'] == 1 and is_silent_redrive(row)
