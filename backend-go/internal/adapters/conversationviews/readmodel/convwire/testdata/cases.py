"""Synthetic served rows for convwire's oracle. Every value here is made up."""

import copy
import datetime as dt

from google.api_core.datetime_helpers import DatetimeWithNanoseconds

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
T0_US = dt.datetime(2026, 3, 4, 5, 6, 7, 123456, tzinfo=UTC)
T0_NS = DatetimeWithNanoseconds(2026, 3, 4, 5, 6, 7, nanosecond=987654321, tzinfo=UTC)
T0_IST = dt.datetime(2026, 3, 4, 10, 36, 7, 5000, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
T0_WEST = dt.datetime(2026, 3, 4, 0, 6, 7, tzinfo=dt.timezone(dt.timedelta(hours=-5)))
SHA = 'a' * 64


def base(**overrides):
    row = {
        'id': 'conv-synthetic-1',
        'created_at': T0,
        'started_at': T0,
        'finished_at': T0_US,
        'structured': {'title': 'Synthetic title', 'overview': 'Synthetic overview', 'emoji': '🙂', 'category': 'work'},
    }
    row.update(overrides)
    return row


def without(row, *keys):
    row = copy.deepcopy(row)
    for key in keys:
        row.pop(key, None)
    return row


def seg(**overrides):
    segment = {'text': 'hello there', 'is_user': False, 'start': 0.0, 'end': 1.5}
    segment.update(overrides)
    return segment


def struct(**overrides):
    value = {'title': 'T', 'overview': 'O'}
    value.update(overrides)
    return value


CLIENT_PROCESSING = {
    'schema_version': 1,
    'transcript_sha256': SHA,
    'structure': {
        'title': '  Local title  ',
        'overview': ' local overview ',
        'emoji': '',
        'category': 'travel',
        'sections': [{'heading': ' H ', 'body_markdown': ' body '}],
        'events': [{'title': 'Flight', 'start': '2026-03-05T09:00:00+01:00', 'duration': 90}],
    },
    'action_items': [{'description': ' pack ', 'completed': True}],
    'provenance': {'model_id': 'm', 'runtime': 'r', 'device_class': 'd', 'generated_at': T0},
}

RECEIPT = {
    'speakers': {
        '1': {'rejection': {'kind': 'not_a_person'}, 'generation': 2},
        '2': {'rejection': {'kind': 'not_me'}, 'generation': 1},
        '3': {'rejection': {'kind': 'not_a_person'}, 'generation': 1},
        'x': {'rejection': {'kind': 'not_a_person'}},
    },
    'segments': {
        's1': {'speaker_id': 3, 'generation': 5},
        's2': {'speaker_id': 4, 'rejection': {'kind': 'not_a_person'}, 'generation': 0},
        's3': {'speaker_id': 5, 'segment_only': True, 'rejection': {'kind': 'not_a_person'}},
    },
}

LEDGER_EVIDENCE = {
    'version': 1,
    'capability': 'source_position',
    'coverage': 'incomplete',
    'proof': 'committed_transcript_v1',
    'lifetime': {'complete': True},
    'conflicts': 0,
}

FULL = base(
    updated_at=T0_NS,
    sync_content_revision=7,
    sync_relevance='keep',
    capture_timezone='Europe/Berlin',
    capture_time_trust='untrusted',
    recorded_start=T0,
    recorded_end=T0_US,
    arrival_at=T0_IST,
    clock='device',
    episode_id='ep-1',
    recording=True,
    kind='conversation',
    home_hidden=False,
    home_hidden_reason='none',
    outline_kind='meeting',
    tile_state='done',
    title_locked=True,
    recording_pieces=[{'recording_id': 'r1', 'audio_file_id': 'a1', 'start': 0, 'end': 12.5}],
    manual_end=False,
    v3_manual_cut_at=T0,
    summary_covers_through=T0,
    v3_pending=True,
    v3_quiet_repair=True,
    v3_derived=True,
    v3_recording_ids=['r1', 'r2'],
    v3_process_pending=False,
    v3_rewrites=2,
    v3_title_repeats=True,
    batch_ambient_clock={"start": 1.5},
    backfilled=False,
    processing_tier='historical',
    summary_on_open=True,
    source='omi',
    language='en',
    uses_custom_stt=True,
    record_lane_owner='python',
    record_audio_partial={'reason': 'tail_lagging', 'generation': 3},
    processing_state='local_pending',
    summary_retryable=True,
    home_step='ready',
    transcription_wait='overdue',
    transcription_admission='processing',
    transcript_segments=[
        seg(id='s-1', speaker='SPEAKER_02', is_user=True, translations=[{'lang': 'de', 'text': 'hallo'}]),
        seg(speaker_id=4, person_id='p1', speaker_match_source='voiceprint', start=1.5, end=3),
    ],
    transcript_segments_compressed=False,
    geolocation={
        'google_place_id': 'g1',
        'latitude': 52.52,
        'longitude': 13.405,
        'address': 'Somewhere 1',
        'location_type': 'cafe',
        'captured_at': T0,
        'capture_source': 'current_position',
        'accuracy': 12,
        'altitude': -3.25,
    },
    photos=[
        {
            'id': 'ph1',
            'base64': 'aGk=',
            'storage_id': ' opaque-1 ',
            'content_type': ' IMAGE/PNG ',
            'description': 'a desk',
            'created_at': T0,
            'discarded': False,
        }
    ],
    audio_files=[
        {
            'id': 'af1',
            'uid': 'user-synthetic',
            'conversation_id': 'conv-synthetic-1',
            'chunk_timestamps': [1772600767, 1772600767.5],
            'started_at': T0,
            'duration': 30,
            'chunk_spans': [{'start': 1772600767, 'end': 1772600797.25}],
            'playback_start': 0.5,
        }
    ],
    conversation_audio={
        'audio_files_fingerprint': 'fp',
        'duration': 30,
        'captured_duration': 29.5,
        'spans': [{'file_id': 'af1', 'wall_offset': 0, 'artifact_offset': 0, 'len': 29.5}],
        'built_at': T0,
    },
    private_cloud_sync_enabled=True,
    audio_timeline={'version': 2},
    capture_evidence={'capability': 'source_position', 'coverage': 'mapped'},
    speaker_resolution={
        'status': 'resolved',
        'participant_speaker_ids': [0, 2],
        'input_membership_sha256': 'h',
        'owner_profile_compared': True,
    },
    screenshot_sharing_enabled=False,
    apps_results=[{'app_id': 'app1', 'content': 'result'}, {'app_id': None, 'content': 'x'}],
    suggested_summarization_apps=['app2'],
    plugins_results=[{'plugin_id': 'stale', 'content': 'replaced by apps_results'}],
    user_corrections=[{'from': 'a', 'to': 'b', 'at': T0}],
    user_overview='mine',
    user_title='hidden',
    external_data={'k': 1, 'f': 2.5, 'nested': {'when': T0, 'list': [1, 'a', None, True]}},
    app_id='app1',
    capture_group={
        'id': 'g',
        'primary_id': 'conv-synthetic-1',
        'members': [{'id': 'conv-synthetic-1', 'source': 'omi', 'started_at': T0}],
    },
    content_kind='conversation',
    discarded=False,
    imported=True,
    visibility='shared',
    starred=True,
    processing_conversation_id='pc1',
    status='completed',
    is_locked=False,
    lock_reason='history',
    idle_backlog={'reason': 'x'},
    deferred=False,
    processing_deferred=False,
    data_protection_level='standard',
    folder_id='f1',
    is_call=True,
    call_platform='zoom',
    calendar_event_id='ce1',
    geolocation_scope='owner',
    other_participants_location='remote',
    call_id='CA1',
    calendar_event={
        'event_id': 'e1',
        'title': 'Standup',
        'attendees': ['A'],
        'attendee_emails': ['a@example.invalid'],
        'start_time': T0,
        'end_time': T0_US,
        'html_link': 'https://calendar.example.invalid/e1',
    },
    client_device_id='dev1',
    client_platform='ios',
    finalization_engine='go',
    finalization_owner_epoch=3,
    meeting_treatment_eligible=True,
    meeting_treatment_reason='long',
    meeting_duration_s=1800,
    meeting_dedup_speech_s=1234.5,
    title_content_units=3.5,
    notes_llm_input_hash='h1',
    owner_recognition_diagnostics={'live': [{'reason': 'enqueued', 'generation': 1}]},
    speaker_match_scores=[{'stage': 'bogus'}],
)


EVERY_FIELD = base(
    notes_quality_filter_input_hash='q',
    notes_llm_output_hash='o',
    l1_llm_input_hash='l',
    record_audio_partial={'reason': 'tail_lost_or_unproven', 'generation': 2, 'applied_generation': 1},
    capture_evidence={
        'capability': 'stable_artifact',
        'coverage': 'unknown',
        'origin': 'live',
        'reason': 'legacy',
        'capture_root': 'root',
        'channel': 'mono',
        'clock_epoch': 'e1',
        'source_start': 0,
        'source_end': 48000,
        'runs': [{'start': 0, 'end': 10}],
        'receipts': [{'id': 'r'}],
        'conflicts': 0,
        'proof': 'p',
        'lifetime': {'complete': False},
    },
    capture_group={
        'id': 'g',
        'primary_id': 'p',
        'revision': 3,
        'members': [{'id': 'm', 'started_at': '2026-03-04T05:06:07Z', 'finished_at': T0_US}],
    },
    conversation_audio={
        'audio_files_fingerprint': 'fp',
        'duration': 1.5,
        'captured_duration': 1,
        'content_type': 'audio/ogg',
    },
    photos=[{'base64': '', 'created_at': T0, 'data_protection_level': 'enhanced'}],
    speaker_resolution={'status': 'unavailable', 'version': 2},
    audio_files=[
        {
            'recording_id': 'rec',
            'recording_file_id': 'rf',
            'id': 'af',
            'source_fingerprint': 'sf',
            'uid': 'u',
            'conversation_id': 'conv-synthetic-1',
            'chunk_timestamps': [],
            'provider': 'local',
            'duration': 0,
        }
    ],
    client_processing={
        **CLIENT_PROCESSING,
        'structure': {
            'title': 'x',
            'events': [{'title': 'e', 'description': ' about ', 'start': T0_IST, 'duration': 1440}],
        },
    },
    structured=struct(
        salience='highlight',
        sections=[{'heading': 'h', 'body_markdown': 'b', 'source_segment_ids': ['s-1', 's-2']}],
        events=[{'title': 'e', 'description': 'd', 'start': T0}],
        participants=[
            {
                'name': 'P',
                'email': 'p@example.invalid',
                'organization': 'Org',
                'role': 'lead',
                'alias': 'Pat',
                'evidence': 'said hi',
                'source': 'transcript',
            }
        ],
        action_items=[
            {
                'description': 'd',
                'completed_at': T0,
                'owner_name': 'Pat',
                'context': 'why',
                'due_certainty': 'tentative',
                'concrete_deliverable': True,
                'candidate_action': 'update',
                'target_task_id': 't1',
                'due': {'kind': 'none', 'expression': 'someday', 'year_basis': 'spoken'},
                'reminder_origin': {
                    'policy_revision': 'explicit-reminders-v1',
                    'input_revision': 'i',
                    'speaker_evidence_revision': 's',
                    'source_at': '2026-03-04T05:06:07+01:00',
                    'extracted_at': T0,
                    'review_reason': 'owner_unresolved',
                },
            }
        ],
        note_claims=[
            {
                'target': '/title',
                'text': 'T',
                'evidence_ids': ['speech:s-1'],
                'provenance': 'said',
                'evidence_sources': [
                    {
                        'id': 'speech:s-1',
                        'source_kind': 'speech',
                        'time': '00:01',
                        'actor': 'Pat',
                        'diarization_key': 'spk1',
                        'source_ref': 's-1',
                    }
                ],
            }
        ],
    ),
)

CASES = [
    # --- shapes
    {'name': 'minimal-row', 'rows': [base()]},
    {'name': 'full-row', 'rows': [FULL]},
    {'name': 'every-nested-field', 'rows': [EVERY_FIELD]},
    {'name': 'list-empty', 'kind': 'list', 'rows': []},
    {'name': 'list-three-rows', 'kind': 'list', 'rows': [base(), FULL, base(id='conv-2', starred=True)]},
    {'name': 'list-one-bad-row-fails-page', 'kind': 'list', 'rows': [base(), base(discarded=None)]},
    # --- the compact list (X-Omi-Home-List-Transcript: 1 with OMI_INDEXED_LIST_READS_ENABLED on)
    {'name': 'compact-list-empty', 'kind': 'compact-list', 'rows': []},
    {
        'name': 'compact-list-unloaded-loaded-locked',
        'kind': 'compact-list',
        'rows': [
            base(),
            base(id='conv-2', transcript_segments=[]),
            base(id='conv-3', transcript_segments=[seg()], transcript_segments_compressed=False),
            base(id='conv-4', is_locked=True),
            base(id='conv-5', transcript_segments_compressed=True, status='in_progress'),
            base(id='conv-6', is_locked=False, transcript_segments_compressed=None),
        ],
    },
    {'name': 'compact-list-null-segments', 'kind': 'compact-list', 'rows': [base(transcript_segments=None)]},
    {
        'name': 'compact-list-python-float-repr',
        'kind': 'compact-list',
        'rows': [
            base(
                transcript_segments=[
                    seg(start=0.00001, end=0.0001),
                    seg(start=0.000015, end=1e16),
                    seg(start=12.5, end=9999999999999998.0),
                    seg(start=0.0, end=123456789.125),
                ],
                meeting_duration_s=-1.5e-07,
                meeting_dedup_speech_s=2.5e20,
            )
        ],
    },
    {'name': 'compact-list-nan', 'kind': 'compact-list', 'rows': [base(meeting_duration_s=float('nan'))]},
    {'name': 'compact-list-one-bad-row-fails-page', 'kind': 'compact-list', 'rows': [base(), base(discarded=None)]},
    # --- required, absent and null
    {'name': 'missing-id', 'rows': [without(base(), 'id')]},
    {'name': 'missing-created-at', 'rows': [without(base(), 'created_at')]},
    {'name': 'missing-started-at', 'rows': [without(base(), 'started_at')]},
    {'name': 'null-started-finished', 'rows': [base(started_at=None, finished_at=None)]},
    {'name': 'missing-structured', 'rows': [without(base(), 'structured')]},
    {'name': 'null-created-at', 'rows': [base(created_at=None)]},
    {
        'name': 'optionals-null',
        'rows': [
            base(
                source=None,
                status=None,
                transcript_segments_compressed=None,
                geolocation=None,
                language=None,
                capture_group=None,
                excluded_speakers=None,
                speaker_resolution=None,
                calendar_event=None,
                record_audio_partial=None,
                recording_pieces=None,
                external_data=None,
            )
        ],
    },
    {'name': 'non-optional-bool-null', 'rows': [base(starred=None)]},
    {'name': 'non-optional-list-null', 'rows': [base(transcript_segments=None)]},
    {'name': 'popped-when-none', 'rows': [base(live_summary=None, home_step=None, processing_tier=None)]},
    {'name': 'processing-deferred-absent', 'rows': [without(base(), 'processing_deferred')]},
    {'name': 'processing-deferred-false-set', 'rows': [base(processing_deferred=False)]},
    {'name': 'processing-deferred-true', 'rows': [base(processing_deferred=True)]},
    # --- datetimes
    {'name': 'datetime-nanoseconds-truncate', 'rows': [base(created_at=T0_NS, updated_at=T0_NS)]},
    {'name': 'datetime-offset-aware', 'rows': [base(started_at=T0_IST, finished_at=T0_WEST)]},
    {
        'name': 'datetime-strings',
        'rows': [
            base(
                started_at='2026-03-04T05:06:07Z',
                finished_at='2026-03-04T05:06:07.5+00:00',
                updated_at='2026-03-04T05:06:07.123456789-07:00',
                recorded_start='2026-03-04 05:06:07',
                recorded_end='2026-03-04T05:06:07',
                arrival_at='2026-03-04T05:06Z',
            )
        ],
    },
    {
        'name': 'datetime-string-lowercase-and-compact-offset',
        'rows': [base(arrival_at='2026-03-04t05:06:07z', recorded_start='2026-03-04T05:06:07.000001+0530')],
    },
    {'name': 'datetime-string-hour-offset', 'rows': [base(arrival_at='2026-03-04T05:06:07+05')]},
    {'name': 'datetime-string-leap-day', 'rows': [base(arrival_at='2028-02-29T00:00:00Z', recorded_start='2026-02-29T00:00:00Z')]},
    {'name': 'datetime-string-naive-fraction', 'rows': [base(arrival_at='2026-03-04T05:06:07.25')]},
    {'name': 'datetime-string-bad', 'rows': [base(arrival_at='not a time')]},
    {'name': 'datetime-string-empty', 'rows': [base(arrival_at='')]},
    {'name': 'datetime-string-leading-space', 'rows': [base(arrival_at=' 2026-03-04T05:06:07Z')]},
    {'name': 'datetime-int-unix', 'rows': [base(arrival_at=1772600767)]},
    {'name': 'datetime-date-only-string', 'rows': [base(arrival_at='2026-03-04')]},
    # --- numbers
    {
        'name': 'float-formats',
        'rows': [
            base(
                meeting_duration_s=1e-05,
                meeting_dedup_speech_s=1e16,
                external_data={'a': 0.1, 'b': 1e15, 'c': 2.5e-7, 'd': -0.0, 'e': 1.5e300, 'f': 100.0, 'g': 5e-324},
            )
        ],
    },
    {'name': 'float-from-int', 'rows': [base(meeting_duration_s=1800)]},
    {'name': 'float-nan-allowed', 'rows': [base(meeting_duration_s=float('nan'), meeting_dedup_speech_s=float('inf'))]},
    {
        'name': 'float-nan-forbidden',
        'rows': [base(geolocation={'latitude': 1.0, 'longitude': 2.0, 'accuracy': float('nan')})],
    },
    {'name': 'float-nan-in-any', 'rows': [base(external_data={'x': float('nan')})]},
    {'name': 'int-from-integral-float', 'rows': [base(sync_content_revision=3.0)]},
    {'name': 'int-from-fractional-float', 'rows': [base(sync_content_revision=3.5)]},
    {'name': 'int-from-bool', 'rows': [base(sync_content_revision=True)]},
    {'name': 'float-from-bool', 'rows': [base(meeting_duration_s=False)]},
    {'name': 'bool-from-int', 'rows': [base(starred=1, discarded=0)]},
    {'name': 'bool-from-int-two', 'rows': [base(starred=2)]},
    {'name': 'bool-from-float', 'rows': [base(starred=1.0)]},
    {'name': 'int-from-string', 'rows': [base(sync_content_revision='5')]},
    {'name': 'bool-from-string', 'rows': [base(starred='true')]},
    {'name': 'str-from-int', 'rows': [base(language=5)]},
    {'name': 'str-from-bytes', 'rows': [base(language=b'en', structured=struct(title=b'bytes title'))]},
    {'name': 'str-from-bad-bytes', 'rows': [base(language=b'\xff')]},
    {'name': 'bytes-in-any', 'rows': [base(external_data={'raw': b'abc'})]},
    {'name': 'bad-bytes-in-any', 'rows': [base(external_data={'raw': b'\xff\xfe'})]},
    {'name': 'geolocation-out-of-range', 'rows': [base(geolocation={'latitude': 91, 'longitude': 0})]},
    {'name': 'geolocation-nan-latitude', 'rows': [base(geolocation={'latitude': float('nan'), 'longitude': 0})]},
    {'name': 'geolocation-int-coordinates', 'rows': [base(geolocation={'latitude': 10, 'longitude': -20})]},
    {
        'name': 'recording-piece-negative',
        'rows': [base(recording_pieces=[{'recording_id': 'r', 'audio_file_id': 'a', 'start': -1, 'end': 1}])],
    },
    {'name': 'capture-timezone-too-long', 'rows': [base(capture_timezone='x' * 129)]},
    {'name': 'capture-timezone-at-limit', 'rows': [base(capture_timezone='é' * 128)]},
    # --- enums and literals
    {'name': 'enum-values', 'rows': [base(source='desktop', status='processing', visibility='public')]},
    {'name': 'enum-bad-source', 'rows': [base(source='mars')]},
    {'name': 'literal-bad-kind', 'rows': [base(kind='podcast')]},
    {'name': 'literal-int-version', 'rows': [base(record_audio_partial={'version': 1, 'reason': 'budget_limit'})]},
    {'name': 'literal-int-version-float', 'rows': [base(record_audio_partial={'version': 1.0, 'reason': 'budget_limit'})]},
    {'name': 'literal-int-version-bad', 'rows': [base(record_audio_partial={'version': 2, 'reason': 'budget_limit'})]},
    {'name': 'category-invalid-defaults-other', 'rows': [base(structured=struct(category='astrology'))]},
    {'name': 'category-null-defaults-other', 'rows': [base(structured=struct(category=None))]},
    # --- unknown keys
    {'name': 'unknown-top-level-keys', 'rows': [base(mystery=1, home_list_transcript_evidence={'x': 1})]},
    {'name': 'unknown-nested-keys', 'rows': [base(structured=struct(mystery=True), audio_timeline={'version': 1, 'x': 2})]},
    {
        'name': 'forbid-extra-client-processing',
        'rows': [base(client_processing={**CLIENT_PROCESSING, 'extra': 1})],
    },
    # --- capture coverage
    {'name': 'capture-coverage-mapped', 'rows': [base(capture_evidence={'capability': 'unknown', 'coverage': 'mapped'})]},
    {
        'name': 'capture-coverage-incomplete',
        'rows': [base(capture_evidence={'capability': 'source_position', 'coverage': 'incomplete'})],
    },
    {'name': 'capture-coverage-ledger-bound', 'rows': [base(capture_evidence=LEDGER_EVIDENCE)]},
    {
        'name': 'capture-coverage-ledger-conflicts',
        'rows': [base(capture_evidence={**LEDGER_EVIDENCE, 'conflicts': 2})],
    },
    {
        'name': 'capture-coverage-overrides-stored',
        'rows': [base(capture_coverage='unknown', capture_evidence={'capability': 'unknown', 'coverage': 'mapped'})],
    },
    {'name': 'capture-coverage-none', 'rows': [base(capture_coverage='incomplete', capture_evidence={'capability': 'unknown'})]},
    {'name': 'capture-evidence-invalid', 'rows': [base(capture_evidence={'coverage': 'mapped'})]},
    {'name': 'capture-evidence-not-a-map', 'rows': [base(capture_evidence='x')]},
    # --- excluded speakers
    {'name': 'excluded-speakers-receipt', 'rows': [base(manual_speaker_assignments=RECEIPT)]},
    {'name': 'excluded-speakers-empty-receipt', 'rows': [base(manual_speaker_assignments={})]},
    {
        'name': 'excluded-speakers-explicit-wins',
        'rows': [base(manual_speaker_assignments=RECEIPT, excluded_speakers=[9])],
    },
    {'name': 'excluded-speakers-not-a-map', 'rows': [base(manual_speaker_assignments=['x'])]},
    {
        'name': 'excluded-speakers-wrong-sections',
        'rows': [base(manual_speaker_assignments={'speakers': ['x'], 'segments': 'y'})],
    },
    # --- match scores (excluded on the wire, swallowed on error)
    {
        'name': 'match-scores-valid',
        'rows': [
            base(
                speaker_match_scores=[{'stage': 'live', 'speaker_id': 1, 'speaker_id_scope': 's'}],
                transcript_segments=[seg(speaker_match_scores={'stage': 'x'})],
            )
        ],
    },
    {'name': 'match-scores-malformed', 'rows': [base(speaker_match_scores='garbage')]},
    {'name': 'segment-match-scores-not-a-map', 'rows': [base(transcript_segments=[seg(speaker_match_scores=[1])])]},
    # --- note claims
    {
        'name': 'note-claims-kept-and-dropped',
        'rows': [
            base(
                structured=struct(
                    overview='The budget is ten euros.',
                    sections=[{'heading': 'Money', 'body_markdown': 'Budget: ten', 'kind': 'main'}],
                    note_claims=[
                        {'target': '/overview', 'text': 'ten euros', 'evidence_ids': ['speech:1'], 'provenance': 'said'},
                        {
                            'target': '/sections/0/body_markdown',
                            'text': 'ten',
                            'evidence_ids': [],
                            'provenance': 'shown',
                            'evidence_sources': [{'id': 'speech:1', 'source_kind': 'speech', 'time': None}],
                        },
                        {'target': '/sections/1/body_markdown', 'text': 'x', 'evidence_ids': [], 'provenance': 'said'},
                        {'target': '/sections/00/heading', 'text': 'M', 'evidence_ids': [], 'provenance': 'said'},
                        {'target': '/overview', 'text': 'absent text', 'evidence_ids': [], 'provenance': 'said'},
                        {'target': '/overview', 'text': '   ', 'evidence_ids': [], 'provenance': 'said'},
                        {'target': 'overview', 'text': 'ten', 'evidence_ids': [], 'provenance': 'said'},
                        {'target': '/note_claims/0', 'text': 'ten', 'evidence_ids': [], 'provenance': 'said'},
                        {'target': '/category', 'text': 'oth', 'evidence_ids': [], 'provenance': 'inferred'},
                        {'target': '/a~1b', 'text': 'x', 'evidence_ids': [], 'provenance': 'said'},
                    ],
                )
            )
        ],
    },
    {'name': 'note-claims-null', 'rows': [base(structured=struct(note_claims=None))]},
    {
        'name': 'note-claims-invalid-provenance',
        'rows': [base(structured=struct(note_claims=[{'target': '/title', 'text': 'T', 'evidence_ids': [], 'provenance': 'guessed'}]))],
    },
    {
        'name': 'note-claims-action-item-target',
        'rows': [
            base(
                structured=struct(
                    action_items=[{'description': 'Send the deck', 'created_at': T0}],
                    note_claims=[
                        {'target': '/action_items/0/description', 'text': 'deck', 'evidence_ids': [], 'provenance': 'said'},
                        {'target': '/action_items/0/created_at', 'text': '2026', 'evidence_ids': [], 'provenance': 'said'},
                        {'target': '/action_items/0/completed', 'text': 'f', 'evidence_ids': [], 'provenance': 'said'},
                    ],
                )
            )
        ],
    },
    # --- structured
    {
        'name': 'structured-unset-rich-fields',
        'rows': [base(structured={'title': 'only title'})],
    },
    {
        'name': 'structured-rich-fields-set',
        'rows': [
            base(
                structured=struct(
                    title_provenance='server_minimum',
                    gist='g',
                    meeting_type='team_sync',
                    salience=None,
                    insights=[{'text': 'i', 'kind': 'goal'}],
                    participants=[
                        {'name': 'A'},
                        {'name': 'B', 'source': 'screen', 'speaker_bindings': [1, 1, -1, True, 2.0, 3, 4, 5, 6, 7, 8, 9, 10]},
                        {'name': 'C', 'source': 'roster', 'speaker_bindings': 'x', 'is_ai_agent': True},
                    ],
                    sections=[{'heading': 'h', 'body_markdown': 'b'}, {'heading': 'h2', 'body_markdown': 'b2', 'kind': 'side_notes'}],
                    events=[{'title': 'e', 'start': T0}, {'title': 'e2', 'start': '2026-03-04T05:06:07+02:00', 'duration': 15.0, 'created': True}],
                )
            )
        ],
    },
    {'name': 'structured-participant-bad-source', 'rows': [base(structured=struct(participants=[{'name': 'A', 'source': 'web'}]))]},
    {'name': 'structured-not-a-map', 'rows': [base(structured='x')]},
    {
        'name': 'action-items-full',
        'rows': [
            base(
                structured=struct(
                    action_items=[
                        {
                            'description': 'Book room',
                            'completed': True,
                            'created_at': T0,
                            'updated_at': T0_US,
                            'due_at': '2026-03-05T10:00:00Z',
                            'due': {'kind': 'date', 'date': '2026-03-05', 'timezone': 'Europe/Berlin'},
                            'reminder_intent': {'kind': 'explicit_reminder', 'due_expression': 'tomorrow'},
                            'reminder_origin': {
                                'input_revision': 'i',
                                'speaker_evidence_revision': 's',
                                'extracted_at': T0,
                            },
                            'completed_at': None,
                            'conversation_id': 'conv-synthetic-1',
                            'capture_kind': 'explicit_command',
                            'capture_confidence': 0.9,
                            'ownership_confidence': 1,
                            'capture_owner': 'user',
                            'source_segment_ids': ['s-1'],
                        },
                        {'description': 'Instant', 'due': {'kind': 'instant', 'instant': T0_IST, 'timezone': 'Asia/Kolkata'}},
                        {'description': 'Unresolved', 'due': {'kind': 'unresolved', 'reason': 'vague'}},
                    ]
                )
            )
        ],
    },
    {
        'name': 'action-item-due-bad-timezone',
        'rows': [base(structured=struct(action_items=[{'description': 'x', 'due': {'kind': 'date', 'date': '2026-03-05', 'timezone': 'Mars/Olympus'}}]))],
    },
    {
        'name': 'action-item-due-bad-date',
        'rows': [base(structured=struct(action_items=[{'description': 'x', 'due': {'kind': 'date', 'date': '2026-02-30', 'timezone': 'UTC'}}]))],
    },
    {
        'name': 'action-item-due-extra-key',
        'rows': [base(structured=struct(action_items=[{'description': 'x', 'due': {'kind': 'none', 'extra': 1}}]))],
    },
    {
        'name': 'action-item-due-naive-instant',
        'rows': [base(structured=struct(action_items=[{'description': 'x', 'due': {'kind': 'instant', 'instant': '2026-03-05T10:00:00', 'timezone': 'UTC'}}]))],
    },
    {
        'name': 'action-item-confidence-out-of-range',
        'rows': [base(structured=struct(action_items=[{'description': 'x', 'capture_confidence': 1.5}]))],
    },
    # --- transcript segments
    {
        'name': 'segments-legacy-ids',
        'rows': [base(transcript_segments=[seg(), seg(id=''), seg(id=None), seg(id='keep')])],
    },
    {
        'name': 'segments-speaker-ids',
        'rows': [
            base(
                transcript_segments=[
                    seg(speaker='SPEAKER_03'),
                    seg(speaker=None),
                    seg(speaker='bogus'),
                    seg(speaker='SPEAKER_x'),
                    seg(speaker='SPEAKER_1_0'),
                    seg(speaker='SPEAKER_ -2 '),
                    seg(speaker='', speaker_id=None),
                    seg(speaker='SPEAKER_09', speaker_id=4),
                ]
            )
        ],
    },
    {
        'name': 'segments-label-source',
        'rows': [
            base(
                transcript_segments=[
                    seg(is_user=True),
                    seg(person_id='p', speaker_label_source='manual'),
                    seg(person_id='p', speaker_match_source='m'),
                    seg(person_id='p', speaker_label_source=None, speaker_match_source=''),
                    seg(person_id='p'),
                    seg(person_id='', speaker_label_source='manual'),
                    seg(is_user=True, speaker_identity_status='ambiguous', speaker_label_source='carried'),
                ]
            )
        ],
    },
    {
        'name': 'segments-internal-fields',
        'rows': [
            base(
                transcript_segments=[
                    seg(
                        original_text='orig',
                        stt_provider='deepgram',
                        speaker_id_scope='scope',
                        speaker_word_seconds=2.5,
                        audio_alignment='unproven',
                        audio_capture_run=12,
                        audio_capture_start=1.0,
                        audio_capture_end=2.0,
                        audio_source={'type': 'sync'},
                        recurring_voice_id='rv1',
                        voice_candidates=[{'person_id': 'p', 'level': 'high', 'at': T0}],
                        provider_speaker={'id': 1},
                        speaker_grouping_shadow={'a': 'b'},
                        speaker_grouping_shadow_expires_at=5.0,
                        speech_profile_processed=False,
                        translations=None,
                    ),
                    seg(original_text=None, translations=[]),
                ]
            )
        ],
    },
    {'name': 'segments-missing-text', 'rows': [base(transcript_segments=[{'is_user': False, 'start': 0, 'end': 1}])]},
    {'name': 'segments-int-times', 'rows': [base(transcript_segments=[seg(start=3, end=4)])]},
    {'name': 'segments-not-a-map', 'rows': [base(transcript_segments=['x'])]},
    {'name': 'segments-empty-conversation-id', 'rows': [base(id='', transcript_segments=[seg()])]},
    {'name': 'segments-empty-conversation-id-with-ids', 'rows': [base(id='', transcript_segments=[seg(id='s')])]},
    # --- photos, audio, geolocation, the rest
    {'name': 'photo-bad-storage-id', 'rows': [base(photos=[{'base64': '', 'storage_id': 'a/b', 'created_at': T0}])]},
    {'name': 'photo-bad-content-type', 'rows': [base(photos=[{'base64': '', 'content_type': 'text/plain', 'created_at': T0}])]},
    {'name': 'photo-null-storage-id', 'rows': [base(photos=[{'base64': 'x', 'storage_id': None, 'content_type': None, 'created_at': T0}])]},
    {'name': 'photo-missing-created-at', 'rows': [base(photos=[{'base64': 'x'}])]},
    {'name': 'audio-damaged', 'rows': [base(audio_status='sound unavailable')]},
    {'name': 'audio-file-missing-required', 'rows': [base(audio_files=[{'id': 'a', 'uid': 'u', 'duration': 1}])]},
    {'name': 'apps-results-to-plugins', 'rows': [base(apps_results=[{'app_id': 'a', 'content': 'c'}], plugins_results=[])]},
    {'name': 'apps-results-missing-app-id', 'rows': [base(apps_results=[{'content': 'c'}])]},
    {'name': 'processing-memory-id-follows', 'rows': [base(processing_memory_id='old', processing_conversation_id=None)]},
    {'name': 'user-corrections-not-dicts', 'rows': [base(user_corrections=['x'])]},
    {'name': 'external-data-not-a-map', 'rows': [base(external_data=['x'])]},
    {
        'name': 'live-summary-set',
        'rows': [base(live_summary={'structured': {'title': 'Live'}, 'summary_covers_through': T0_US})],
    },
    {'name': 'speaker-resolution-bad-status', 'rows': [base(speaker_resolution={'status': 'maybe'})]},
    {'name': 'client-processing-valid', 'rows': [base(client_processing=CLIENT_PROCESSING)]},
    {
        'name': 'client-processing-emoji-kept',
        'rows': [base(client_processing={**CLIENT_PROCESSING, 'structure': {'title': 'x', 'emoji': ' 🎉 ', 'category': 'news'}})],
    },
    {
        'name': 'client-processing-bad-category',
        'rows': [base(client_processing={**CLIENT_PROCESSING, 'structure': {'title': 'x', 'category': 'bogus'}})],
    },
    {
        'name': 'segments-label-source-invalid',
        'rows': [base(transcript_segments=[seg(person_id='p', speaker_label_source='bogus')])],
    },
    {'name': 'enum-source-not-a-string', 'rows': [base(source=5)]},
    {
        'name': 'client-processing-emoji-default-brain',
        'rows': [base(client_processing={**CLIENT_PROCESSING, 'structure': {'title': 'x', 'emoji': '🧠', 'category': 'news'}})],
    },
    {
        'name': 'client-processing-title-whitespace-only',
        'rows': [base(client_processing={**CLIENT_PROCESSING, 'structure': {'title': '   '}})],
    },
    {
        'name': 'client-processing-schema-version-bool',
        'rows': [base(client_processing={**CLIENT_PROCESSING, 'schema_version': True})],
    },
    {
        'name': 'client-processing-bad-sha',
        'rows': [base(client_processing={**CLIENT_PROCESSING, 'transcript_sha256': 'A' * 64})],
    },
    {
        'name': 'client-processing-numeric-generated-at',
        'rows': [base(client_processing={**CLIENT_PROCESSING, 'provenance': {**CLIENT_PROCESSING['provenance'], 'generated_at': 5}})],
    },
    {
        'name': 'client-processing-event-duration-float',
        'rows': [
            base(
                client_processing={
                    **CLIENT_PROCESSING,
                    'structure': {'title': 'x', 'events': [{'title': 'e', 'start': T0, 'duration': 30.0}]},
                }
            )
        ],
    },
    {
        'name': 'client-processing-action-completed-int',
        'rows': [base(client_processing={**CLIENT_PROCESSING, 'action_items': [{'description': 'd', 'completed': 1}]})],
    },
    {
        'name': 'client-processing-too-many-actions',
        'rows': [base(client_processing={**CLIENT_PROCESSING, 'action_items': [{'description': 'd'}] * 26})],
    },
    # --- strings
    {
        'name': 'string-escapes',
        'rows': [base(structured=struct(title='quote " backslash \\ tab \t nl \n ctl \x01 \x1b \x1f \x0c \x08 \r del \x7f <&> \u2028 é 🙂'))],
    },
]


def refused():
    """Cases where Python answers and Go refuses on purpose, each with its reason."""
    return {
        'photo-missing-created-at': 'Python fills created_at with the wall clock; Encode takes no clock',
        'segments-empty-conversation-id': 'Python fills a random uuid4 segment id; not reproducible',
        'datetime-int-unix': 'unix-number datetimes are unported Pydantic lax coercion',
        'datetime-date-only-string': 'date-only datetime strings are unported Pydantic lax coercion',
        'int-from-string': 'string-to-int is unported Pydantic lax coercion',
        'bool-from-string': 'string-to-bool is unported Pydantic lax coercion',
    }
