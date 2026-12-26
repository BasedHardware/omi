"""Partition encrypted output with the exact legacy sync VAD grouping policy."""

from dataclasses import replace
from uuid import NAMESPACE_URL, uuid5

from utils.batch_pipeline.contracts import MAX_PROJECTION_PARTS, projection_speech_spans
from utils.sync.vad_segments import merge_and_cap_vad_segments
from utils.batch_pipeline.word_validation import validate_words


def stamp_speaker(segment, item, payload, authoritative, batch_segment_id):
    """Keep source timing alongside the provider partition through re-scoping."""
    segment.speaker_id_scope = (
        f'final:batch:{batch_segment_id or item.segment_id}' if authoritative else f'sync:{item.segment_id}'
    )
    segment.stt_provider = payload.get('words_provider')
    if item.timing_store is not None:
        segment.provider_speaker = {
            'id': segment.speaker_id,
            'scope': segment.speaker_id_scope,
            'provider': segment.stt_provider,
            'timing_store': item.timing_store,
        }


def bounded_projection_words(words, duration):
    """Intersect validated model clocks with PCM before deriving part geometry."""
    words = validate_words(words, duration)
    if not words:
        raise ValueError('successful batch result must contain words')
    # Keep every validated token, including zero-duration model words. A word
    # wholly in the allowed EOF tolerance becomes a point at EOF, not silence
    # silently removed from the transcript or an invented positive audio span.
    return [{**word, 'timestamp': [min(value, duration) for value in word['timestamp']]} for word in words]


def align_projection_words(words, payload, segment_id, *, go=False):
    """Preserve provider grouping while keeping point words out of voice evidence.

    ``go``: Go Batch wrote the lines (``assign_segments.go``), and every point word is a line of its own there.
    """
    from utils.conversations.final_pass_assignment import assign_words

    aligned = words if payload.get('recovery_version') == 1 else assign_words(words, payload['diarization']['turns'])
    if go:
        return [
            (
                {**word, 'speaker': f'BATCH_UNASSIGNED_{segment_id}_point_{index}'}
                if word['timestamp'][0] == word['timestamp'][1]
                else word
            )
            for index, word in enumerate(aligned)
        ]
    # Point words have text but no captured voice evidence. The legacy grouper
    # must not merge them with positive-duration neighbours in either producer.
    grouped = []
    point_at = None
    point_words = set()
    for word in aligned:
        start, end = word['timestamp']
        if start != end:
            point_at = None
            grouped.append(word)
            continue
        if start != point_at:
            point_at = start
            point_words.clear()
        if word['word'] not in point_words:
            point_words.add(word['word'])
            grouped.append({**word, 'speaker': f'BATCH_UNASSIGNED_{segment_id}_point_{start}'})
    return grouped


def _recovery_part_id(item, index):
    if item.capture_time_trust != 'untrusted':
        return item.conversation_id
    # Source + admitted PCM unit start + VAD part index, independent of bundle
    # IDs and model word-edge jitter. Disconnected parts and separate units
    # cannot replace each other's transcripts.
    first = round(item.capture_at * 16000)
    return 'receipt-part-' + uuid5(NAMESPACE_URL, f'{item.conversation_id}:{first}:{index}').hex


def projection_part_id(segment_id, index):
    return uuid5(NAMESPACE_URL, f'batch-part:{segment_id}:{index}').hex


def split_result(item, payload):
    duration = float(payload['audio_seconds'])
    if not 0 < duration <= 7200 or abs(duration - item.duration_seconds) > 0.1 + 1 / 16000 + 1e-9:
        raise ValueError('result audio duration differs from admitted capture')
    words = bounded_projection_words(payload['words'], duration)
    if 'speech_spans' in payload or item.requires_compute_admission:
        spans = projection_speech_spans(payload, duration)
    else:
        # Backward-compatible synthetic/pre-contract inputs only. Production
        # admission always requires authenticated, worker-measured VAD spans.
        spans = [{'start': word['timestamp'][0], 'end': word['timestamp'][1]} for word in words]
    groups = merge_and_cap_vad_segments(spans)
    if not 1 <= len(groups) <= MAX_PROJECTION_PARTS:
        raise ValueError('bounded projection part count required')
    if len(groups) == 1 and 'speech_spans' not in payload:
        return [(replace(item, conversation_id=_recovery_part_id(item, 0)), payload)]
    buckets: list[list[dict]] = [[] for _ in groups]
    index = 0
    for word in words:
        midpoint = sum(word['timestamp']) / 2
        while index + 1 < len(groups) and midpoint >= (groups[index]['end'] + groups[index + 1]['start']) / 2:
            index += 1
        buckets[index].append(word)
    parts = []
    for index, (group, selected) in enumerate(zip(groups, buckets)):
        start = min([group['start'], *(word['timestamp'][0] for word in selected)])
        end = max([group['end'], *(word['timestamp'][1] for word in selected)])
        part = replace(
            item,
            segment_id=projection_part_id(item.segment_id, index),
            capture_at=item.capture_at + start,
            duration_seconds=end - start,
            conversation_id=_recovery_part_id(item, index),
        )
        turns = [
            {**turn, 'start': max(start, turn['start']) - start, 'end': min(end, turn['end']) - start}
            for turn in payload['diarization']['turns']
            if turn['start'] < end and turn['end'] > start
        ]
        # The part's words and speech proof must share the same local clock.
        local_spans = [
            {'start': max(start, span['start']) - start, 'end': min(end, span['end']) - start}
            for span in spans
            if span['start'] < end and span['end'] > start
        ]
        parts.append(
            (
                part,
                {
                    **payload,
                    'audio_seconds': end - start,
                    'speech_seconds': sum(span['end'] - span['start'] for span in local_spans),
                    **({'speech_spans': local_spans} if 'speech_spans' in payload else {}),
                    'words': [
                        {**word, 'timestamp': [value - start for value in word['timestamp']]} for word in selected
                    ],
                    'diarization': {**payload['diarization'], 'turns': turns},
                },
            )
        )
    return parts
