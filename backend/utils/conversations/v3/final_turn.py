"""A sealed recording can repeat its phone transcript as one final turn."""

from datetime import datetime, timedelta
from math import isfinite

from utils.batch_pipeline.record_upload_lines import landed_units
from utils.conversations.home_titles import summary_owed
from utils.conversations.summary_delivery import present
from utils.conversations.v3 import policy, quality_guards
from utils.conversations.v3.receipt_copy import ANCHOR
from utils.sync.capture_end import units_landed


def _words(line):
    # Compare what was heard, as planner.present_in does for a corrected line.
    text = line.get('original_text')
    return (line['text'] if text is None else text).split()


def _has_word(piece):
    return any(c.isalnum() for c in piece)


def _same_piece(left, right, previous):
    if left == right:
        return True
    if len(left) < len(right):
        left, right = right, left
    if len(left) == len(right) + 1 and left[-1] in '.,!?' and left[-2].isalpha():
        left = left[:-1]
    if left == right:
        return True
    # Only a reversible initial case change. Avoid units after numbers and mixed-case abbreviations.
    return (
        left[1:] == right[1:]
        and left[0].isalpha()
        and left[0].swapcase() == right[0]
        and right[0].swapcase() == left[0]
        and not any(c.isupper() for c in left[1:])
        and not any(c.isdigit() for c in previous)
    )


def _person(line):
    return ('wearer',) if line.get('is_user') else line.get('person_id')


def _timed(line):
    a, b = line.get('start'), line.get('end')
    return (
        line.get('audio_alignment') != 'unplaced'
        and all(type(t) in (int, float) and isfinite(t) for t in (a, b))
        and 0 <= a < b
    )


def _notes_settled(card, stored):
    # A normal append can be what restarts notes after a failed transcription.
    covers = card.get('summary_covers_through')
    structured = card.get('structured') or {}

    def has_text(body):
        return isinstance(body, str) and _has_word(body)

    return (
        card.get('status') == 'completed'
        and card.get('tile_state') == 'done'
        and card.get('v3_notes_written') is True
        and present(structured)
        and (
            has_text(structured.get('overview'))
            or any(has_text(section.get('body_markdown')) for section in structured.get('sections') or [])
        )
        and not summary_owed(card)
        and isinstance(covers, datetime)
        # A prior identical pass can extend the card past the last stored phone word.
        and covers >= card['started_at'] + timedelta(seconds=stored[-1]['end'])
        and not policy.transcription_failed(card)
        and not any(
            card.get(key)
            for key in (
                'v3_process_failed',
                'v3_process_failure_reason',
                'v3_process_attempts',
                'v3_process_pending',
                'v3_process_retry_after',
                'v3_process_started_at',
                'summary_retryable',
            )
        )
    )


def already_shown(card, recording, stored, incoming, guarded=True):
    """Compare a whole phone session on one retained card. Never map speaker labels across scopes."""
    try:
        if (
            len(stored) < 2
            or not card.get('manual_end')
            or not _notes_settled(card, stored)
            or card.get('v3_recording_ids') != [recording['id']]
            or stored != card.get('transcript_segments')
            or any(
                r.get(k)
                for r in (card, recording)
                for k in ('deleted', 'discarded', 'deleted_spans', 'sync_merged_into', '_v3_unreadable')
            )
            or landed_units(card) is None
            or recording.get('recording') is not True
            or recording.get('status') != 'completed'
            or recording.get('record_lane_owner') != 'batch_live_v1'
            or recording.get('sync_live_target') is not True
            or not recording.get('sync_batch_session_id')
            or recording.get('sync_batch_session_revision') != len(stored)
            or recording.get('sync_content_revision') != 2
            or recording.get('record_projection_revision') != 1
            or recording.get('record_audio_closed') is not True
            or recording.get('record_audio_partial')
            or recording.get('record_upload_failed')
            or recording.get('finalization_status') == 'dead_letter'
            or recording.get('record_upload_sessions')
            or not units_landed(recording)
            or {c['conversation_id'] for c in recording['claims']} != {card['id']}
        ):
            return False
        (source,) = recording['transcript_segments']
        if (
            incoming['id'] != source['id']
            or incoming['text'] != source['text']
            or incoming.get('original_text') is not None
            or not source.get('speaker_id_scope')
            or landed_units(recording) != {source['speaker_id_scope']}
            or not _timed(incoming)
        ):
            return False
        people = {_person(incoming)}
        end = 0
        heard = []
        for line in stored:
            if not _timed(line) or line['start'] < end or line.get('deleted') or line.get('hidden'):
                return False
            people.add(_person(line))
            left, end = line['start'], line['end']
            overlap = min(end, incoming['end']) - max(left, incoming['start'])
            if overlap < 0.9 * (end - left):
                return False
            words = _words(line)
            if not any(map(_has_word, words)):
                return False
            heard.extend(words)
        if len(people - {None, ''}) > 1:
            return False
        final = _words(incoming)
        if sum(map(_has_word, heard)) < ANCHOR or len(heard) != len(final):
            return False
        previous = ''
        for old, new in zip(heard, final):
            if not _same_piece(old, new, previous):
                return False
            previous = old
        if guarded:
            # A trim or removal could leave the final turn as the only copy of those words.
            projected, _ = quality_guards.project_segments(
                stored, language=recording.get('language'), resolution=card.get('speaker_resolution')
            )
            if projected != card['transcript_segments']:
                return False
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return False
    # A concurrent change to the source invalidates this decision, even when only speech moved.
    recording['_v3_exact_capture_input'] = True
    return True
