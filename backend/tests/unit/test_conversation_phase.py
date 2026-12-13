"""Legacy contradictory shapes, deterministic precedence, and malformed field inventory."""

from copy import deepcopy
from datetime import datetime, timezone
import random

import pytest

from utils.conversations.phase import ConversationPhase as C
from utils.conversations.phase import derive_conversation_phase

BATCH = {'status': 'completed', 'record_lane_owner': 'batch_live_v1', 'finalization_status': 'queued'}
SUMMARY = {'status': 'completed', 'summary_output_present': True}
MINIMUM = {'structured': {'title_provenance': 'server_minimum'}, 'summary_blocked_reason': 'content_below_floor'}


@pytest.mark.parametrize(
    'row,expected',
    [
        ({}, C.CAPTURING),
        ({'status': 'unknown'}, C.CAPTURING),
        (BATCH, C.CAPTURING),  # Nov 3 completed + queued + no transcript + unsealed.
        ({**BATCH, 'record_audio_closed': True}, C.SEALED),
        (
            {
                **BATCH,
                'record_audio_closed': True,
                'transcript_segments': [{'text': 'provisional'}],
                'summary_output_present': True,
            },
            C.SEALED,
        ),
        ({**BATCH, 'record_audio_closed': True, 'record_upload_sessions': {'producer': True}}, C.CAPTURING),
        ({**BATCH, 'record_audio_closed': True, 'record_audio_partial': True}, C.CAPTURING),
        ({'record_lane_owner': 'batch_live_v1'}, C.CAPTURING),  # Owner, no job.
        ({**BATCH, 'record_audio_closed': True, 'processing_admitted_at': 100}, C.SEALED),
        ({**BATCH, 'status': 'processing'}, C.PROCESSING),
        ({**BATCH, 'record_projection_revision': 1}, C.TRANSCRIBED),
        ({**BATCH, 'record_projection_revision': 1, 'summary_output_present': True}, C.SETTLED),
        ({**SUMMARY, 'discarded': True, 'episode_id': 'ep'}, C.DISCARDED),
        ({**SUMMARY, 'finalization_status': 'dead_letter'}, C.DEAD_LETTER),
        ({**SUMMARY, 'finalization_status': 'dead_letter', 'discarded': True}, C.DISCARDED),
        ({**SUMMARY, 'sync_merged_into': 'survivor', 'discarded': True}, C.MERGED),
        ({'deleted': True, 'discarded': True, 'status': 'failed'}, C.MERGED),
        ({'status': 'failed', 'finalization_status': 'dead_letter'}, C.DEAD_LETTER),
        ({'record_upload_failed': True, 'record_audio_closed': True}, C.FAILED),
        ({'status': 'completed', **MINIMUM}, C.SETTLED),
        ({'status': 'completed', **MINIMUM, 'episode_id': 'ep'}, C.COMPLETE),
        (
            {
                'status': 'completed',
                'structured': {'title_provenance': 'server_minimum'},
                'relevance_decision': {'verdict': 'keep', 'decided_by': 'rule', 'reason': 'content_below_floor'},
            },
            C.SETTLED,
        ),
        ({'status': 'completed', 'structured': {'title_provenance': 'server_minimum'}}, C.CAPTURING),
        (
            {'status': 'completed', 'relevance_decision': {'verdict': 'discard', 'decided_by': 'rule'}},
            C.DISCARDED,
        ),
        ({**SUMMARY, 'relevance_decision': {'verdict': 'discard'}, 'sync_relevance_user_kept': True}, C.SETTLED),
        ({**SUMMARY, 'discarded': True, 'sync_relevance_user_kept': True}, C.DISCARDED),
        ({'status': 'processing', 'transcript_segments': [{'text': 'accepted text'}]}, C.TRANSCRIBED),
        ({'status': 'processing', 'transcript_segments': [{'text': '   '}]}, C.PROCESSING),
        ({'finalization_status': 'blocked_byok'}, C.PROCESSING),
        ({'status': 'completed', 'processing_state': 'local_pending'}, C.SETTLED),
        ({'status': 'completed', 'summary_blocked_reason': 'local_only', 'episode_id': 'ep'}, C.COMPLETE),
        ({'status': 'completed', 'structured': {'overview': 'Summary'}}, C.SETTLED),
        ({'structured': {'sections': [{'body_markdown': 'Notes'}]}}, C.SETTLED),
        ({**SUMMARY, 'episode_id': 'ep'}, C.COMPLETE),
        ({'phase': 'settled'}, C.CAPTURING),  # Independent of future dual-write field.
    ],
)
def test_contradictions(row, expected):
    before = deepcopy(row)
    assert derive_conversation_phase(row) == expected
    assert row == before


# Stored field inventory; every value is also tried in the wrong field, including
# unhashable maps/lists, malformed nested sections/segments, and legacy timestamps.
FIELDS = '''status finalization_status finalization_job_id finalization_revision record_lane_owner
record_audio_closed record_upload_sessions record_upload_failed record_audio_partial record_projection_revision
server_batch_audio_start server_batch_audio_end server_batch_audio_received server_batch_audio_closed
discarded relevance_decision sync_relevance sync_relevance_user_kept structured transcript_segments
summary_first_pending_at summary_due_at summary_completed_at summary_title_provenance summary_output_present
summary_blocked_reason summary_discard_receipted episode_id deleted is_deleted sync_merged_into
processing_state deferred client_processing starred photos has_photos user_title folder_user_set
started_at finished_at processing_admitted_at closed_at composed_at composed_fingerprint
closing_conversation_id wrap_up_requested_at recorded_merged_into summary_needs_regeneration'''.split()
VALUES = [
    None,
    True,
    False,
    0,
    -1,
    1.5,
    '',
    'completed',
    'processing',
    'queued',
    'dead_letter',
    'failed',
    'batch_live_v1',
    'live',
    'closed',
    {},
    [],
    {'verdict': 'discard'},
    ['bad'],
    {'overview': 'notes', 'sections': [None, {'body_markdown': 3}]},
    [{'text': 'hello'}, None, {'text': []}],
    datetime(2026, 11, 3, tzinfo=timezone.utc),
]


@pytest.mark.parametrize('seed', range(10))
def test_random_inventory_is_total_and_deterministic(seed):
    rng = random.Random(seed)
    for _ in range(300):
        row = {key: rng.choice(VALUES) for key in rng.sample(FIELDS, rng.randrange(len(FIELDS) + 1))}
        first = derive_conversation_phase(row)
        assert isinstance(first, C)
        assert derive_conversation_phase(row) == first
