"""Record the Python oracle for homeproject (SCA-9191, lane apid-conv-homeproject).

Runs the real Python functions on synthetic rows with a frozen clock and prints the
cases as JSON. Nothing here reads a store: the list projection is the router's
finish_page composition (routers/conversations.py) without the heal, and the detail
projection is get_conversation_by_id's home_titles + historical_projection step.

Usage, from a backend checkout at the oracle ref (origin/main), with no credentials:

    cd <backend> && env -i PATH=/usr/bin:/bin FIRESTORE_EMULATOR_HOST=127.0.0.1:1 \
      GOOGLE_CLOUD_PROJECT=parity-fake ENCRYPTION_SECRET=parity-test-secret-0123456789abcdef0123 \
      <backend>/.venv/bin/python -I <this file> > oracle.json

Values: a datetime is {"$dt": isoformat}; JSON ints are Python ints, JSON floats Python floats.
All data is synthetic.
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from datetime import datetime as _real_datetime
from datetime import timedelta, timezone

sys.path.insert(0, os.getcwd())

NOW = _real_datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)


class _Meta(type):
    def __instancecheck__(cls, obj):
        return isinstance(obj, _real_datetime)


class FrozenDatetime(_real_datetime, metaclass=_Meta):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is not None else NOW.replace(tzinfo=None)


time.time = lambda: NOW.timestamp()

from utils.conversations import (  # noqa: E402
    historical_projection,
    home_step,
    home_titles,
)
from utils.conversations import fragment_visibility  # noqa: E402
from utils.conversations.render import redact_conversations_for_list  # noqa: E402

for module in (home_step, home_titles, fragment_visibility):
    module.datetime = FrozenDatetime

ENV_KEYS = (
    'HOME_STEP_PROJECTION',
    'HOME_EMPTY_OUTPUT_NOISE',
    'HOME_PROCESSING_MAX_AGE_SECONDS',
    'HOME_SETTLED_EMPTY_WIRE_ENABLED',
    'HOME_TRANSCRIPTION_PRESENTATION_GATE',
    'HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED',
    'HOME_TRANSCRIPTION_MAX_AGE_SECONDS',
    'HOME_TRANSCRIPTION_DEADLINE_SECONDS',
    'HOME_TRANSCRIPTION_SEAL_WAIT_ENABLED',
    'CONVERSATION_PENDING_TRANSCRIPTION_RETRY_ENABLED',
    'HOME_STALE_EMPTY_CAPTURE_NOISE_ENABLED',
    'HISTORICAL_SUMMARY_ON_OPEN_ENABLED',
    'ENRICHMENT_MAX_AGE_HOURS',
    'FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED',
    'CAPTURE_COVERAGE_MODE',
)


def ago(**kw):
    return NOW - timedelta(**kw)


def ahead(**kw):
    return NOW + timedelta(**kw)


def segment(text, **extra):
    return {
        'id': 'seg-1',
        'text': text,
        'speaker': 'SPEAKER_00',
        'start': 0.0,
        'end': 2.5,
        'is_user': False,
        **extra,
    }


def done(**extra):
    """A finished, summarized row."""
    return {
        'id': 'conv-ready',
        'status': 'completed',
        'created_at': ago(days=1),
        'started_at': ago(days=1, minutes=10),
        'finished_at': ago(days=1),
        'structured': {'title': 'Weekly planning sync', 'overview': 'We planned the week.', 'emoji': '📅'},
        'transcript_segments': [segment('We planned the week.')],
        'discarded': False,
        **extra,
    }


def capture(**extra):
    """A completed server-batch capture whose transcript has not landed."""
    return {
        'id': 'conv-batch',
        'status': 'completed',
        'record_lane_owner': 'batch_sync_v1',
        'created_at': ago(hours=1),
        'started_at': ago(hours=1, minutes=20),
        'finished_at': ago(hours=1),
        'home_transcription_pending_at': ago(hours=1),
        'home_transcription_deadline_at': ahead(hours=1),
        'structured': {'title': '', 'overview': ''},
        'transcript_segments': [],
        **extra,
    }


def provisional(**extra):
    row = done(**extra)
    row['structured'] = {'title': 'So I was thinking about', 'overview': '', 'title_provenance': 'server_minimum'}
    for key, value in extra.items():
        row[key] = value
    return row


def receipt_row(title):
    pending = ago(hours=3)
    return {
        'id': 'conv-empty-stt',
        'status': 'completed',
        'created_at': ago(hours=3),
        'record_lane_owner': 'batch_live_v1',
        'record_projection_revision': 4,
        'home_transcription_pending_at': pending,
        'server_batch_audio_closed': True,
        'server_batch_audio_start': 1765700000.0,
        'server_batch_audio_end': 1765700060.5,
        'record_transcription_empty': {
            'version': 1,
            'projection_revision': 4,
            'pending_generation': [pending, None],
            'spans': [{'start': 1765700000.0, 'end': 1765700060.5}],
        },
        'structured': {'title': title, 'overview': ''},
        'transcript_segments': [],
    }


def stale_capture(**extra):
    return {
        'id': 'conv-stale',
        'status': 'in_progress',
        'record_lane_owner': 'batch_live_v1',
        'has_content': False,
        'created_at': ago(hours=3),
        'home_transcription_pending_at': ago(hours=3),
        'home_transcription_deadline_at': ago(hours=1),
        'structured': {'title': '', 'overview': ''},
        **extra,
    }


def full_row(locked):
    """Every key any step reads, pops or blanks, plus unrelated keys that must pass through."""
    return {
        'id': 'conv-full',
        'status': 'completed',
        'created_at': ago(days=2),
        'started_at': ago(days=2, minutes=5),
        'finished_at': ago(days=2),
        'updated_at': ago(days=1),
        'language': 'en',
        'source': 'omi',
        'visibility': 'private',
        'is_locked': locked,
        'discarded': False,
        'deleted': False,
        'starred': True,
        'folder_id': 'folder-1',
        'user_title': '',
        'processing_tier': 'standard',
        'geolocation': {'latitude': 1.5, 'longitude': 2.5},
        'photos': [],
        'has_photos': False,
        'capture_coverage': {'state': 'complete'},
        'excluded_speakers': [],
        'idle_backlog': False,
        'live_summary': {'text': 'live preview'},
        'v3_live_summary': {'sealed': 'cache receipt'},
        'speaker_match_scores': {'SPEAKER_00': 0.91},
        'owner_recognition_diagnostics': {'score': 0.5},
        'owner_identity_observation_sha256': 'feedface',
        'speaker_resolution': {
            'input_membership_sha256': 'abc',
            'owner_profile_compared': True,
            'version': 2,
        },
        'home_list_transcript_evidence': {'owner_speech': True},
        'apps_results': [{'app_id': 'app-1', 'content': 'result'}],
        'plugins_results': [{'plugin_id': 'p-1', 'content': 'result'}],
        'suggested_summarization_apps': ['app-2'],
        'match_snippets': ['planned the week'],
        'external_data': {'k': 'v'},
        'transcript_segments': [
            segment(
                'We planned the week.',
                speaker_match_scores={'person-1': 0.8},
                speaker_word_seconds=2.0,
                provider_speaker='A',
                speaker_grouping_shadow={'x': 1},
                speaker_grouping_shadow_expires_at=ahead(days=1),
                speaker_grouping_internal={'y': 2},
                person_id='person-1',
            )
        ],
        'structured': {
            'title': 'Weekly planning sync',
            'overview': 'We planned the week.',
            'emoji': '📅',
            'category': 'work',
            'action_items': [{'description': 'Send the plan'}],
            'events': [{'title': 'Review'}],
            'note_claims': [{'claim': 'planned'}],
            'sections': [{'heading': 'Plan', 'body_markdown': 'We planned the week.'}],
        },
    }


def list_row(row, show_held, admission):
    projected = historical_projection.project(
        home_titles.placeholder_title_wire(
            home_step.project(row, show_held=show_held),
            label_recording=home_step.home_step_projection_enabled() and home_step.classify(row) == home_step.READY,
        )
    )
    redact_conversations_for_list([projected])
    if projected.get('is_locked'):
        projected.pop('home_list_transcript_evidence', None)
    return projected


def detail_hold(row, admission):
    return historical_projection.project(home_titles.placeholder_title_wire(row))


LIST_CASES = [
    ('ready-plain', done(), None, {}),
    (
        'ready-redacts-evidence',
        done(
            live_summary={'text': 'x'},
            v3_live_summary={'s': 1},
            speaker_match_scores={'a': 1},
            owner_recognition_diagnostics={'d': 1},
            owner_identity_observation_sha256='h',
            speaker_resolution={'input_membership_sha256': 'm', 'owner_profile_compared': False, 'keep': 1},
            transcript_segments=[segment('Hello there.', speaker_match_scores={'p': 0.5}, speaker_word_seconds=1.0)],
            structured={'title': 'Kept title', 'overview': 'Kept.', 'note_claims': [{'c': 1}]},
        ),
        None,
        {},
    ),
    ('locked-full', full_row(True), None, {}),
    ('unlocked-full', full_row(False), None, {}),
    (
        'locked-structured-missing',
        {k: v for k, v in full_row(True).items() if k != 'structured'},
        None,
        {},
    ),
    (
        'processing-fresh',
        {
            'id': 'c',
            'status': 'processing',
            'created_at': ago(hours=1),
            'finished_at': ago(minutes=30),
            'structured': {'title': ''},
        },
        None,
        {},
    ),
    (
        'processing-titled',
        {
            'id': 'c',
            'status': 'processing',
            'created_at': ago(hours=1),
            'finished_at': ago(minutes=30),
            'structured': {'title': 'Budget review', 'overview': 'Numbers.'},
        },
        None,
        {},
    ),
    (
        'processing-expired',
        {
            'id': 'c',
            'status': 'processing',
            'created_at': ago(hours=8),
            'finished_at': ago(hours=7),
            'structured': {'title': 'Budget review'},
        },
        None,
        {},
    ),
    (
        'processing-exactly-at-bound',
        {'id': 'c', 'status': 'processing', 'finished_at': ago(hours=6), 'structured': {}},
        None,
        {},
    ),
    (
        'processing-old-capture-just-uploaded',
        {
            'id': 'c',
            'status': 'processing',
            'finished_at': ago(days=2),
            'arrival_at': ago(minutes=5),
            'structured': {},
        },
        None,
        {},
    ),
    (
        'processing-old-capture-uploaded-long-ago',
        {'id': 'c', 'status': 'processing', 'finished_at': ago(days=2), 'arrival_at': ago(hours=7), 'structured': {}},
        None,
        {},
    ),
    (
        'processing-arrival-before-capture-end',
        {'id': 'c', 'status': 'processing', 'finished_at': ago(hours=1), 'arrival_at': ago(hours=9), 'structured': {}},
        None,
        {},
    ),
    (
        'processing-old-row-pass-just-began',
        {
            'id': 'c',
            'status': 'processing',
            'finished_at': ago(hours=14),
            'arrival_at': ago(hours=13),
            'v3_process_started_at': ago(minutes=5),
            'structured': {},
        },
        None,
        {},
    ),
    (
        'processing-old-row-pass-began-long-ago',
        {
            'id': 'c',
            'status': 'processing',
            'finished_at': ago(hours=14),
            'arrival_at': ago(hours=13),
            'v3_process_started_at': ago(hours=7),
            'structured': {},
        },
        None,
        {},
    ),
    (
        'processing-old-row-pass-cleared',
        {
            'id': 'c',
            'status': 'processing',
            'finished_at': ago(hours=14),
            'arrival_at': ago(hours=13),
            'v3_process_started_at': None,
            'structured': {},
        },
        None,
        {},
    ),
    (
        'processing-pass-began-before-capture-end',
        {
            'id': 'c',
            'status': 'processing',
            'finished_at': ago(hours=1),
            'v3_process_started_at': ago(hours=9),
            'structured': {},
        },
        None,
        {},
    ),
    (
        'processing-pass-start-is-not-the-only-clock',
        {'id': 'c', 'status': 'processing', 'v3_process_started_at': ago(hours=9), 'structured': {}},
        None,
        {},
    ),
    (
        'processing-v3-live-preview',
        {
            'id': 'c',
            'status': 'processing',
            'v3_derived': True,
            'tile_state': 'live',
            'created_at': ago(minutes=5),
            'structured': {'title': 'Live recap'},
        },
        None,
        {},
    ),
    ('merging-no-anchor', {'id': 'c', 'status': 'merging', 'structured': {'title': 'Untitled'}}, None, {}),
    (
        'processing-invalid-age-env',
        {'id': 'c', 'status': 'processing', 'finished_at': ago(hours=5), 'structured': {}},
        None,
        {'HOME_PROCESSING_MAX_AGE_SECONDS': 'abc'},
    ),
    (
        'processing-short-age-env',
        {'id': 'c', 'status': 'processing', 'finished_at': ago(hours=5), 'structured': {}},
        None,
        {'HOME_PROCESSING_MAX_AGE_SECONDS': ' 3600 '},
    ),
    ('failed-status', done(status='failed'), None, {}),
    ('tile-failed', done(tile_state='failed'), None, {}),
    ('in-progress-live', done(status='in_progress'), None, {}),
    ('user-title-curated', done(user_title='My title', structured={'title': ''}), None, {}),
    ('user-title-blank-is-curated', provisional(user_title='   '), None, {}),
    ('hold-fresh', capture(), None, {}),
    (
        'hold-overdue',
        capture(home_transcription_pending_at=ago(hours=30), home_transcription_deadline_at=ago(hours=28)),
        None,
        {},
    ),
    ('hold-receipt-failed', capture(record_upload_failed=True), None, {}),
    ('hold-dead-letter', capture(finalization_status='dead_letter'), None, {}),
    (
        'hold-seal-admitted-extends',
        capture(home_transcription_pending_at=ago(hours=25), record_admitted_at=ago(hours=2).timestamp() + 0.0000004),
        None,
        {},
    ),
    (
        'hold-episode-prefix',
        capture(
            home_transcription_pending_at=None,
            home_transcription_deadline_at=None,
            episode_transcription_pending_at=ago(hours=2),
            episode_transcription_deadline_at=ahead(minutes=5),
        ),
        None,
        {},
    ),
    (
        'hold-string-pending',
        capture(home_transcription_pending_at='2026-12-13T10:00:00Z'),
        None,
        {},
    ),
    (
        'hold-queue-off',
        capture(home_transcription_deadline_at=ago(minutes=1)),
        None,
        {'HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED': 'false'},
    ),
    ('hold-gate-off', capture(), None, {'HOME_TRANSCRIPTION_PRESENTATION_GATE': 'off'}),
    ('hold-placeholder-title', capture(structured={'title': 'Processing…', 'overview': ''}), None, {}),
    ('dead-letter', done(finalization_status='dead_letter'), None, {}),
    ('summary-retryable', done(summary_retryable=True), None, {}),
    ('record-upload-failed', done(record_upload_failed=True), None, {}),
    ('provisional-owed', provisional(summary_due_at=ago(minutes=10), created_at=ago(hours=1)), None, {}),
    ('provisional-owed-window-closed', provisional(summary_due_at=ago(days=9), created_at=ago(days=10)), None, {}),
    (
        'provisional-first-week-open',
        provisional(
            summary_due_at=ago(days=9), created_at=ago(days=10), first_week_summary={'window_end_at': ahead(days=1)}
        ),
        None,
        {},
    ),
    (
        'provisional-first-week-kill-switch',
        provisional(
            summary_due_at=ago(days=9), created_at=ago(days=10), first_week_summary={'window_end_at': ahead(days=1)}
        ),
        None,
        {'FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED': 'no', 'CAPTURE_COVERAGE_MODE': 'serve'},
    ),
    (
        'provisional-age-gate-off',
        provisional(summary_due_at=ago(days=9), created_at=ago(days=10)),
        None,
        {'ENRICHMENT_MAX_AGE_HOURS': '0'},
    ),
    (
        'provisional-row-provenance',
        {**done(), 'summary_title_provenance': 'server_minimum'},
        None,
        {},
    ),
    ('provisional-summary-landed', provisional(summary_completed_at=ago(hours=2)), None, {}),
    ('provisional-blocked', provisional(summary_blocked_reason='byok_required'), None, {}),
    (
        'held-for-notes',
        provisional(
            sync_processing_hold={'held': True, 'last_content_at': ago(minutes=10)},
            sync_relevance='keep',
            has_content=True,
        ),
        None,
        {},
    ),
    (
        'held-for-notes-expired',
        provisional(
            sync_processing_hold={'held': True, 'last_content_at': ago(hours=3)},
            sync_relevance='keep',
            has_content=True,
        ),
        None,
        {},
    ),
    (
        'held-for-notes-go-session',
        provisional(
            id='c',
            sync_batch_session_id='c',
            summary_due_at=NOW.timestamp() - 80 * 3600,
            has_content=True,
            summary_first_pending_at=NOW.timestamp() - 80 * 3600,
            finished_at=ago(minutes=5),
        ),
        None,
        {},
    ),
    (
        'held-for-notes-bridge',
        provisional(
            sync_bridge_pending={'target_id': 'conv-target'},
            finished_at=ago(minutes=20),
            sync_relevance='keep',
            has_content=True,
        ),
        None,
        {},
    ),
    ('below-floor', done(summary_blocked_reason='content_below_floor'), None, {}),
    ('below-floor-decision', done(relevance_decision={'reason': 'content_below_floor'}), None, {}),
    (
        'empty-output',
        done(summary_blocked_reason='empty_output_exhausted', structured={'title': 'Hello there', 'overview': ''}),
        None,
        {},
    ),
    (
        'empty-output-legacy-switch',
        done(summary_blocked_reason='empty_output_lifetime_exhausted', structured={'title': 'Hello there'}),
        None,
        {'HOME_EMPTY_OUTPUT_NOISE': 'false'},
    ),
    ('stt-empty-terminal', receipt_row(''), None, {}),
    ('stt-empty-terminal-valid-title', receipt_row('Hallway chat'), None, {}),
    ('stt-empty-terminal-wire-off', receipt_row(''), None, {'HOME_SETTLED_EMPTY_WIRE_ENABLED': '0'}),
    (
        'untranscribed-recent',
        {'id': 'c', 'status': 'completed', 'created_at': ago(hours=1), 'finished_at': ago(hours=1), 'structured': {}},
        None,
        {},
    ),
    (
        'untranscribed-old',
        {'id': 'c', 'status': 'completed', 'created_at': ago(days=2), 'finished_at': ago(days=2), 'structured': {}},
        None,
        {},
    ),
    (
        'untranscribed-queue-off',
        {'id': 'c', 'status': 'completed', 'created_at': ago(hours=1), 'finished_at': ago(hours=3), 'structured': {}},
        None,
        {'HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED': 'off'},
    ),
    ('empty-capture-stale', stale_capture(), None, {}),
    (
        'empty-capture-open-audio',
        stale_capture(server_batch_audio_received=True, server_batch_audio_closed=False),
        None,
        {},
    ),
    ('empty-capture-sync-owner', stale_capture(record_lane_owner='batch_sync_v1'), None, {}),
    ('empty-capture-go-transcribing', stale_capture(go_recording_state='transcribing'), None, {}),
    ('empty-capture-go-open', stale_capture(go_recording_state='open'), None, {}),
    (
        'empty-capture-go-reads-off',
        stale_capture(go_recording_state='transcribing'),
        None,
        {'GO_RECORDING_STATE_READS': 'false'},
    ),
    ('empty-capture-longer-bound', stale_capture(), None, {'HOME_TRANSCRIPTION_DEADLINE_SECONDS': '14400'}),
    ('empty-capture-structured-string', stale_capture(structured='x'), None, {}),
    ('empty-capture-switch-off', stale_capture(), None, {'HOME_STALE_EMPTY_CAPTURE_NOISE_ENABLED': 'false'}),
    (
        'historical-on-open',
        done(
            processing_tier='historical',
            structured={'title': 'Recording · 3:14 PM', 'overview': '', 'title_provenance': 'historical_minimum'},
        ),
        None,
        {},
    ),
    (
        'historical-locked',
        done(processing_tier='historical', is_locked=True, structured={'title': 'Recording · 3:14 PM'}),
        None,
        {},
    ),
    (
        'historical-open-off',
        done(processing_tier='historical', structured={'title': 'Recording · 3:14 PM'}),
        None,
        {'HISTORICAL_SUMMARY_ON_OPEN_ENABLED': 'off'},
    ),
    (
        'placeholder-fallback-recording',
        done(record_projection_revision=3, structured={'title': 'Discussion  notes', 'overview': ''}),
        None,
        {},
    ),
    (
        'placeholder-fallback-unrevised',
        done(structured={'title': 'discussion 4', 'overview': ''}),
        None,
        {},
    ),
    (
        'placeholder-fallback-with-notes',
        done(structured={'title': 'Discussion notes', 'overview': 'Real notes here.'}),
        None,
        {},
    ),
    ('admission-processing', capture(), 'processing', {}),
    ('admission-processing-user-title', capture(user_title='Standup'), 'processing', {}),
    (
        'admission-allowance-held',
        capture(home_transcription_pending_at=None, home_transcription_deadline_at=None, record_audio_closed=True),
        'allowance_held',
        {},
    ),
    ('admission-ignored-summarized', capture(summary_completed_at=ago(minutes=1)), 'processing', {}),
    (
        'legacy-live-recap-sections',
        done(
            status='in_progress',
            v3_derived=True,
            summary_covers_through=120,
            structured={'title': 'Live', 'overview': 'o', 'sections': [{'body_markdown': 'b'}], 'note_claims': []},
        ),
        None,
        {},
    ),
    # Panel F1: Python's \b is Unicode-aware; no boundary between "discusses" and a CJK letter.
    (
        'narration-mixed-script-title',
        capture(structured={'title': 'the speaker discusses東京', 'overview': ''}),
        None,
        {},
    ),
    (
        'narration-cjk-then-space',
        capture(structured={'title': '東京 the speaker discusses lunch', 'overview': ''}),
        None,
        {},
    ),
    (
        'narration-accented-prefix',
        capture(structured={'title': 'éthe speaker discusses lunch', 'overview': ''}),
        None,
        {},
    ),
    ('mechanics-cjk-suffix', capture(structured={'title': 'no transcript to summarize東', 'overview': ''}), None, {}),
    # Panel F2: int() and float() read Unicode decimal digits.
    (
        'processing-arabic-digit-age-env',
        {'id': 'c', 'status': 'processing', 'finished_at': ago(seconds=2), 'structured': {}},
        None,
        {'HOME_PROCESSING_MAX_AGE_SECONDS': '١'},
    ),
    (
        'provisional-devanagari-age-gate-off',
        provisional(summary_due_at=ago(days=9), created_at=ago(days=10)),
        None,
        {'ENRICHMENT_MAX_AGE_HOURS': '०'},
    ),
    ('step-projection-off', capture(), None, {'HOME_STEP_PROJECTION': 'off'}),
    (
        'mechanics-title-is-not-a-title',
        capture(structured={'title': 'Transcript unavailable.', 'overview': ''}),
        None,
        {},
    ),
    (
        'meta-narration-overview',
        {
            'id': 'c',
            'status': 'completed',
            'created_at': ago(hours=1),
            'finished_at': ago(hours=1),
            'structured': {'title': '', 'overview': 'The speaker discusses lunch.'},
        },
        None,
        {},
    ),
]

HUGE = '99999999999999999999'


def huge_anchor_capture():
    return capture(
        home_transcription_pending_at=_real_datetime(9999, 12, 31, 12, tzinfo=timezone.utc),
        home_transcription_deadline_at=ahead(hours=1),
    )


# Where Python raises (the list or detail request answers 500), and the nearby inputs it serves.
RAISE_LIST_CASES = [
    ('raise-locked-structured-none', {**full_row(True), 'structured': None}, None, {}),
    ('raise-locked-structured-zero', {**full_row(True), 'structured': 0}, None, {}),
    (
        'raise-locked-structured-text-step-off',
        {**full_row(True), 'structured': 'notes'},
        None,
        {'HOME_STEP_PROJECTION': 'off'},
    ),
    ('serves-locked-structured-empty-text', {**full_row(True), 'structured': ''}, None, {}),
    ('serves-locked-structured-empty-list', {**full_row(True), 'structured': []}, None, {}),
    ('raise-structured-text', done(structured='notes'), None, {}),
    ('serves-structured-text-step-off', done(structured='notes'), None, {'HOME_STEP_PROJECTION': 'off'}),
    ('raise-hold-structured-list-step-off', capture(structured=['x']), None, {'HOME_STEP_PROJECTION': 'off'}),
    ('raise-owner-dict-completed', done(record_lane_owner={'lane': 'x'}), None, {}),
    (
        'serves-owner-list-processing',
        {
            'id': 'c',
            'status': 'processing',
            'record_lane_owner': ['x'],
            'finished_at': ago(minutes=5),
            'structured': {'title': 'Budget review'},
        },
        None,
        {},
    ),
    (
        'raise-latency-owner-list-ready',
        {
            'id': 'c',
            'status': 'processing',
            'v3_derived': True,
            'tile_state': 'live',
            'record_lane_owner': ['x'],
            'created_at': ago(minutes=5),
            'structured': {'title': 'Live recap'},
        },
        None,
        {},
    ),
    ('raise-blocked-reason-dict', done(summary_blocked_reason={'r': 1}), None, {}),
    (
        'raise-retry-status-dict',
        capture(status={'s': 1}, record_upload_failed=True),
        None,
        {},
    ),
    (
        'raise-receipt-spans-number',
        {
            **receipt_row(''),
            'record_transcription_empty': {**receipt_row('')['record_transcription_empty'], 'spans': 5},
        },
        None,
        {},
    ),
    ('raise-segments-number', done(transcript_segments=5), None, {}),
    ('raise-max-age-overflow', capture(), None, {'HOME_TRANSCRIPTION_MAX_AGE_SECONDS': HUGE}),
    (
        'raise-failed-hold-deadline-overflow',
        capture(record_upload_failed=True),
        None,
        {'HOME_TRANSCRIPTION_MAX_AGE_SECONDS': HUGE},
    ),
    (
        'raise-deadline-seconds-overflow',
        capture(home_transcription_pending_at=None),
        None,
        {'HOME_TRANSCRIPTION_DEADLINE_SECONDS': '99999999999999'},
    ),
    ('raise-anchor-year-9999', huge_anchor_capture(), None, {}),
    (
        'serves-processing-age-huge',
        {'id': 'c', 'status': 'processing', 'finished_at': ago(days=400), 'structured': {}},
        None,
        {'HOME_PROCESSING_MAX_AGE_SECONDS': HUGE},
    ),
]
LIST_CASES += RAISE_LIST_CASES

DETAIL_CASES = [
    ('detail-raise-hold-structured-list', capture(structured=['x']), None, {}),
    ('detail-raise-retry-status-dict', capture(status={'s': 1}, record_upload_failed=True), None, {}),
    ('detail-raise-max-age-overflow', capture(), None, {'HOME_TRANSCRIPTION_MAX_AGE_SECONDS': HUGE}),
    ('detail-raise-anchor-year-9999', huge_anchor_capture(), None, {}),
    (
        'detail-raise-failed-hold-deadline-overflow',
        capture(record_upload_failed=True),
        None,
        {'HOME_TRANSCRIPTION_MAX_AGE_SECONDS': HUGE},
    ),
    ('detail-serves-segments-number', done(transcript_segments=5), None, {}),
    ('detail-serves-locked-structured-none', {**full_row(True), 'structured': None}, None, {}),
    ('detail-ready', done(), None, {}),
    ('detail-hold-fresh', capture(), None, {}),
    ('detail-hold-overdue', capture(home_transcription_pending_at=ago(hours=30)), None, {}),
    ('detail-hold-receipt-failed', capture(record_upload_failed=True), None, {}),
    ('detail-admission-processing', capture(), 'processing', {}),
    (
        'detail-admission-allowance-held',
        capture(
            home_transcription_pending_at=None, home_transcription_deadline_at=None, server_batch_audio_closed=True
        ),
        'allowance_held',
        {},
    ),
    (
        'detail-placeholder-no-label',
        done(record_projection_revision=3, structured={'title': 'Discussion notes', 'overview': ''}),
        None,
        {},
    ),
    ('detail-empty-capture-stale', stale_capture(), None, {}),
    ('detail-empty-capture-go-transcribing', stale_capture(go_recording_state='transcribing'), None, {}),
    (
        'detail-historical',
        done(processing_tier='historical', structured={'title': 'Recording · 3:14 PM'}),
        None,
        {},
    ),
    ('detail-locked-keeps-content', full_row(True), None, {}),
]


def encode(value):
    if isinstance(value, _real_datetime):
        return {'$dt': value.isoformat()}
    if isinstance(value, dict):
        return {k: encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode(v) for v in value]
    return value


def with_env(env, fn):
    for key in ENV_KEYS:
        os.environ.pop(key, None)
    os.environ.update(env)
    try:
        return fn()
    except Exception as error:  # the request answers 500: Go must refuse the row
        return {'$raises': type(error).__name__}
    finally:
        for key in env:
            os.environ.pop(key, None)


def main():
    cases = []
    for name, row, admission, env in LIST_CASES:
        for show_held in (False, True):
            out = with_env(env, lambda: list_row(copy.deepcopy(row), show_held, admission))
            cases.append(
                {
                    'case': f'{name}/show_held={str(show_held).lower()}',
                    'kind': 'list',
                    'show_held': show_held,
                    'admission': admission,
                    'env': env,
                    'row': encode(row),
                    'out': encode(out),
                }
            )
    for name, row, admission, env in DETAIL_CASES:
        out = with_env(env, lambda: detail_hold(copy.deepcopy(row), admission))
        cases.append(
            {
                'case': name,
                'kind': 'detail',
                'show_held': False,
                'admission': admission,
                'env': env,
                'row': encode(row),
                'out': encode(out),
            }
        )
    json.dump(
        {'now': NOW.isoformat(), 'oracle': 'BasedHardware/omi origin/main backend', 'cases': cases},
        sys.stdout,
        indent=1,
        sort_keys=True,
        ensure_ascii=False,
    )
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
