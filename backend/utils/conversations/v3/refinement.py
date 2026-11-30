"""Conservative merge-only refinement over already published v3 claims."""

from copy import deepcopy
from datetime import timedelta
import json
from typing import Any

from utils.conversations.smart_merge_policy import user_managed
from utils.conversations.summary_selection import render_sections_markdown
from utils.conversations.v3 import planner, policy
from utils.open_loops.extraction import OPEN_LOOP_EXTRACTIONS_FIELD
from utils.sync import capture_end


def _eligible(row):
    return (
        row.get('v3_derived')
        and row.get('status') == 'completed'
        and row.get('started_at')
        and row.get('finished_at')
        and row.get('summary_covers_through')
        and row['summary_covers_through'] >= row['finished_at']
        and row.get('kind') in {'conversation', 'voice_work'}
        and row.get('visibility', 'private') == 'private'
        and not row.get('home_hidden')
        and not user_managed(row)
        and not (row.get('structured') or {}).get('note_claims')
        and row.get('finalization_status') != 'dead_letter'
        and not any(
            row.get(key)
            for key in (
                'deleted',
                'recording',
                'discarded',
                'dream_duplicate_of',
                'summary_retryable',
                'manual_end',
                'backfilled',
                'v3_backfill_run',
                'v3_unlocked',
                'v3_process_pending',
                'v3_process_failed',
                'v3_created_pending',
                'sync_merged_into',
                'v3_claims_transferred_to',
                'external_data',
                'user_corrections',
                'apps_results',
                'episode_id',
                'client_processing',
                'folder_id',
                'photos',
            )
        )
    )


def _segment_key(segment, start, end):
    return segment.get('id'), start, end, segment.get('text')


def _offset(seconds):
    return timedelta(seconds=float(seconds or 0))


def _absolute(row, segment):
    start = row['started_at'] + _offset(segment.get('start'))
    return start, max(start, row['started_at'] + _offset(segment.get('end')))


def _owned_claims(rows, recordings):
    owners = {row['id'] for row in rows}
    claims = {}
    for row in rows:
        source_ids = set(row.get('v3_recording_ids') or ())
        if not source_ids or any(
            piece['recording_id'] not in source_ids for piece in row.get('recording_pieces') or ()
        ):
            return None
        for rid in sorted(source_ids):
            recording = recordings.get(rid)
            if not recording or recording.get('deleted') or recording.get('sync_merged_into'):
                return None
            if recording.get('is_locked') or (
                recording.get('data_protection_level') == 'enhanced' and row.get('data_protection_level') != 'enhanced'
            ):
                return None
            if not any(claim['conversation_id'] == row['id'] for claim in recording.get('claims') or ()):
                return None
            claims[rid] = [claim for claim in recording.get('claims') or () if claim['conversation_id'] in owners]
    for rid, recording in recordings.items():
        for claim in recording.get('claims') or ():
            if claim['conversation_id'] in owners and claim not in claims.get(rid, ()):
                return None
    return claims


def _union_claims(claims):
    union = []
    for start, end in sorted({(claim['start'], claim['end']) for claim in claims}):
        # Keep touching spans separate: a gap may be zero, but a boundary can
        # still exist between two distinct ranges of the same recording.
        if union and start < union[-1]['end']:
            union[-1]['end'] = max(end, union[-1]['end'])
        else:
            union.append({'start': start, 'end': end})
    return union


def _merged_row(rows, claims):
    winner = rows[0]
    merged = deepcopy(winner)
    sections: list[dict[str, Any]] = []
    segments = {}
    files = {}
    pieces = []
    for row in rows:
        for segment in row['transcript_segments']:
            start, end = _absolute(row, segment)
            segments.setdefault(
                _segment_key(segment, start, end),
                {
                    **segment,
                    'start': (start - winner['started_at']).total_seconds(),
                    'end': (end - winner['started_at']).total_seconds(),
                },
            )
        for file in row.get('audio_files') or ():
            files.setdefault(file['id'], file)
        pieces.extend(row.get('recording_pieces') or ())
    for row in rows:
        structured = row['structured']
        row_sections = structured.get('sections') or []
        overview = structured.get('overview')
        if (
            isinstance(overview, str)
            and overview.strip()
            and overview.strip() != render_sections_markdown(row_sections)
        ):
            sections.append({'heading': structured.get('title') or '', 'body_markdown': overview})
        sections.extend(row_sections)
        if row is winner:
            continue
        for field in ('action_items', 'events', 'participants', 'insights'):
            current = list(merged['structured'].get(field) or ())
            for item in structured.get(field) or ():
                if item not in current:
                    current.append(item)
            if current:
                merged['structured'][field] = current
    merged['structured']['sections'] = sections
    merged['structured']['overview'] = render_sections_markdown(sections)
    end = max(row['finished_at'] for row in rows)
    merged.update(
        finished_at=end,
        summary_covers_through=end,
        transcript_segments=sorted(segments.values(), key=lambda segment: segment['start']),
        recording_pieces=planner.nonoverlapping_pieces(pieces),
        audio_files=list(files.values()),
        v3_recording_ids=list(claims),
        sync_content_revision=int(winner.get('sync_content_revision') or 0) + 1,
        _v3_claims={rid: _union_claims(spans) for rid, spans in claims.items()},
        v3_refined=True,
        _v3_absorbed=[row['id'] for row in rows[1:]],
    )
    return merged


def candidate(windows, existing, recordings):
    """Return one fully covered refinement, or leave the ordinary projection intact."""
    eligible = sorted(
        (row for row in existing.values() if _eligible(row)),
        key=lambda row: (row['started_at'], row['id']),
    )
    if len(eligible) < 2:
        return None
    for index, window in enumerate(windows):
        if not window['finished'] or window.get('manual_end'):
            continue
        left = window['lines'][0]['start']
        right = max(line['end'] for line in window['lines'])
        rows = [
            row
            for row in eligible
            if left <= row['started_at'] and row['finished_at'] <= right and row['kind'] == window['kind']
        ]
        # Bound one atomic refinement per pass. Additional candidates stay intact.
        if not 2 <= len(rows) <= 8 or any(
            row.get('v3_open_locked') or row.get(OPEN_LOOP_EXTRACTIONS_FIELD) for row in rows[1:]
        ):
            continue
        members = {row['id'] for row in rows}
        if any(
            row['id'] not in members
            and not row.get('deleted')
            and row.get('started_at')
            and row.get('finished_at')
            and left < row['finished_at']
            and row['started_at'] < right
            for row in existing.values()
        ):
            continue
        flags = ('data_protection_level', 'private_cloud_sync_enabled', 'uses_custom_stt')
        if any(row.get(flag) != rows[0].get(flag) for row in rows[1:] for flag in flags):
            continue
        # A user overview edit deletes generated sections. Older edits have no
        # separate provenance marker, so preserve sectionless cards in place.
        if any(
            not isinstance(row.get('structured'), dict)
            or not isinstance(row['structured'].get('sections'), list)
            or not row['structured']['sections']
            or not row.get('transcript_segments')
            for row in rows
        ):
            continue
        claims = _owned_claims(rows, recordings)
        if claims is None:
            continue
        if any(span['start'] < left or right < span['end'] for spans in claims.values() for span in spans):
            continue
        # The outline must cover every published segment, and no novel speech.
        # A shifted or edited line is left to ordinary, fixed-boundary projection.
        previous = {
            _segment_key(segment, *_absolute(row, segment)) for row in rows for segment in row['transcript_segments']
        }
        proposed = {_segment_key(line['segment'], line['start'], line['end']) for line in window['lines']}
        if proposed != previous or any(
            not any(
                claim['start'] <= line['start'] and line['end'] <= claim['end']
                for claim in claims.get(line['conversation_id'], ())
            )
            for line in window['lines']
        ):
            continue
        merged = _merged_row(rows, claims)
        # Leave headroom for encoding and indexing. An optional refinement must
        # not make an otherwise healthy owner exceed a Firestore document limit.
        if len(json.dumps(merged, default=str).encode()) <= 384 * 1024:
            return index, merged
    return None


def _recovery_eligible(row):
    """Whether an already-published card can be reunited when a delayed sealed-batch unit lands."""
    return (
        row.get('v3_derived')
        and row.get('status') in {'in_progress', 'processing', 'completed'}
        and row.get('started_at')
        and row.get('finished_at')
        and row.get('kind') in {'conversation', 'voice_work'}
        and row.get('visibility', 'private') == 'private'
        and not user_managed(row)
        and not (row.get('structured') or {}).get('note_claims')
        and row.get('finalization_status') != 'dead_letter'
        and (
            not row.get('home_hidden')
            or row.get('home_hidden_reason') in {'below_word_minimum', 'wearer_recognition_uncertain'}
        )
        and not any(
            row.get(key)
            for key in (
                'deleted',
                'recording',
                'discarded',
                'dream_duplicate_of',
                'manual_end',
                'backfilled',
                'v3_backfill_run',
                'sync_merged_into',
                'v3_claims_transferred_to',
                'external_data',
                'user_corrections',
                'apps_results',
                'episode_id',
                'client_processing',
                'folder_id',
                'photos',
            )
        )
    )


def batch_recovery_candidates(windows, existing, recordings, *, ownership, exclude=()):
    """Return ``(window_index, winner, absorbed_ids)`` for sealed-batch cards bridged by recovered units.

    When a sealed live batch's settlement wait expires before a delayed unit lands, the partial projection
    publishes separate locked cards on either side of the missing unit (or omits a missing tail unit).
    Once the delayed unit recovers and the outline plans one window across those cards, this helper
    reunites them into the surviving card and absorbs the redundant splits — only when newly landed,
    unowned lines from a closed live seal actually bridge every gap (or extend a locked tail).
    """
    if not existing or not recordings:
        return []
    excluded = set(exclude)
    flags = ('data_protection_level', 'private_cloud_sync_enabled', 'uses_custom_stt')
    results = []
    total_donors = 0
    for index, window in enumerate(windows):
        lines = window.get('lines') or ()
        if window.get('manual_end') or not lines:
            continue
        sealed_rids = {
            rid
            for rid in {line['conversation_id'] for line in lines}
            if rid in recordings and capture_end.closed_live_seal(recordings[rid])
        }
        if not sealed_rids:
            continue
        left = lines[0]['start']
        right = max(line['end'] for line in lines)
        if right - left > policy.CARD_CAP:
            continue
        # Never bridge across a user-deleted tombstone.
        if any(
            row.get('deleted')
            and not (row.get('v3_refined') and row.get('v3_claims_transferred_to'))
            and row.get('started_at')
            and row.get('finished_at')
            and left < row['finished_at']
            and row['started_at'] < right
            for row in existing.values()
        ):
            continue
        rows = sorted(
            (
                row
                for row in existing.values()
                if not row.get('deleted')
                and not (row.get('v3_refined') and row.get('v3_claims_transferred_to'))
                and row.get('started_at')
                and row.get('finished_at')
                and left < row['finished_at']
                and row['started_at'] < right
            ),
            key=lambda row: (row['started_at'], row['id']),
        )
        if not 1 <= len(rows) <= 8:
            continue
        if any(
            row['id'] in excluded
            or not _recovery_eligible(row)
            or row['started_at'] < left
            or row['finished_at'] > right
            or not (set(row.get('v3_recording_ids') or ()) & sealed_rids)
            for row in rows
        ):
            continue
        if window.get('title'):
            if any(row['kind'] != window['kind'] for row in rows):
                continue
        elif len({row['kind'] for row in rows}) != 1:
            continue
        if any(row.get(flag) != rows[0].get(flag) for row in rows[1:] for flag in flags):
            continue
        claims = _owned_claims(rows, recordings)
        if claims is None:
            continue
        if any(span['start'] < left or right < span['end'] for spans in claims.values() for span in spans):
            continue
        members = {row['id'] for row in rows}
        owners = [ownership.owner_of(line) for line in lines]
        if any(owner is not None and owner['id'] not in members for owner in owners):
            continue
        owned_ids = {owner['id'] for owner in owners if owner is not None}
        if owned_ids != members:
            continue
        unowned_sealed = [
            line for line, owner in zip(lines, owners) if owner is None and line['conversation_id'] in sealed_rids
        ]
        if not unowned_sealed:
            continue
        if len(rows) == 1:
            winner = rows[0]
            if planner.is_unlocked(winner):
                continue
            winner_sealed = sealed_rids & set(winner.get('v3_recording_ids') or ())
            if not any(
                line['conversation_id'] in winner_sealed and line['end'] > winner['finished_at']
                for line in unowned_sealed
            ):
                continue
            donors = []
        else:
            # Every consecutive split must be bridged by newly landed unowned sealed-batch speech.
            if not all(
                any(
                    line['end'] > prev_row['finished_at'] and line['start'] < next_row['started_at']
                    for line in unowned_sealed
                )
                for prev_row, next_row in zip(rows, rows[1:])
            ):
                continue
            winner = next((row for row in rows if not row.get('home_hidden')), rows[0])
            donors = [row for row in rows if row['id'] != winner['id']]
            if any(row.get('v3_open_locked') or row.get(OPEN_LOOP_EXTRACTIONS_FIELD) for row in donors):
                continue
        if total_donors + len(donors) > 8:
            break
        total_donors += len(donors)
        results.append((index, winner, [row['id'] for row in donors]))
    return results
