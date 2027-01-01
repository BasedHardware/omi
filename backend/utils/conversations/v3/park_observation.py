"""Background park evidence from the loaded projection only."""

from datetime import datetime, timedelta

from utils.conversations.v3 import policy


def recent_speech(recordings, now):
    return speech_finish(recordings, now, minimum_age=timedelta(hours=2)) is not None


def speech_finish(recordings, now, *, minimum_age=None):
    for row in recordings.values():
        end = row.get('finished_at')
        if (
            policy.builder_eligible(row)
            and row.get('v3_pending')
            and row.get('status') == 'completed'
            and not row.get('claims')
            and not row.get('deleted_spans')
            and isinstance(end, datetime)
            and end.tzinfo is not None
            and timedelta(0) <= now - end <= timedelta(days=7)
            and (minimum_age is None or now - end > minimum_age)
            and any(
                isinstance(segment, dict)
                and isinstance(segment.get('text'), str)
                and any(char.isalnum() for char in segment['text'])
                for segment in row.get('transcript_segments') or ()
            )
        ):
            return end
    return None


def rejected_kind(reason, commit, doc, indirect):
    if reason == 'request_too_large':
        return 'request_too_large'
    if reason != 'document_too_large':
        return None
    if indirect:
        return 'indirect_dependency'
    if commit and doc:
        sources, existing, planned = commit
        if doc in sources:
            return 'source'
        if existing.get(doc, {}).get('v3_derived') or any(row.get('id') == doc for row in planned):
            return 'derived_card'
    return 'unknown'
