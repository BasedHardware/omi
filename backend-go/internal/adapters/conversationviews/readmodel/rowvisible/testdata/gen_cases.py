"""Write cases.json: synthetic rows scored by the real Python visibility oracle (SCA-9191).

Run from backend/ of a BasedHardware/omi checkout, with no credentials and a synthetic key:

  ENCRYPTION_SECRET=omi_test_secret_0123456789abcdefghijklmnop \
  GOOGLE_APPLICATION_CREDENTIALS=/nonexistent .venv/bin/python \
  ../backend-go/internal/adapters/conversationviews/readmodel/rowvisible/testdata/gen_cases.py

Every row is synthetic. The oracle's three clock reads (settling, bridge expiry and the legacy
placeholder wait) are pinned to NOW. The default-on kill switches and wait bounds it reads are unset, so they
read their defaults.
"""

import base64
import json
import os
import sys
from datetime import datetime, timedelta, timezone

for name in (
    'HOME_HIDE_BELOW_FLOOR_ROWS',
    'HOME_STALE_EMPTY_CAPTURE_NOISE_ENABLED',
    'HOME_TRANSCRIPTION_DEADLINE_SECONDS',
    'HOME_TRANSCRIPTION_MAX_AGE_SECONDS',
):
    os.environ.pop(name, None)
sys.path.insert(0, os.getcwd())

from fastapi import HTTPException  # noqa: E402

import database.conversations as conversations_db  # noqa: E402
import routers.conversations as router  # noqa: E402
import utils.conversations.fragment_visibility as fragment_visibility  # noqa: E402
import utils.conversations.home_titles as home_titles  # noqa: E402
import utils.sync.bridge_pending as bridge_pending  # noqa: E402

NOW = datetime(2026, 12, 15, 4, 0, 0, 123456, tzinfo=timezone.utc)

_settling = fragment_visibility.is_settling_fragment
conversations_db.is_settling_fragment = lambda data, *, now=None, show_held=False: _settling(
    data, now=NOW.timestamp() if now is None else now, show_held=show_held
)
bridge_pending.current_time = lambda: NOW.timestamp()
_expired = home_titles.expired_legacy_placeholder
home_titles.expired_legacy_placeholder = lambda row, *, now=None: _expired(row, now=now or NOW)


def ago(**kw):
    return NOW - timedelta(**kw)


def later(**kw):
    return NOW + timedelta(**kw)


BASE = {
    'status': 'completed',
    'created_at': ago(days=1),
    'started_at': ago(days=1),
    'finished_at': ago(days=1) + timedelta(minutes=10),
    'structured': {'title': 'Budget review', 'overview': 'We agreed the budget.'},
}
SETTLING_MINIMUM = {
    'started_at': ago(minutes=20),
    'finished_at': ago(minutes=10),
    'structured': {'title': 'Short note', 'title_provenance': 'server_minimum'},
}
GO_SESSION = {
    'id': 'conv-go',
    'sync_batch_session_id': 'conv-go',
    'summary_due_at': NOW.timestamp() + 3600,
    'has_content': True,
}
SETTLING_BATCH = {
    'started_at': ago(minutes=10, seconds=30),
    'finished_at': ago(minutes=10),
    'record_lane_owner': 'batch_sync_v1',
}
TRANSCRIBING = {
    'started_at': ago(minutes=10, seconds=30),
    'finished_at': ago(minutes=10),
    'record_lane_owner': 'batch_live_v1',
    'home_transcription_deadline_at': later(hours=1),
    'structured': {},
}

# Each reason Python hides a row for, plus a visible control.
REASONS = {
    'control': {},
    'empty': None,
    'v3-derived': {'v3_derived': True},
    'recording': {'recording': True},
    'home-hidden': {'home_hidden': True},
    'deleted': {'deleted': True},
    'failed': {'status': 'failed'},
    'dream-duplicate': {'dream_duplicate_of': 'conv-dup'},
    'bridge-pending': {'sync_bridge_pending': {'target_id': 'conv-t', 'expires_at': NOW.timestamp() + 300}},
    'below-floor': {'summary_blocked_reason': 'content_below_floor'},
    'settling-minimum': SETTLING_MINIMUM,
    'settling-batch-short': SETTLING_BATCH,
    'settling-held': {
        **SETTLING_MINIMUM,
        'sync_processing_hold': {'held': True, 'last_content_at': ago(minutes=5)},
        'sync_relevance': 'keep',
        'has_content': True,
    },
    'settling-transcribing': TRANSCRIBING,
    'discarded': {'discarded': True},
    'rule-discard': {'relevance_decision': {'verdict': 'discard', 'decided_by': 'rule', 'reason': 'filler_only'}},
}

OPTION_NAMES = ('include_discarded', 'presentation', 'include_recordings', 'hide_home', 'capture_only', 'show_held')
OPTIONS = {'none': {}, **{name.replace('_', '-'): {name: True} for name in OPTION_NAMES}}
OPTIONS['all'] = {name: True for name in OPTION_NAMES}


def row(overlay):
    return None if overlay is None else {**BASE, **overlay}


# Boundaries and helper branches, each scored under the options named.
EXTRAS = {
    'bridge-expired': {'sync_bridge_pending': {'target_id': 'conv-t', 'expires_at': NOW.timestamp() - 1}},
    'bridge-expires-now': {'sync_bridge_pending': {'expires_at': NOW.timestamp()}},
    'bridge-int-deadline': {'sync_bridge_pending': {'expires_at': int(NOW.timestamp()) + 60}},
    'bridge-bool-deadline': {'sync_bridge_pending': {'expires_at': True}},
    'bridge-string-deadline': {'sync_bridge_pending': {'expires_at': '9999999999'}},
    'bridge-curated': {'sync_bridge_pending': {'expires_at': NOW.timestamp() + 300}, 'starred': True},
    'bridge-not-map': {'sync_bridge_pending': ['x']},
    'rule-discard-processing': {
        'status': 'processing',
        'relevance_decision': {'verdict': 'discard', 'decided_by': 'rule', 'reason': 'filler_only'},
    },
    'rule-discard-curated': {
        'folder_user_set': True,
        'relevance_decision': {'verdict': 'discard', 'decided_by': 'rule', 'reason': 'mic_check'},
    },
    'rule-discard-other-reason': {'relevance_decision': {'verdict': 'discard', 'decided_by': 'rule', 'reason': 'x'}},
    'rule-discard-by-model': {
        'relevance_decision': {'verdict': 'discard', 'decided_by': 'model', 'reason': 'filler_only'}
    },
    'below-floor-decision': {'relevance_decision': {'verdict': 'keep', 'reason': 'content_below_floor'}},
    'below-floor-curated': {'summary_blocked_reason': 'content_below_floor', 'has_photos': True},
    'below-floor-processing': {'summary_blocked_reason': 'content_below_floor', 'status': 'processing'},
    'settling-at-two-hours': {**SETTLING_MINIMUM, 'finished_at': ago(hours=2)},
    'settling-under-two-hours': {**SETTLING_MINIMUM, 'finished_at': ago(hours=2) + timedelta(microseconds=1)},
    'settling-historical-minimum': {**SETTLING_MINIMUM, 'structured': {'title_provenance': 'historical_minimum'}},
    'settling-projected': {**SETTLING_MINIMUM, 'record_projection_revision': 3},
    'settling-upload-failed': {**SETTLING_MINIMUM, 'record_upload_failed': True},
    'settling-processing': {**SETTLING_MINIMUM, 'status': 'processing'},
    'settling-finished-string': {**SETTLING_MINIMUM, 'finished_at': '2026-12-15T03:50:00Z'},
    'batch-at-sixty-seconds': {**SETTLING_BATCH, 'started_at': ago(minutes=11)},
    'batch-under-sixty-seconds': {**SETTLING_BATCH, 'started_at': ago(minutes=11) + timedelta(microseconds=1)},
    'batch-other-owner': {**SETTLING_BATCH, 'record_lane_owner': 'stream_v1'},
    'held-expired': {
        **SETTLING_MINIMUM,
        'sync_processing_hold': {'held': True, 'last_content_at': ago(hours=2)},
        'sync_relevance': 'keep',
        'has_content': True,
    },
    'held-zero-anchor': {
        **SETTLING_MINIMUM,
        'sync_processing_hold': {'held': True, 'last_content_at': 0},
        'sync_relevance': 'keep',
        'has_content': True,
    },
    'held-by-go-session': {**SETTLING_MINIMUM, **GO_SESSION},
    'held-by-go-session-live-row': {**SETTLING_MINIMUM, **GO_SESSION, 'sync_batch_session_id': 'conv-other'},
    'held-by-go-session-no-debt': {**SETTLING_MINIMUM, **GO_SESSION, 'summary_due_at': None},
    'held-by-bridge': {
        **SETTLING_MINIMUM,
        'sync_bridge_pending': {'target_id': 'conv-t', 'expires_at': NOW.timestamp() - 5},
        'sync_relevance': 'keep',
        'has_content': True,
    },
    'held-summarized': {
        **SETTLING_MINIMUM,
        'sync_processing_hold': {'held': True, 'last_content_at': ago(minutes=5)},
        'sync_relevance': 'keep',
        'has_content': True,
        'summary_completed_at': ago(minutes=1),
    },
    'held-flag-int': {
        **SETTLING_MINIMUM,
        'sync_processing_hold': {'held': 1, 'last_content_at': ago(minutes=5)},
        'sync_relevance': 'keep',
        'has_content': True,
    },
    'transcribing-episode-clock': {
        **{k: v for k, v in TRANSCRIBING.items() if k != 'home_transcription_deadline_at'},
        'episode_transcription_deadline_at': later(hours=1),
    },
    'transcribing-no-clock': {k: v for k, v in TRANSCRIBING.items() if k != 'home_transcription_deadline_at'},
    'transcribing-list-transcript': {**TRANSCRIBING, 'transcript_segments': [{'text': 'hi'}]},
    'transcribing-empty-list': {**TRANSCRIBING, 'transcript_segments': []},
    'transcribing-blob-transcript': {**TRANSCRIBING, 'transcript_segments': b'\x78\x9c'},
    'transcribing-sealed-transcript': {**TRANSCRIBING, 'transcript_segments': 'sealed-text'},
    'transcribing-structured-absent': {k: v for k, v in TRANSCRIBING.items() if k != 'structured'},
    'transcribing-structured-string': {**TRANSCRIBING, 'structured': 'x'},
}
TITLES = {
    'real': {'title': 'Budget'},
    'blank': {'title': '   '},
    'fallback': {'title': 'Discussion notes'},
    'numbered': {'title': 'discussion 4'},
    'fullwidth-number': {'title': 'Discussion ３'},
    'dashes': {'title': ' —… '},
    'processing': {'title': 'Processing…'},
    'new-moment': {'title': 'New moment at noon'},
    'mechanics': {'title': 'Transcript missing.'},
    'mechanics-bullet': {'title': '- audio is unavailable'},
    'mechanics-mid': {'title': 'Notes: missing from transcript'},
    'mechanics-unicode-edge': {'title': 'émissing from transcript'},
    'mechanics-digit-edge': {'title': '3missing from transcript'},
    'mechanics-gap': {'title': 'Audio gaps prevent a summary'},
    'mechanics-gap-word': {'title': 'Audio gaps prevent a summaryé'},
    'japanese': {'title': '文字起こしがありません'},
    'japanese-long': {'title': '音声がないため要約できません'},
    'meta': {'title': 'The speaker discusses plans'},
    'meta-episode': {'title': 'Episode notes will continue'},
    'number-title': {'title': 7},
    'overview': {'title': 'Discussion notes', 'overview': 'We chose Rust.'},
    'overview-flagged': {'title': 'Discussion notes', 'overview': 'Audio is missing.'},
    'overview-mixed': {'title': 'Discussion notes', 'overview': 'Audio is missing. We chose Rust.'},
    'overview-mixed-lower': {'title': 'Discussion notes', 'overview': 'Audio is missing. we chose Rust.'},
    'overview-cjk-split': {'title': 'Discussion notes', 'overview': '録音がありません。決定しました'},
    'overview-lines': {'title': 'Discussion notes', 'overview': 'Recording is pending\r\n-'},
    'overview-bullet-only': {'title': 'Discussion notes', 'overview': 'Audio is missing.\n•'},
    'gist': {'title': 'Discussion notes', 'gist': 'Plans for Q1'},
    'section': {'title': 'Discussion notes', 'sections': [{'heading': 'h', 'body_markdown': 'Ship it'}]},
    'section-flagged': {'title': 'Discussion notes', 'sections': [{'body_markdown': 'Transcription pending'}, 'x']},
    'action-items': {'title': 'Discussion notes', 'action_items': [{'description': 'x'}]},
    'events-empty': {'title': 'Discussion notes', 'events': []},
}
for key, structured in TITLES.items():
    EXTRAS[f'transcribing-title-{key}'] = {**TRANSCRIBING, 'structured': structured}
EXTRAS['transcribing-go-checkpoint'] = {**TRANSCRIBING, 'finished_at': ago(hours=3), 'go_recording_state': 'transcribing'}
EXTRAS['transcribing-blank-words'] = {**TRANSCRIBING, 'transcript_segments': [{'text': ' '}, 'x']}
EXTRAS['transcribing-projected'] = {**TRANSCRIBING, 'record_projection_revision': 1}
EXTRAS['transcribing-uniterable-transcript'] = {**TRANSCRIBING, 'transcript_segments': 7}
EXTRAS['transcribing-user-title-blank'] = {**TRANSCRIBING, 'user_title': ' '}
EXTRAS['truthy-recording-zero'] = {'recording': 0}
EXTRAS['truthy-recording-empty-string'] = {'recording': ''}
EXTRAS['truthy-deleted-string'] = {'deleted': 'yes'}
EXTRAS['truthy-discarded-empty-map'] = {'discarded': {}}
EXTRAS['truthy-photos-list'] = {**SETTLING_MINIMUM, 'photos': [{'id': 'p'}]}
EXTRAS['truthy-starred-false'] = {**SETTLING_MINIMUM, 'starred': False}
EXTRAS['capture-only-not-derived'] = {'v3_derived': False}
# Python raises TypeError on `unhashable in frozenset`: the request answers 500.
UNHASHABLE = {'kind': 'dict'}
EXTRAS['raise-provenance-dict'] = {**SETTLING_MINIMUM, 'structured': {'title_provenance': UNHASHABLE}}
EXTRAS['raise-provenance-list'] = {**SETTLING_MINIMUM, 'structured': {'title_provenance': ['server_minimum']}}
EXTRAS['raise-owner-batch'] = {**SETTLING_BATCH, 'record_lane_owner': UNHASHABLE}
EXTRAS['raise-owner-beside-minimum'] = {**SETTLING_MINIMUM, 'record_lane_owner': UNHASHABLE}
# home_titles.hidden_legacy_recording: batch rows from before Go checkpoints, long past settling.
for name, overlay in {
    'empty': {'structured': {}},
    'placeholder-title': {'structured': {'title': 'Discussion notes'}},
    'real-title': {'structured': {'title': 'Garden plans'}},
    'overview': {'structured': {'overview': 'We planned the garden.'}},
    'tasks-only': {'structured': {'action_items': [{'description': 'Buy seeds'}]}},
    'blank-words': {'structured': {}, 'transcript_segments': [{'text': ' '}]},
    'words': {'structured': {}, 'transcript_segments': [{'text': 'hello'}]},
    'projected': {'structured': {}, 'record_projection_revision': 1},
    'checkpoint': {'structured': {}, 'go_recording_state': 'transcribing'},
    'starred': {'structured': {}, 'starred': True},
    'photos': {'structured': {}, 'has_photos': True},
    'folder': {'structured': {}, 'folder_user_set': True},
    'in-progress': {'structured': {}, 'status': 'in_progress'},
}.items():
    EXTRAS[f'legacy-recording-{name}'] = {
        'record_lane_owner': 'batch_live_v1',
        'started_at': ago(days=3, minutes=5),
        'finished_at': ago(days=3),
        **overlay,
    }
# home_titles.expired_legacy_placeholder: still in progress, and the audio never came.
PLACEHOLDER = {
    'status': 'in_progress',
    'record_lane_owner': 'batch_live_v1',
    'has_content': False,
    'structured': {'title': '', 'overview': ''},
    'transcript_segments': [],
    'server_batch_audio_received': True,
    'episode_transcription_pending_at': ago(hours=25),
    'episode_transcription_deadline_at': ago(hours=23),
}
for name, overlay in {
    'expired': {},
    'sync-owner': {'record_lane_owner': 'batch_sync_v1'},
    'stream-owner': {'record_lane_owner': 'stream_v1'},
    'go-open': {'go_recording_state': 'open'},
    'go-transcribing': {'go_recording_state': 'transcribing'},
    'go-empty-state': {'go_recording_state': ''},
    'has-content': {'has_content': True},
    'unknown-content': {'has_content': None},
    'words': {'transcript_segments': [{'text': 'late speech'}]},
    'sealed-transcript': {'transcript_segments': b'\x78\x9c'},
    'title': {'structured': {'title': 'Garden plans'}},
    'placeholder-title': {'structured': {'title': 'Discussion notes'}},
    'structured-absent': {'structured': None},
    'starred': {'starred': True},
    'folder': {'folder_user_set': True},
    'photos': {'has_photos': True},
    'user-title': {'user_title': 'Keep'},
    'kept': {'sync_relevance_user_kept': True},
    'projected': {'record_projection_revision': 1},
    'partial': {'record_audio_partial': {'reason': 'tail'}},
    'upload-failed': {'record_upload_failed': True},
    'upload-sessions': {'record_upload_sessions': {'producer': {}}},
    'admitted': {'record_admitted_at': NOW.timestamp()},
    'queued': {'home_transcription_queue_observed_at': NOW.timestamp()},
    'locked': {'is_locked': True},
    'merged': {'sync_merged_into': 'survivor'},
    'revision': {'sync_content_revision': 1},
    'audio-start': {'server_batch_audio_start': 0},
    'audio-end': {'server_batch_audio_end': 0},
    'dead-letter': {'finalization_status': 'dead_letter'},
    'summary-owed': {'summary_due_at': NOW.timestamp()},
    'summary-output': {'summary_output_present': True},
    'summary-completed': {'summary_completed_at': ago(hours=1)},
    'no-clock': {'episode_transcription_pending_at': None},
    'newer-wait': {'home_transcription_pending_at': ago(hours=1)},
    'future-deadline': {'home_transcription_deadline_at': later(minutes=1)},
    'open-at-bound': {'episode_transcription_pending_at': ago(hours=24)},
    'open-under-bound': {'episode_transcription_pending_at': ago(hours=24) + timedelta(microseconds=1)},
    'closed-at-bound': {'server_batch_audio_closed': True, 'episode_transcription_pending_at': ago(hours=2)},
    'closed-under-bound': {
        'server_batch_audio_closed': True,
        'episode_transcription_pending_at': ago(hours=2) + timedelta(microseconds=1),
    },
    'never-received': {'server_batch_audio_received': False, 'episode_transcription_pending_at': ago(hours=3)},
}.items():
    EXTRAS[f'placeholder-{name}'] = {**PLACEHOLDER, **overlay}
EXTRAS['raise-owner-in-hold'] = {
    **SETTLING_MINIMUM,
    'started_at': None,
    'record_lane_owner': UNHASHABLE,
    'home_transcription_deadline_at': later(hours=1),
}
EXTRAS['raise-none-owner-unstarted'] = {**SETTLING_BATCH, 'started_at': None, 'record_lane_owner': UNHASHABLE}
EXTRAS['raise-none-owner-processing'] = {**SETTLING_BATCH, 'status': 'processing', 'record_lane_owner': UNHASHABLE}
EXTRAS['raise-none-provenance-old'] = {
    **SETTLING_MINIMUM,
    'finished_at': ago(hours=3),
    'structured': {'title_provenance': UNHASHABLE},
}
# A phone reads back its own upload by id; only a saved, wordless one becomes readable.
UPLOADED_DISCARD = {
    **REASONS['rule-discard'],
    'external_data': {'from_segments_client_session_id': 'session'},
}
EXTRAS['uploaded-rule-discard'] = UPLOADED_DISCARD
EXTRAS['uploaded-rule-discard-deleted'] = {**UPLOADED_DISCARD, 'deleted': True}
EXTRAS['uploaded-rule-discard-failed'] = {**UPLOADED_DISCARD, 'status': 'failed'}
EXTRAS['uploaded-rule-discard-processing'] = {**UPLOADED_DISCARD, 'status': 'processing'}
EXTRAS['uploaded-rule-discard-recording'] = {**UPLOADED_DISCARD, 'recording': True}
EXTRAS['uploaded-rule-discard-no-session'] = {
    **UPLOADED_DISCARD,
    'external_data': {'from_segments_client_session_id': None},
}
EXTRAS['uploaded-rule-discard-external-list'] = {**UPLOADED_DISCARD, 'external_data': ['session']}

EXTRA_OPTIONS = {k: OPTIONS[k] for k in ('none', 'presentation', 'include-discarded', 'show-held')}
DETAIL_INCLUDE = {'omitted': None, 'true': True, 'false': False}


def encode(value):
    if isinstance(value, datetime):
        return {'$t': value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')}
    if isinstance(value, bytes):
        return {'$b': base64.b64encode(value).decode()}
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        return {'$f': value}
    if isinstance(value, dict):
        return {k: encode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [encode(v) for v in value]
    raise TypeError(type(value))


def raises(call):
    """The oracle's verdict, or 'raises' where Python raises TypeError (a 500)."""
    try:
        return call()
    except TypeError:
        return 'raises'


def detail_visible(conversation, include):
    try:
        router._assert_detail_visible(conversation, include)
    except HTTPException as exc:
        assert exc.status_code == 404
        return False
    return True


def main(out):
    cases = []

    def visible(name, fields, options, origin):
        want = raises(lambda: conversations_db.is_visible_conversation(fields, **options))
        cases.append(
            {
                'case': name,
                'fn': 'visible',
                'origin': origin,
                'fields': encode(fields),
                'options': options,
                'want': want,
            }
        )

    for reason, overlay in REASONS.items():
        for option, options in OPTIONS.items():
            visible(f'visible-{reason}-{option}', row(overlay), options, 'reason-x-option')
    for extra, overlay in EXTRAS.items():
        for option, options in EXTRA_OPTIONS.items():
            visible(f'visible-{extra}-{option}', row(overlay), options, 'boundary')
    for reason, overlay in {**REASONS, **EXTRAS}.items():
        if overlay is None:
            continue
        for include, value in DETAIL_INCLUDE.items():
            fields = row(overlay)
            origin = 'reason-x-option' if reason in REASONS else 'boundary'
            cases.append(
                {
                    'case': f'detail-{reason}-{include}',
                    'fn': 'detail',
                    'origin': origin,
                    'fields': encode(fields),
                    'include_discarded': value,
                    'want': raises(lambda: detail_visible(fields, value)),
                }
            )
    scout_rows = {
        'none': {},
        'recording': {'recording': True},
        'home-hidden': {'home_hidden': 1},
        'deleted': {'deleted': True},
        'recording-and-home-hidden': {'recording': True, 'home_hidden': True},
        'recording-false': {'recording': False, 'deleted': None},
    }
    for label, overlay in scout_rows.items():
        for include_recordings in (False, True):
            for hide_home in (False, True):
                fields = row(overlay)
                scout = conversations_db._Scout(
                    sort_field='created_at', include_recordings=include_recordings, hide_home=hide_home
                )
                cases.append(
                    {
                        'case': f'scout-{label}-rec{int(include_recordings)}-home{int(hide_home)}',
                        'fn': 'scout',
                        'origin': 'reason-x-option',
                        'fields': encode(fields),
                        'options': {'include_recordings': include_recordings, 'hide_home': hide_home},
                        'want': scout.hidden(fields),
                    }
                )
    names = [c['case'] for c in cases]
    assert len(names) == len(set(names)), 'duplicate case names'
    doc = {'now': encode(NOW), 'cases': cases}
    with open(out, 'w', encoding='utf-8') as handle:
        json.dump(doc, handle, indent=1, ensure_ascii=False, sort_keys=True)
        handle.write('\n')
    by = {}
    for c in cases:
        key = (c['fn'], c['origin'], c['want'])
        by[key] = by.get(key, 0) + 1
    print(len(cases), sorted(by.items(), key=str))


if __name__ == '__main__':
    main(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cases.json'))
