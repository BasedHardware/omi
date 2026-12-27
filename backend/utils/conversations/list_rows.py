"""Check decoded speech before a list reader walks segments for speaker names or snippets."""

from utils.observability import transcript_omissions


def decoded_transcript(row: dict) -> bool:
    if 'transcript_segments' not in row:
        return True  # A card may deliberately omit unloaded speech.
    segments = row['transcript_segments']
    return isinstance(segments, list) and all(isinstance(segment, dict) for segment in segments)


def readable_list_transcript(row: dict, site: transcript_omissions.Site | None = None) -> bool:
    if decoded_transcript(row):
        return True
    transcript_omissions.record_undecodable(site)
    return False
