"""A sealed recording can repeat its phone transcript as one final turn."""

from math import isfinite

import regex

from utils.batch_pipeline.record_upload_lines import landed_units
from utils.conversations.v3 import sync_repeats
from utils.conversations.v3.receipt_copy import ANCHOR
from utils.sync.capture_end import units_landed

# WORD supplies the existing word boundaries, not a list of characters we can discard.
# Keep every unmatched character except plain whitespace and word-final punctuation.
_TOKEN = regex.compile(rf'({sync_repeats.WORD.pattern})|[^ \t\r\n]')
_PUNCTUATION = regex.compile(r'[.,!?](?=[ \t\r\n]|\Z)')


def _words(line):
    # Compare what was heard, as planner.present_in does for a corrected line.
    text = line.get('original_text')
    if text is None:
        text = line['text']
    return [(match[1] is not None, match.group().lower()) for match in _TOKEN.finditer(_PUNCTUATION.sub('', text))]


def _timed(line):
    a, b = line.get('start'), line.get('end')
    return (
        line.get('audio_alignment') != 'unplaced'
        and all(type(t) in (int, float) and isfinite(t) for t in (a, b))
        and 0 <= a < b
    )


def already_shown(card, recording, stored, incoming):
    """Compare a whole phone session on one retained card. Never map speaker labels across scopes."""
    try:
        if (
            len(stored) < 2
            or not card.get('manual_end')
            # Recovering an outline can return a finished card to processing between builds.
            or card.get('status') not in ('completed', 'processing')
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
        end = 0
        heard = []
        for line in stored:
            if not _timed(line) or line['start'] < end or line.get('deleted') or line.get('hidden'):
                return False
            left, end = line['start'], line['end']
            overlap = min(end, incoming['end']) - max(left, incoming['start'])
            if overlap < 0.9 * (end - left):
                return False
            words = _words(line)
            if not any(is_word for is_word, _ in words):
                return False
            heard.extend(words)
        if sum(is_word for is_word, _ in heard) < ANCHOR or heard != _words(incoming):
            return False
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return False
    # A concurrent change to the source invalidates this decision, even when only speech moved.
    recording['_v3_exact_capture_input'] = True
    return True
