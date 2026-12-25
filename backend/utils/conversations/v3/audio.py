"""Owner-checked recording audio aliases and window-exact conversation playback artifacts."""

import hashlib
import io
import json
from typing import Any

from fastapi import HTTPException

from database import conversations as conversations_db
from utils.conversations.media_disclosure import audio_allowed
from utils.conversations.v3.outline import utc, playback_origin
from models.pre_pairing_quarantine import utc_datetime
from utils.other.gcs_read_reuse import ReadMemo
from utils.speaker_audio import SpeakerClipSource

# The merge joins two chunks up to 1 ms apart without that gap, so a file can come out this much shorter per join
# than the length its pieces were cut from.
JOIN_SAMPLES = 16

# Piece bounds and transcript offsets are separate float sums of the same instants.
CLIP_EDGE_SECONDS = 0.002


class V3PieceNotReady(RuntimeError):
    def __init__(self):
        super().__init__('v3_piece_not_ready')


def playback_piece_scope(conversation: dict[str, Any]) -> str:
    """Identify the requested windows independently of late source metadata."""
    return hashlib.sha256(
        json.dumps(
            [conversation.get('started_at'), conversation['recording_pieces']], sort_keys=True, default=str
        ).encode()
    ).hexdigest()


def resolve(uid, conversation, audio_file):
    owner = conversations_db.get_conversation(uid, conversation['id'])
    if not owner or owner.get('is_locked') or not audio_allowed(uid, conversation['id'], owner):
        raise HTTPException(404, 'Conversation not found')
    return _resolve(uid, owner, audio_file)


def _resolve(uid, conversation, audio_file, *, trim_source=False):
    rid = audio_file.get('recording_id')
    if not rid:
        return conversation['id'], audio_file, conversation
    # Both lookups are scoped to the authenticated owner, never a supplied UID.
    recording = conversations_db.get_conversation(uid, rid)
    if (
        not recording
        or not recording.get('recording')
        or recording.get('is_locked')
        or not audio_allowed(uid, rid, recording, trim_source=trim_source)
        or not any(
            isinstance(c, dict) and c.get('conversation_id') == conversation['id']
            for c in recording.get('claims') or []
        )
    ):
        raise HTTPException(404, 'Audio file not found in conversation')
    source_id = audio_file.get('recording_file_id') or audio_file['id']
    original = next((af for af in recording.get('audio_files') or [] if af['id'] == source_id), None)
    if original is None:
        raise HTTPException(404, 'Audio file not found in recording')
    return rid, original, recording


def _playable_owner(uid, conversation):
    owner = conversations_db.get_conversation(uid, conversation['id'])
    if not owner or owner.get('is_locked') or not audio_allowed(uid, conversation['id'], owner):
        raise HTTPException(404, 'Conversation not found')
    return owner


def _piece_alias(owner, piece):
    return next(
        (
            af
            for af in owner.get('audio_files') or []
            # Audio a merge copied from a legacy conversation has no recording alias: it belongs to
            # this conversation under its own file id.
            if (af.get('recording_id') or owner['id']) == piece['recording_id']
            and (af.get('recording_file_id') or af['id']) == piece['audio_file_id']
        ),
        None,
    )


def _piece_part(uid, owner, piece) -> dict[str, Any]:
    alias = _piece_alias(owner, piece)
    part = {'piece': piece}
    try:
        if alias is None:
            raise HTTPException(404)
        rid, original, recording = _resolve(uid, owner, alias, trim_source=True)
        stamps = original.get('chunk_timestamps') or []
        origin = playback_origin(original, recording)
        if origin is not None and stamps:
            deleted = []
            spans = recording.get('deleted_spans', [])
            if not isinstance(spans, list):
                raise HTTPException(404)
            for span in spans:
                if not isinstance(span, dict):
                    raise HTTPException(404)
                start, end = utc_datetime(span.get('start')), utc_datetime(span.get('end'))
                if start is None or end is None or end <= start:
                    raise HTTPException(404)
                deleted.append(((start - origin).total_seconds(), (end - origin).total_seconds()))
            part.update(
                recording_id=rid,
                source=original,
                origin=origin,
                intervals=subtract_spans(piece['start'], piece['end'], deleted),
            )
        else:
            part['pending'] = True
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
    return part


def playback_snapshot(uid, conversation) -> dict[str, Any]:
    """Resolve current owner-scoped pieces, including deletion/source revisions.

    Missing pieces do not authorize playing their covering file. They contribute
    an absent marker to the fingerprint, so their arrival self-heals the cache.
    """
    owner = _playable_owner(uid, conversation)
    parts = [_piece_part(uid, owner, piece) for piece in owner.get('recording_pieces') or []]
    fingerprint = hashlib.sha256(
        json.dumps(
            {'format': 'v3-window-pcm-v2', 'origin': owner.get('started_at'), 'parts': parts},
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()
    return {**owner, '_v3_playback_parts': parts, '_v3_playback_fingerprint': fingerprint}


def clip_source(uid: str, conversation: dict[str, Any], start: float, end: float) -> SpeakerClipSource | None:
    """The one recording file playback would read ``[start, end)`` (epoch seconds) of this conversation from.

    One recording can hold several conversations, so the window must sit inside pieces this conversation owns,
    after deletions. Two recordings of the same moment are not told apart here: that window has no source.
    """
    try:
        owner = _playable_owner(uid, conversation)
    except HTTPException:
        return None
    found: dict[tuple[str, str], tuple[dict[str, Any], list[tuple[float, float]]]] = {}
    for piece in owner.get('recording_pieces') or []:
        alias = _piece_alias(owner, piece)
        placed = playback_origin(alias, owner) if alias is not None else None
        # Cheap skip of far pieces before their recording is read; the source row decides below.
        if placed is None or not (
            placed.timestamp() + piece['start'] < end and placed.timestamp() + piece['end'] > start
        ):
            continue
        part = _piece_part(uid, owner, piece)
        if not part.get('intervals'):
            continue
        origin = part['origin'].timestamp()
        _, intervals = found.setdefault((part['recording_id'], part['source']['id']), (part, []))
        intervals.extend((origin + a, origin + b) for a, b in part['intervals'])
    sources = []
    for (recording_id, _), (part, intervals) in found.items():
        for left, right in _joined(intervals):
            if left - CLIP_EDGE_SECONDS <= start and end <= right + CLIP_EDGE_SECONDS:
                stamps = sorted(part['source']['chunk_timestamps'])
                shift = round(stamps[0] - part['origin'].timestamp(), 3)
                sources.append(SpeakerClipSource(recording_id, stamps, shift, left, right))
    if len({source.conversation_id for source in sources}) != 1:
        return None
    return sources[0]


def _joined(intervals):
    joined: list[tuple[float, float]] = []
    for left, right in sorted(intervals):
        if joined and left <= joined[-1][1] + CLIP_EDGE_SECONDS:
            joined[-1] = (joined[-1][0], max(right, joined[-1][1]))
        else:
            joined.append((left, right))
    return joined


def build_artifact(uid, conversation):
    from utils.sync import playback

    pcm_buf = bytearray()
    spans = []
    listing_memo = ReadMemo()
    origin = utc(conversation['started_at'])
    parts = sorted(
        conversation['_v3_playback_parts'],
        key=lambda p: (str(p.get('origin') or ''), p['piece']['start'], p['piece']['recording_id']),
    )
    for part in parts:
        if part.get('pending'):
            raise V3PieceNotReady()
        if 'source' not in part or not part.get('intervals'):
            continue
        af = part['source']
        try:
            selected = None
            if af.get('source_fingerprint'):
                selected = playback.resolve_sources(
                    af,
                    playback.list_audio_chunks(
                        uid,
                        part['recording_id'],
                        source_identity=True,
                        playback_sources=[af],
                        listing_memo=listing_memo,
                        raw_memo=listing_memo,
                    ),
                )
            pcm = playback._merge_playback_sources(  # pyright: ignore[reportPrivateUsage] -- shared source identity/PCM assembly
                uid, part['recording_id'], sorted(af['chunk_timestamps']), selected, raw_memo=listing_memo
            )
            if selected is not None:
                playback.validate_sources(
                    [af],
                    playback.list_audio_chunks(uid, part['recording_id'], source_identity=True, strict_refresh=True),
                )
        except FileNotFoundError as exc:
            raise V3PieceNotReady() from exc
        for left, right in part['intervals']:
            # Align slices to PCM16 sample boundaries, never encoder padding.
            a, b = int(left * playback.AUDIO_SAMPLE_RATE) * 2, int(right * playback.AUDIO_SAMPLE_RATE) * 2
            if b > len(pcm) + JOIN_SAMPLES * 2 * (len(af['chunk_timestamps']) - 1):
                raise V3PieceNotReady()
            clipped = pcm[a:b]
            if not clipped:
                continue
            spans.append(
                {
                    'file_id': af['id'],
                    'wall_offset': round((part['origin'] - origin).total_seconds() + left, 3),
                    'artifact_offset': round(len(pcm_buf) / (playback.AUDIO_SAMPLE_RATE * 2), 3),
                    'len': round(len(clipped) / (playback.AUDIO_SAMPLE_RATE * 2), 3),
                }
            )
            pcm_buf.extend(clipped)
    if not pcm_buf:
        raise FileNotFoundError('No playable conversation pieces')
    segment = playback.AudioSegment(
        data=bytes(pcm_buf), sample_width=2, frame_rate=playback.AUDIO_SAMPLE_RATE, channels=1
    )
    buf = io.BytesIO()
    segment.export(buf, format='mp3', bitrate='48k')
    return buf.getvalue(), spans


def subtract_spans(start, end, deleted):
    intervals = [(start, end)]
    for left, right in deleted:
        next_intervals = []
        for a, b in intervals:
            if b <= left or a >= right:
                next_intervals.append((a, b))
            else:
                if a < left:
                    next_intervals.append((a, left))
                if b > right:
                    next_intervals.append((right, b))
        intervals = next_intervals
    return intervals
