"""Decode stored v3 snapshots and encode the planned rows written by ``commit_projection``.

One codec for the commit and the size check before it (``utils/conversations/v3/size_check``). A row that
check sized carries its encoding in ``CHECKED_ENCODING``, and the commit writes exactly those bytes.
"""

from typing import Any

from database import (
    conversations,
    conversations_v3_collisions as collisions,
    home_visibility_index,
    transcript_multipart,
    transcript_part_retirement,
)
from utils.conversations.v3 import Conflict
from utils.open_loops.extraction import OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, OPEN_LOOP_EXTRACTIONS_FIELD

# Transient (``_v3_``): the encoded document a row was checked as, and the speaker-storage fallback outcomes its
# quiet encode did not report (reported once its write lands, ``report_written``); never stored themselves.
CHECKED_ENCODING = '_v3_checked_encoding'
SUPPRESSED = '_v3_suppressed_outcomes'


DEFERRED_PARTS = '_v3_deferred_multipart_snapshot'


def decode_row(uid, snapshot, *, data=None, defer_multipart=False, replay=None) -> dict[str, Any] | None:
    data = (snapshot.to_dict() or {}) if data is None else data
    if not snapshot.exists:
        return None
    data.setdefault('id', snapshot.id)
    # One token per stored field, taken before decoding: a lost commit names the fields that changed.
    loaded_fields = collisions.fingerprint(data)
    raw_transcript = data.get('transcript_segments')
    multipart = transcript_multipart.is_multipart(raw_transcript)
    if multipart and replay is not None:
        segments = replay
        data = {**data, 'transcript_segments': replay}
    elif multipart and defer_multipart:
        # Keep the captured row revision. The planner first determines
        # whether the stored transcript can participate in this pass.
        data = {key: value for key, value in data.items() if key != 'transcript_segments'}
        segments = []
    elif (
        raw_transcript
        and data.get('transcript_segments_compressed')
        and (
            isinstance(raw_transcript, bytes)
            or (isinstance(raw_transcript, str) and data.get('data_protection_level') == 'enhanced')
        )
    ):
        # Keep the authenticated, unrevealed JSON for the normal reader. Its timed sidecar and privacy
        # filters must still run on the original segment fields. A strict read also reports rejected sidecars.
        from utils.conversations.speaker_grouping_storage import FIELD, reveal_segments

        segments = conversations.decode_transcript_segments_blob(uid, raw_transcript, True, require_decryption=True)
        if any(isinstance(segment, dict) and FIELD in segment for segment in segments):
            reveal_segments([dict(segment) if isinstance(segment, dict) else segment for segment in segments], uid)
        data = {**data, 'transcript_segments': segments}
    else:
        segments = conversations.decode_transcript_segments_verified(
            uid, raw_transcript or [], bool(data.get('transcript_segments_compressed'))
        )
    data = conversations.prepare_conversation_for_read(data, uid)
    if data is None:
        raise Conflict('recording_decode_unavailable')
    # The strict decode only proves the stored transcript is readable. Projection reads the hydrated
    # segments, which carry manual speaker corrections and the recurring-voice privacy filter.
    if not isinstance(data.get('transcript_segments'), list):
        data['transcript_segments'] = segments
    if multipart:
        data[transcript_multipart.PRIOR_FIELD] = raw_transcript
        if defer_multipart:
            data[DEFERRED_PARTS] = (snapshot, transcript_multipart.current_read_deadline())
    data['_v3_revision'] = snapshot.update_time
    data[collisions.FIELDS_KEY] = loaded_fields
    return data


def encode_row(uid, row, prior=None, *, allow_offload=True):
    """The stored document ``commit_projection`` writes for a planned row (``prior``: its stored copy)."""
    clean = {k: v for k, v in row.items() if not k.startswith('_v3_') and k != 'updated_at'}
    # A prior row carries its stored open-loop extractions as the protected blob (the read
    # path never decodes them); the codec accepts only the decoded object.
    blob = clean.pop(OPEN_LOOP_EXTRACTIONS_FIELD, None)
    marker = clean.pop(OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, None)
    level = clean.get('data_protection_level') or 'standard'
    encoded = conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage] -- reuse the authoritative encryption codec
        clean, uid, level, allow_offload=allow_offload
    )
    if blob:
        prior_level = (prior or {}).get('data_protection_level') or 'standard'
        if marker and prior_level == level:
            encoded[OPEN_LOOP_EXTRACTIONS_FIELD] = blob
            encoded[OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD] = marker
        else:
            retained = conversations.decode_open_loop_extractions(uid, blob, bool(marker))
            encoded.update(
                conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage]
                    {OPEN_LOOP_EXTRACTIONS_FIELD: retained}, uid, level
                )
            )
    return home_visibility_index.stamp(encoded)


# Firestore's hard limits: a 1,048,487-byte property and a 1 MiB document.
HARD_FIELD_LIMIT = 1_048_487
HARD_DOCUMENT_LIMIT = 1024 * 1024
# Only this module's refusal says it: Firestore's own size message names no field (the park log tells them apart).
ESTIMATE_MARK = 'largest field'


def report_written(rows, written):
    """After a successful write: the fallback telemetry the writer would have emitted for each checked payload."""
    from utils.conversations import speaker_grouping_storage

    for row in rows:
        if row['id'] in written and CHECKED_ENCODING in row and row.get(SUPPRESSED):
            speaker_grouping_storage.report(row[SUPPRESSED])


def staged_sizes(data, path):
    """(largest field value bytes, document bytes) of a payload as Firestore stores it (storage-size rules)."""
    from utils.firestore_document_size import estimate_firestore_document_bytes, estimate_firestore_value_bytes

    largest = max((estimate_firestore_value_bytes(value) for value in data.values()), default=0)
    return largest, estimate_firestore_document_bytes(data, path)


def guard_staged(data, path):
    """Refuse, before it is sent, a staged write Firestore would reject for size, the same way Firestore does.

    The error is Firestore's ``InvalidArgument`` with its document-size message naming the document, so the caller
    parks exactly as on a real rejection.
    """
    guard_sizes(*staged_sizes(data, path), path)


def guard_sizes(field, document, path):
    """Apply the same refusal to a staged payload or its already measured inline sizes."""
    from google.api_core.exceptions import InvalidArgument

    if field > HARD_FIELD_LIMIT or document > HARD_DOCUMENT_LIMIT:
        name = f'projects/-/databases/(default)/documents/{path}'  # Firestore's own message, which callers parse
        raise InvalidArgument(
            f"Document '{name}' cannot be written because its size ({document} bytes, {ESTIMATE_MARK} {field} bytes) "
            'exceeds the maximum allowed size'
        )


def guard_patch(stored, patch, path):
    """``guard_staged`` for a patch to a document Firestore already holds. True when the estimate stood aside.

    The estimate follows Firestore's documented sizes, and Firestore stores recordings it puts up to 5% over
    the limit (#27655). A stored copy that is itself over shows the estimate cannot judge a patch to it:
    Firestore decides, and its own rejection parks the pass exactly as this one does.
    """
    merged = {**stored, **patch}
    field, document = staged_sizes(merged, path)
    if field <= HARD_FIELD_LIMIT and document <= HARD_DOCUMENT_LIMIT:
        return False
    field, document = staged_sizes(stored, path)
    if field <= HARD_FIELD_LIMIT and document <= HARD_DOCUMENT_LIMIT:
        guard_staged(merged, path)
    return True


def multipart_budget(uid, row):
    # Preserve the original size quarantine when a locked inline row cannot split or its tail is too big.
    if sizes := row.get(transcript_multipart.DOCUMENT_OVERFLOW):
        field, document = sizes
        guard_sizes(field, document, f"users/{uid}/conversations/{row['id']}")
    return Conflict('v3_multipart_budget')


def closed_candidate(row, prior, recordings):
    """Restrict the closed pilot to the same existing sources and exact claimed spans."""
    if (
        not transcript_multipart.closed_card(row)
        or not transcript_multipart.closed_card(prior)
        or transcript_multipart.has_recurring_links(row)
    ):
        return False
    if prior.get(transcript_multipart.PRIOR_FIELD) is None and (
        prior.get('transcript_parts_present')
        or not row.get(transcript_multipart.DOCUMENT_OVERFLOW)
        or row.get(CHECKED_ENCODING) is None
    ):
        return False
    sources = row.get('v3_recording_ids')
    if not sources or sources != prior.get('v3_recording_ids'):
        return False
    for rid in sources:
        source = recordings.get(rid) or {}
        if not closed_source(source):
            return False
        old = [claim for claim in source.get('claims') or () if claim.get('conversation_id') == row['id']]
        spans = row.get('_v3_claims', {}).get(rid, [{'start': row.get('started_at'), 'end': row.get('finished_at')}])
        if not old or old != [{'conversation_id': row['id'], **span} for span in spans]:
            return False
    return True


def closed_source(source):
    return bool(
        source
        and source.get('recording') is True
        and not source.get('_v3_unreadable')
        and not source.get('_v3_size_held')
        and transcript_multipart.closed_private(source)
    )


def stage_multipart(uid, row, prior, encoded):
    """Stage immutable transcript writes and report whether this publication tracks parts."""
    stored_multipart = prior.get(transcript_multipart.PRIOR_FIELD)
    tracked = prior.get(transcript_part_retirement.TRACKED_FIELD)
    retired_or_live_parts = stored_multipart is not None or prior.get('transcript_parts_present')
    try:
        previous_live = transcript_part_retirement.live_ids(stored_multipart, cid=row['id'])
        if retired_or_live_parts and tracked != transcript_part_retirement.live_fingerprint(previous_live):
            raise Conflict('v3_multipart_budget')
        candidate = transcript_multipart.prepare_write(uid, row, prior, encoded)
        following = candidate['manifest'] if candidate is not None else encoded.get('transcript_segments')
        next_live = (
            transcript_part_retirement.live_ids(following, cid=row['id']) if candidate or tracked else frozenset()
        )
    except transcript_multipart.InvalidMultipartTranscript as error:
        raise multipart_budget(uid, row) from error
    if candidate is not None:
        encoded[transcript_multipart.STAGED_FIELD] = candidate
    if candidate is not None or tracked:
        encoded[transcript_part_retirement.TRACKED_FIELD] = transcript_part_retirement.live_fingerprint(next_live)
    retiring = previous_live - next_live
    if retiring:
        encoded[transcript_part_retirement.PLANNED_FIELD] = sorted(retiring)
    return candidate is not None or bool(tracked)
