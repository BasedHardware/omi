"""Apply the common ingest transcript artifact to an emulator replay row."""

from pathlib import Path
from typing import Any, Mapping, Sequence

from testing.pipeline_lab.contracts import wire_speaker_label
from testing.pipeline_lab.store import read_json, safe_segment


def product_segments(segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Contract segments (from ingest) in the product's ``transcript_segments`` shape."""
    out = []
    speakers: dict[str, int] = {}
    for index, segment in enumerate(segments):
        label = str(segment.get('speaker') or 'SPEAKER_00')
        speaker_id = speakers.setdefault(label, len(speakers))
        out.append(
            {
                'id': f'lab-seg-{index}',
                'text': segment.get('text') or '',
                'speaker': wire_speaker_label(speaker_id),
                'speaker_id': speaker_id,
                'is_user': bool(segment.get('is_user')),
                'person_id': None,
                'start': float(segment.get('start') or 0.0),
                'end': float(segment.get('end') or 0.0),
            }
        )
    return out


def apply_ingest(rows: list[dict[str, Any]], run_dir: Path) -> dict[str, Any]:
    """Swap in replayed transcripts where the ingest stage produced one; report what was used."""
    ingest_dir = run_dir / 'ingest'
    used = {'replayed': 0, 'stored': 0, 'failed': 0}
    if not ingest_dir.is_dir():
        used['stored'] = len(rows)
        return used
    for row in rows:
        recording_id = safe_segment(str(row['id']), 'recording id')
        artifact = ingest_dir / f'{recording_id}.json'
        if artifact.is_symlink():
            raise ValueError('ingest transcript artifact cannot be a symlink')
        result = read_json(artifact)
        if result and result.get('outcome') == 'transcript' and result.get('segments'):
            row['transcript_segments'] = product_segments(result['segments'])
            if result.get('language'):
                row['language'] = result['language']
            used['replayed'] += 1
        else:
            used['stored'] += 1
            if result and result.get('outcome') == 'failed':
                used['failed'] += 1
    return used
