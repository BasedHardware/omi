"""Publication-time source fences for slow voice teaching (person and owner)."""

from typing import Any, List, Mapping, Optional, Sequence, Tuple

from database import conversation_tombstones, recording_cuts, transcript_pointer
from utils.owner_voice_evidence import authorized_owner_segments
from utils.speaker_learning_policy import authorized_teaching_segments

_UNAVAILABLE = ('deleted', 'v3_audio_erased', 'v3_audio_purge_pending')
TEACHING_STATE_FIELDS = (*_UNAVAILABLE, 'discarded', 'is_locked')
RECORDING_FIELDS = ('claims', 'deleted_spans', recording_cuts.SEND_BLOCKED)


def recording_snapshot(row):
    return {key: row.get(key) for key in RECORDING_FIELDS}


def same_recording(row, checked):
    current = recording_snapshot(row)
    if current == checked:
        return True
    if any(current[key] != checked[key] for key in ('deleted_spans', recording_cuts.SEND_BLOCKED)):
        return False

    # An open conversation can extend its last interval as speech arrives. Preserve every earlier boundary.
    def intervals(snapshot):
        return sorted(snapshot['claims'] or [], key=lambda c: (c['start'], c['end'], c['conversation_id']))

    before, after = intervals(checked), intervals(current)
    if not before or not after or before[:-1] != after[:-1]:
        return False
    last = before[-1]
    return after[-1]['end'] > last['end'] and after[-1] == {**last, 'end': after[-1]['end']}


def publication_fields(row) -> dict[str, Any]:
    # Versioned sources also bind the absence of any recording fields.
    if row.get('updated_at') is None and not any(key in row for key in RECORDING_FIELDS):
        return {}
    return {'checked_recording': recording_snapshot(row)}


def source_deleted(client, uid, conversation_id, row, *, transaction=None):
    spans = [*(row.get('deleted_spans') or []), *(row.get(recording_cuts.SEND_BLOCKED) or [])]
    covered = {span.get('conversation_id') for span in spans}
    claims = {claim['conversation_id'] for claim in row.get('claims') or []}
    return any(
        conversation_tombstones.deletion_of(client, uid, cid, transaction=transaction) is not None
        for cid in sorted({conversation_id} | (claims - covered))
    )


def _unavailable(raw):
    return any(raw.get(key) for key in _UNAVAILABLE)


def refuses_teaching(raw) -> bool:
    """True when a stored row's state rules out teaching. Shared by the check before a send and by publication.

    A row with none of these fields may teach. Callers handle a missing row.
    """
    return any(raw.get(key) for key in TEACHING_STATE_FIELDS)


def present_segments(raw, segments):
    """Project positions so surviving segments retain their original speaker evidence."""
    from database.conversation_disclosure import project_intervals

    if _unavailable(raw):
        return None
    if recording_cuts.shows_deletion(raw):
        indexed = [dict(s, id=i) for i, s in enumerate(segments)]
        spans = [*(raw.get('deleted_spans') or []), *(raw.get(recording_cuts.SEND_BLOCKED) or [])]
        visible = project_intervals({**raw, 'transcript_segments': indexed}, spans).row
        if not visible:
            return None
        segments = [segments[s['id']] for s in visible['transcript_segments']]
    return segments


def current_source(
    transaction: Any,
    user_ref: Any,
    uid: str,
    conversation_id: str,
    generation: Optional[int],
    *,
    require_whole=False,
    cut_ids=None,
    publication_client=None,
    checked_recording=None,
) -> Optional[Tuple[List[Mapping[str, Any]], Mapping[str, Any]]]:
    """The conversation's (segments, receipt) as of this transaction, or None when it may no longer teach."""
    # Deferred codec import breaks users -> this module -> conversations -> storage -> users.
    from database.conversations import decode_transcript_segments_verified, decode_manual_speaker_assignments

    raw = user_ref.collection('conversations').document(conversation_id).get(transaction=transaction).to_dict()
    # A conversation locked or discarded after extraction left the retry coordinator's
    # scope; its speech must not publish either.
    if not raw or refuses_teaching(raw):
        return None
    if checked_recording is not None and not same_recording(raw, checked_recording):
        raise RuntimeError('Voice teaching source changed')
    if publication_client is not None and source_deleted(
        publication_client, uid, conversation_id, raw, transaction=transaction
    ):
        return None
    if require_whole and recording_cuts.shows_deletion(raw):
        return None
    receipt = decode_manual_speaker_assignments(
        uid, raw.get('manual_speaker_assignments'), bool(raw.get('manual_speaker_assignments_compressed'))
    )
    # The attempt must have observed a receipt no newer than the current one. A later
    # edit to another voice bumps the generation without touching this label, so the
    # per-segment authority, not generation equality, decides. Malformed or legacy
    # generation values deny publication instead of raising mid-transaction.
    current_generation = receipt.get('generation', 0)
    if (
        generation is None
        or isinstance(generation, bool)
        or not isinstance(current_generation, int)
        or isinstance(current_generation, bool)
    ):
        return None
    if current_generation < generation:
        return None
    # An undecodable transcript blob denies publication rather than raising inside
    # the write transaction, so the caller's cleanup path runs.
    try:
        segments = decode_transcript_segments_verified(
            uid, raw.get('transcript_segments', []), bool(raw.get('transcript_segments_compressed'))
        )
    except (
        transcript_pointer.TranscriptSegmentsDecodeError,
        transcript_pointer.TranscriptBlobAbsent,
        transcript_pointer.TranscriptShredded,
    ):
        return None
    kept = present_segments(raw, segments)
    if kept is None:
        return None
    if cut_ids is not None and kept is not segments:
        cut_ids.update({s.get('id') for s in segments} - {s.get('id') for s in kept})
    return kept, receipt


def person_teaching_authorized(
    transaction: Any,
    user_ref: Any,
    person_id: str,
    uid: str,
    conversation_id: str,
    segment_ids: Sequence[str],
    generation: Optional[int],
    *,
    allow_cut: bool = False,
    publication_client=None,
    checked_recording=None,
) -> bool:
    cut: set = set()
    source = current_source(
        transaction,
        user_ref,
        uid,
        conversation_id,
        generation,
        cut_ids=cut,
        publication_client=publication_client,
        checked_recording=checked_recording,
    )
    if allow_cut:
        segment_ids = [sid for sid in segment_ids if sid not in cut]
    if source is None or not segment_ids:
        return False
    segments, receipt = source
    if receipt.get('segments') or receipt.get('speakers'):
        segments = authorized_teaching_segments(
            {'transcript_segments': segments, 'manual_speaker_assignments': receipt}, person_id
        )
    # Receipt-less historical labels remain supported, but cannot teach after correction.
    allowed = {s.get('id') for s in segments if s.get('person_id') == person_id and not s.get('is_user')}
    return set(segment_ids).issubset(allowed)


def owner_teaching_authorized(
    transaction: Any,
    user_ref: Any,
    uid: str,
    conversation_id: str,
    segment_ids: Optional[Sequence[str]],
    generation: Optional[int],
    card_generation: Optional[int] = None,
    *,
    allow_cut: bool = False,
    publication_client=None,
    checked_recording=None,
) -> bool:
    cut: set = set()
    source = current_source(
        transaction,
        user_ref,
        uid,
        conversation_id,
        generation,
        require_whole=not segment_ids,
        cut_ids=cut,
        publication_client=publication_client,
        checked_recording=checked_recording,
    )
    if source is None:
        return False
    if allow_cut and segment_ids:
        segment_ids = [sid for sid in segment_ids if sid not in cut]
        if not segment_ids:
            return False
    segments, receipt = source
    if not segment_ids:
        # No contributor list to recheck (legacy callers): only an untouched receipt is safe.
        return receipt.get('generation', 0) == generation
    # Every contributing segment must still be the owner's by its own current decision;
    # tagging a different voice in the meantime does not revoke this one.
    allowed = authorized_owner_segments(
        {'transcript_segments': segments, 'manual_speaker_assignments': receipt},
        segment_ids,
        card_generation=card_generation,
    )
    return set(allowed) == set(segment_ids)
