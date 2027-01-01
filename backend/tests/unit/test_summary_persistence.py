"""The actual lifecycle writer emits only after its transaction commits."""

from unittest.mock import Mock
from datetime import datetime, timedelta, timezone

import pytest
from google.api_core.exceptions import InvalidArgument
from database import conversations as db
from models.playback_spans import pack_audio_file
from utils.conversations import lifecycle
from utils.conversations import summary_delivery as delivery
from utils.conversations.v3 import policy
from tests.unit.test_conversation_persistence_transaction_expiry import _FakeFirestoreClient, EXPIRED_MESSAGE
from tests.unit.test_process_conversation_free_tier_branch import (
    pc,  # noqa: F401 - real process_conversation with isolated external dependencies
    _existing_desktop,
    _spy_managed_effects,
    _drive_reprocess,
)


@pytest.fixture
def writer(monkeypatch):
    old = {
        'id': 'c',
        'status': 'completed',
        'data_protection_level': 'standard',
        'summary_first_pending_at': 100,
        'summary_due_at': 220,
        'summary_title_provenance': 'server_minimum',
        'sync_content_revision': 3,
    }
    client = _FakeFirestoreClient(old)
    monkeypatch.setattr(db, 'db', client)
    monkeypatch.setattr(db, 'invalidate_people_stats_cache', lambda _: None)
    monkeypatch.setattr(db, '_sync_conversation_search_index', lambda *_: None)
    monkeypatch.setattr(db, '_delete_conversation_search_index', lambda *_: None)
    return client


def payload(overview='Synthetic real summary'):
    return {
        'id': 'c',
        'status': 'completed',
        'sync_content_revision': 3,
        'data_protection_level': 'standard',
        'structured': {'title': 'Title', 'overview': overview},
    }


@pytest.mark.parametrize('stale_marker', [False, True])
def test_processor_cannot_complete_an_end_record_before_the_builder_attaches_speech(writer, stale_marker):
    writer.document.update(
        status='processing',
        v3_derived=True,
        transcript_segments=[],
        **{policy.END_RECORD: True},
    )
    notes = payload()

    assert not db.persist_processing_result_with_lifecycle('u', notes)
    assert writer.document['status'] == 'processing'
    assert writer.commits == [None]

    # Older rows may already hold speech but still carry the End marker.
    writer.document.update(
        sync_content_revision=4,
        transcript_segments=[{'text': 'Stored speech'}],
        **{policy.END_RECORD: stale_marker},
    )
    assert not db.persist_processing_result_with_lifecycle('u', notes)
    if stale_marker:
        assert not db.persist_processing_result_with_lifecycle(
            'u', {**notes, 'sync_content_revision': 4, 'transcript_segments': []}
        )
    assert db.persist_processing_result_with_lifecycle('u', {**notes, 'sync_content_revision': 4})
    assert writer.commits[-1]['status'] == 'completed'
    assert writer.commits[-1]['structured']['overview'] == notes['structured']['overview']
    if stale_marker:
        assert writer.commits[-1][policy.END_RECORD] is False


def test_terminal_receipt_after_fenced_commit_and_expired_transaction_retry(writer, monkeypatch):
    client = writer
    client.commit_errors = [InvalidArgument(EXPIRED_MESSAGE)]
    receipts = []

    def emit(receipt):
        assert len(client.commits) == 1
        assert client.commits[0]['summary_completed_at']
        receipts.append(receipt)

    monkeypatch.setattr(delivery, 'emit', emit)
    assert db.persist_processing_result_with_lifecycle('u', payload())
    # One expired real transaction, one retry, and the ledger's own noted and
    # done stages in one ledger write.
    assert len(client.commits) == 1 and len(client.ledger_commits) == 1 and len(receipts) == 1
    assert client.ledger_commits[0]['stage'] == 'done' and client.ledger_commits[0]['home_ready_at']
    assert receipts[0]['reason'] == 'summary' and receipts[0]['present']


@pytest.mark.parametrize('record_owner', ['batch_live_v1', 'batch_sync_v1'])
def test_summary_commit_preserves_record_lane_owner(writer, monkeypatch, record_owner):
    monkeypatch.setattr(db.terminal_settled, 'serving', lambda _uid: True)
    writer.document['record_lane_owner'] = record_owner
    assert db.persist_processing_result_with_lifecycle('u', {**payload(), 'record_lane_owner': 'legacy_final_pass_v1'})
    assert 'record_lane_owner' not in writer.commits[0]
    assert writer.document['record_lane_owner'] == record_owner
    assert writer.commits[0]['summary_completed_at']


@pytest.mark.parametrize(
    'stored,value,expected',
    [
        ({}, False, None),
        ({}, True, True),
        ({'uses_custom_stt': True}, False, False),
    ],
)
def test_summary_commit_preserves_sparse_stt_authority(writer, monkeypatch, stored, value, expected):
    monkeypatch.setattr(db.terminal_settled, 'serving', lambda _uid: True)
    writer.document.update(stored)
    assert db.persist_processing_result_with_lifecycle('u', {**payload(), 'uses_custom_stt': value})
    written = writer.commits[0]
    assert ('uses_custom_stt' in written) == (expected is not None)
    assert written.get('uses_custom_stt') is expected
    assert written['summary_completed_at']


@pytest.mark.parametrize(
    'owner_items', [[{'description': 'Owner revision', 'completed': True}], []], ids=['edit', 'delete']
)
def test_repair_notes_keep_the_latest_embedded_owner_items(writer, owner_items):
    writer.document.update(
        {
            'v3_rederive_live_run': 'repair',
            db.ACTION_ITEMS_EDIT_REVISION: 'edit',
            'structured': {'action_items': owner_items},
        }
    )
    notes = payload()
    notes['structured']['action_items'] = [{'description': 'Generated', 'completed': False}]

    assert db.persist_processing_result_with_lifecycle('u', notes)

    assert writer.commits[0]['structured']['action_items'] == owner_items
    assert writer.commits[0]['structured']['overview'] == notes['structured']['overview']


@pytest.mark.parametrize(
    'created,marked', [(True, True), (False, True), (True, False)], ids=['confirmed', 'cleared', 'legacy-confirmed']
)
def test_repair_notes_keep_the_latest_calendar_confirmation(writer, created, marked):
    start = datetime(2026, 11, 20, tzinfo=timezone.utc)
    owner_events = [{'title': 'Original event', 'start': start, 'created': created}]
    writer.document.update(v3_rederive_live_run='repair', structured={'events': owner_events})
    if marked:
        writer.document[db.EVENTS_EDIT_REVISION] = 'edit'
    notes = payload()
    notes['structured']['events'] = [{'title': 'Generated event', 'start': start, 'created': False}]

    assert db.persist_processing_result_with_lifecycle('u', notes)

    assert writer.commits[0]['structured']['events'] == owner_events
    assert writer.commits[0]['structured']['overview'] == notes['structured']['overview']


@pytest.mark.parametrize('reads, expected', [('false', None), ('true', 'visible')])
def test_summary_ledger_survives_recording_read_switch(writer, monkeypatch, reads, expected):
    monkeypatch.setenv('GO_RECORDING_STATE_READS', reads)
    monkeypatch.setenv('PIPELINE_LEDGER', 'true')
    writer.document['go_recording_state'] = 'words_saved'
    assert db.persist_processing_result_with_lifecycle('u', payload())
    assert len(writer.commits) == 1
    assert writer.commits[0].get('go_recording_state') == expected
    assert [entry['stage'] for entry in writer.ledger_commits] == ['done']


@pytest.mark.parametrize('sections_only', [False, True])
def test_long_notes_use_the_lifecycle_summary_ledger_writer(writer, sections_only):
    notes = payload()
    # Scaled notes change the body, not the persistence authority or receipt contract.
    notes['transcript_segments'] = [{'start': 0, 'end': 3600, 'text': 'Launch planning. ' * 1500}]
    body = 'The team agreed to validate the launch before sending invitations. ' * 100
    notes['structured'] = {
        'title': 'Launch planning',
        'overview': '' if sections_only else body,
        'sections': [{'title': 'Launch decisions', 'body_markdown': body}] if sections_only else [],
    }
    assert lifecycle.persist_processed_conversation('u', notes)
    assert len(writer.commits) == 1 and len(writer.ledger_commits) == 1
    assert writer.ledger_commits[0]['stage'] == 'done'
    assert writer.ledger_commits[0]['home_ready_at'] >= writer.commits[0]['summary_completed_at']


def test_record_owner_does_not_bypass_summary_processing_fence(writer):
    writer.document.update(record_lane_owner='batch_live_v1', summary_processing_owner='winner')
    token = delivery.PROCESS_CONTEXT.set({'owner': 'loser', 'claimed': True})
    try:
        assert not db.persist_processing_result_with_lifecycle('u', payload())
        assert all(value is None for value in writer.commits)
        assert writer.document['record_lane_owner'] == 'batch_live_v1'
    finally:
        delivery.PROCESS_CONTEXT.reset(token)


def test_empty_model_result_cannot_commit_or_emit(writer, monkeypatch):
    emit = Mock()
    monkeypatch.setattr(delivery, 'emit', emit)
    token = delivery.PROCESS_CONTEXT.set({'owner': 'worker', 'claimed': False})
    try:
        with pytest.raises(delivery.SummaryOutputUnavailable):
            db.persist_processing_result_with_lifecycle('u', payload(''))
    finally:
        delivery.PROCESS_CONTEXT.reset(token)
    assert not writer.commits
    emit.assert_not_called()


def test_empty_model_result_from_a_finalization_owned_row_keeps_the_job_retryable(writer, monkeypatch):
    """The finalizer's job is the only repair owner: the raise must survive so it retries."""
    writer.document['finalization_job_id'] = 'job-1'
    emit = Mock()
    monkeypatch.setattr(delivery, 'emit', emit)
    with pytest.raises(delivery.SummaryOutputUnavailable):
        db.persist_processing_result_with_lifecycle('u', payload(''))
    assert not writer.commits
    emit.assert_not_called()


def test_empty_model_result_from_a_request_path_commits_with_debt(writer, monkeypatch):
    """from-segments and finalize have no consumer to catch the fence: commit, keep the debt."""
    emit = Mock()
    monkeypatch.setattr(delivery, 'emit', emit)
    assert db.persist_processing_result_with_lifecycle('u', payload(''))
    assert len(writer.commits) == 1
    written = writer.commits[0]
    assert written['summary_due_at'] == 220
    assert not written.get('summary_completed_at')
    assert not written.get('summary_output_present')
    emit.assert_called_once()
    assert emit.call_args[0][0]['reason'] == 'empty_output'


def test_from_segments_import_with_an_empty_merge_returns_a_recorded_outcome(writer, monkeypatch):
    """The import request must not 500 on a merge result that carries no summary."""
    emit = Mock()
    monkeypatch.setattr(delivery, 'emit', emit)
    assert lifecycle.persist_processed_conversation('u', payload(''))
    assert len(writer.commits) == 1
    assert writer.commits[0]['summary_due_at'] == 220
    assert not writer.commits[0].get('summary_completed_at')
    assert emit.call_args[0][0]['reason'] == 'empty_output'


def test_empty_model_result_without_open_obligation_commits(writer, monkeypatch):
    emit = Mock()
    monkeypatch.setattr(delivery, 'emit', emit)
    for marker in ('summary_title_provenance', 'summary_first_pending_at', 'summary_due_at'):
        writer.document.pop(marker, None)
    assert db.persist_processing_result_with_lifecycle('u', payload(''))
    emit.assert_called_once_with(None)


def test_empty_model_result_after_exhausted_empty_budget_commits(writer, monkeypatch):
    emit = Mock()
    monkeypatch.setattr(delivery, 'emit', emit)
    writer.document['summary_blocked_reason'] = 'empty_output_exhausted'
    writer.document['summary_due_at'] = None
    assert db.persist_processing_result_with_lifecycle('u', payload(''))
    emit.assert_called_once_with(None)


def test_stale_generation_and_failed_commit_emit_nothing(writer, monkeypatch):
    emit = Mock()
    monkeypatch.setattr(delivery, 'emit', emit)
    assert not db.persist_processing_result_with_lifecycle('u', {**payload(), 'sync_content_revision': 2})
    emit.assert_not_called()
    writer.commit_errors = [RuntimeError('synthetic commit failure')]
    with pytest.raises(RuntimeError):
        db.persist_processing_result_with_lifecycle('u', payload())
    emit.assert_not_called()


@pytest.mark.parametrize('record_owner', ['batch_live_v1', 'batch_sync_v1'])
def test_manual_edit_after_repair_admission_fences_write(writer, monkeypatch, record_owner):
    writer.document.update(user_title='Manually authored title', record_lane_owner=record_owner)
    token = delivery.REPAIR_CONTEXT.set({'summary_expected_revision': 3})
    try:
        assert not db.persist_processing_result_with_lifecycle('u', payload())
        assert all(value is None for value in writer.commits)
    finally:
        delivery.REPAIR_CONTEXT.reset(token)


def test_same_owners_lease_expires_during_long_process_conversation_but_summary_commits(writer, pc, monkeypatch):
    from models.structured import Structured

    # This lease test exercises funded processing, independently of cap admission.
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda uid, lane=None: False)
    _spy_managed_effects(monkeypatch, pc)
    conversation = _existing_desktop('c')
    conversation.sync_content_revision = 3
    clock = [100.0]
    monkeypatch.setattr(delivery, 'time', type('Clock', (), {'time': staticmethod(lambda: clock[0])}))
    writer.document.update(summary_processing_owner='same-owner', summary_processing_lease_until=220)
    context = {'owner': 'same-owner', 'claimed': True, 'lease_until': 220}

    def slow_notes(*_args, **_kwargs):
        clock[0] = 221  # Simulated model latency exceeds the original lease.
        assert writer.document['summary_processing_lease_until'] < clock[0]
        return Structured(title='Synthetic title', overview='Synthetic long-request summary'), False

    monkeypatch.setattr(pc, '_get_structured', slow_notes)
    monkeypatch.setattr(
        pc.lifecycle_service, 'persist_processed_conversation', db.persist_processing_result_with_lifecycle
    )
    token = delivery.PROCESS_CONTEXT.set(context)
    try:
        result = _drive_reprocess(pc, conversation, uid='u')
    finally:
        delivery.PROCESS_CONTEXT.reset(token)
    assert result.structured.overview == 'Synthetic long-request summary'
    assert len(writer.commits) == 1
    assert writer.commits[0]['structured']['overview'] == result.structured.overview
    assert writer.commits[0]['summary_completed_at'] == 221


def test_reprocess_preserves_visible_title_and_refreshes_body(writer):
    writer.document['structured'] = {'title': 'Pilot budget', 'overview': 'Earlier notes'}
    notes = payload('Approval is due Friday.')
    notes['structured']['title'] = 'Launch and approval'
    assert db.persist_processing_result_with_lifecycle('u', notes)
    assert writer.commits[0]['structured']['title'] == 'Pilot budget'
    assert writer.commits[0]['structured']['overview'] == 'Approval is due Friday.'


def test_unsafe_title_repair_records_reason_and_filters_body(writer):
    writer.document['structured'] = {'title': 'Missing transcript', 'overview': 'Old notes'}
    notes = payload('The pilot budget is $8,000. Transcript is missing.')
    notes['structured']['title'] = 'Pilot budget'
    assert db.persist_processing_result_with_lifecycle('u', notes)
    written = writer.commits[0]
    assert written['structured']['title'] == 'Pilot budget'
    assert written['structured']['overview'] == 'The pilot budget is $8,000.'
    assert written['title_change_reason'] == 'invalid_title_repaired'
    assert written['title_changed_at']


def test_user_title_remains_authoritative_even_if_it_mentions_mechanics(writer):
    writer.document.update(user_title='Missing transcript', structured={'title': 'Earlier generated title'})
    assert db.persist_processing_result_with_lifecycle('u', payload())
    assert writer.commits[0]['structured']['title'] == 'Missing transcript'


def test_preserved_title_checkpoints_and_home_projection_match_the_committed_output(writer):
    from datetime import datetime, timedelta, timezone
    from models.structured import Structured
    from utils.conversations.llm_input_dedupe import NOTES_OUTPUT_HASH, output_fingerprint
    from utils.home_feed.projection import DISPLAY, reveal_display

    writer.document.update(structured={'title': 'Pilot budget'}, started_at=datetime.now(timezone.utc))
    notes = payload('Approval is due Friday.')
    notes['structured']['title'] = 'Rephrased pilot budget'
    notes[NOTES_OUTPUT_HASH] = output_fingerprint(Structured.model_validate(notes['structured']))
    assert db.persist_processing_result_with_lifecycle('u', notes)
    written = writer.commits[0]
    assert written[NOTES_OUTPUT_HASH] == output_fingerprint(Structured.model_validate(written['structured']))
    assert reveal_display('u', written[DISPLAY])['title'] == 'Pilot budget'


@pytest.mark.parametrize('marked', [False, True])
def test_first_real_summary_replaces_provisional_preview_and_home_agrees(writer, marked):
    from utils.home_feed.projection import DISPLAY, reveal_display

    preview = 'We should review the pilot budget before Friday'
    writer.document.update(
        structured={
            'title': ' '.join(preview.split()[:8]),
            **({'title_provenance': 'server_minimum'} if marked else {}),
        },
        transcript_segments=[{'text': preview, 'start': 0, 'end': 5}],
        started_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
    )
    notes = payload('Approval is due Friday.')
    notes['structured']['title'] = 'Pilot budget approval'
    assert db.persist_processing_result_with_lifecycle('u', notes)
    written = writer.commits[0]
    assert written['structured']['title'] == 'Pilot budget approval'
    assert reveal_display('u', written[DISPLAY])['title'] == 'Pilot budget approval'
    # A subsequent automatic refresh must retain the first actual headline.
    writer.document.update(written)
    notes['structured']['title'] = 'New wording of the pilot budget'
    assert db.persist_processing_result_with_lifecycle('u', notes)
    assert writer.commits[-1]['structured']['title'] == 'Pilot budget approval'


def test_actual_summary_matching_preview_prefix_still_keeps_its_title(writer):
    speech = 'We should review the pilot budget before Friday'
    title = ' '.join(speech.split()[:8])
    writer.document.update(
        structured={'title': title, 'overview': 'Approval is due Friday.'},
        transcript_segments=[{'text': speech}],
    )
    assert db.persist_processing_result_with_lifecycle('u', payload('Updated supported notes'))
    assert writer.commits[0]['structured']['title'] == title


@pytest.mark.parametrize('units,expected', [(120, 'Pilot budget'), (200, 'Launch decision')])
def test_title_material_boundary_and_reason_use_saved_basis(writer, units, expected):
    writer.document.update(structured={'title': 'Pilot budget', 'overview': 'Earlier notes'}, title_content_units=100)
    notes = payload('The launch was approved.')
    notes.update(content_word_units=units)
    notes['structured']['title'] = 'Launch decision'
    assert db.persist_processing_result_with_lifecycle('u', notes)
    written = writer.commits[0]
    assert written['structured']['title'] == expected
    assert written['title_content_units'] == (100 if units == 120 else 200)
    if units == 200:
        assert written['title_change_reason'] == 'material_content_growth'
        assert written['title_changed_at']


@pytest.mark.parametrize(
    'override,changes',
    [
        ({}, True),
        ({'starred': True}, False),
        ({'v3_notes_written': True}, False),
        ({'v3_rewrites': 1}, False),
        ({'tile_state': 'done'}, False),
        ({'title_locked': False}, False),
        ({'v3_derived': False}, False),
    ],
)
def test_first_notes_correction_survives_stability_and_home_projection(writer, override, changes):
    from utils.home_feed.projection import DISPLAY, reveal_display

    writer.document.update(
        structured={'title': 'Airport shuttle'},
        v3_derived=True,
        title_locked=True,
        tile_state='writing',
        started_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
    )
    writer.document.update(override)
    notes = payload('The garden needs watering.')
    notes.update(content_word_units=180)
    notes['structured']['title'] = 'Garden irrigation'
    db._quality_processing_notes('u', notes, writer.document)
    expected = 'Garden irrigation' if changes else 'Airport shuttle'
    assert notes['structured']['title'] == expected
    assert reveal_display('u', notes[DISPLAY])['title'] == expected
    assert (notes.get('title_change_reason') == 'first_notes_correction') is changes


@pytest.mark.parametrize(
    'title,override,changes',
    [
        ('Brief Japanese exchange', {'v3_rewrites': 1, 'v3_notes_written': True}, True),
        ('Brief Japanese exchange', {'v3_rewrites': 1, 'v3_notes_written': True, 'language': 'ja'}, False),
        ('Garden visit', {'v3_title_repeats': True}, True),
        ('Garden visit', {}, False),
    ],
)
def test_language_and_repeat_corrections_survive_stability(writer, title, override, changes):
    existing = {
        **writer.document,
        'structured': {'title': title},
        'v3_derived': True,
        'title_locked': True,
        'tile_state': 'writing',
        'language': 'en',
        'started_at': datetime(2026, 10, 1, tzinfo=timezone.utc),
        **override,
    }
    notes = payload('The garden needs watering.')
    notes.update(content_word_units=180)
    notes['structured']['title'] = 'Garden watering'
    db._quality_processing_notes('u', notes, existing)
    assert notes['structured']['title'] == ('Garden watering' if changes else title)


def test_manual_title_wins_even_after_material_growth(writer):
    writer.document.update(user_title='My title', structured={'title': 'My title'}, title_content_units=100)
    notes = payload('The launch was approved.')
    notes.update(content_word_units=200)
    notes['structured']['title'] = 'Launch decision'
    assert db.persist_processing_result_with_lifecycle('u', notes)
    assert writer.commits[0]['structured']['title'] == 'My title'


@pytest.mark.parametrize(
    'state,expected',
    [
        ({}, True),
        ({'backfilled': True}, False),
        ({'v3_rewrites': 1}, False),
        ({'summary_output_present': True}, True),  # The builder's outline has an overview.
        ({'v3_first_summary_stored': True}, False),
        ({'summary_completed_at': 100}, False),
        ({'v3_notes_written': True}, False),
    ],
)
def test_v3_first_summary_observation_uses_only_the_committed_write(writer, monkeypatch, state, expected):
    from config.conversations_v3 import SPEECH_LANDED_FIELD
    from utils.conversations.v3 import metrics

    end = datetime.now(timezone.utc) - timedelta(hours=2)
    landing = datetime.now(timezone.utc) - timedelta(seconds=15)
    writer.document.update({'v3_derived': True, 'finished_at': end, SPEECH_LANDED_FIELD: landing, **state})
    writer.commit_errors = [InvalidArgument(EXPIRED_MESSAGE)]
    samples = []

    def observe(seconds):
        # Record the commit count instead of asserting here: safe_metric swallows a failed assert.
        samples.append((seconds, len(writer.commits)))

    monkeypatch.setattr(metrics.SERVER_TO_SUMMARY.labels('auto'), 'observe', observe)
    assert db.persist_processing_result_with_lifecycle('u', payload())
    if expected:
        assert len(samples) == 1 and 15 <= samples[0][0] < 30
        assert samples[0][1] == 1, 'observed before the write committed'
        writer.document.update(writer.commits[0])
        assert db.persist_processing_result_with_lifecycle('u', payload())
        assert len(samples) == 1
    else:
        assert not samples


def test_stale_v3_summary_write_has_no_latency_sample(writer, monkeypatch):
    from utils.conversations.v3 import metrics

    writer.document['v3_derived'] = True
    observe = Mock()
    monkeypatch.setattr(metrics, 'observe_server_to_summary', observe)
    assert not db.persist_processing_result_with_lifecycle('u', {**payload(), 'sync_content_revision': 2})
    observe.assert_not_called()


def test_an_existing_outline_is_not_measured_when_processing_returns_empty_notes(writer, monkeypatch):
    from utils.conversations.v3 import metrics

    writer.document.update(v3_derived=True, summary_output_present=True, structured={'overview': 'Outline'})
    observe = Mock()
    monkeypatch.setattr(metrics, 'observe_server_to_summary', observe)
    assert db.persist_processing_result_with_lifecycle('u', payload(overview=''))
    observe.assert_not_called()
    assert not writer.commits[0].get(metrics.FIRST_SUMMARY_STORED_FIELD)


def test_summary_headroom_excludes_unowned_plain_audio(writer, monkeypatch):
    plain = {'chunk_timestamps': [1.0], 'chunk_spans': [{'start': 1.0, 'end': 2.0}]}
    stored = [pack_audio_file(plain)]
    writer.document['audio_files'] = stored
    measured = []

    def measure(tx, ref, uid, current, patch):
        measured.append({**current, **patch}['audio_files'])

    monkeypatch.setattr(db.conversation_headroom, 'make_space', measure)
    assert db.persist_processing_result_with_lifecycle('u', {**payload(), 'audio_files': [plain]})
    assert measured == [stored]
    assert writer.document['audio_files'] == stored
