"""Check decoded speech before a list reader walks segments for speaker names or snippets."""

from utils.observability import transcript_omissions


def has_transcript_list(row: dict) -> bool:
    """False when stored speech did not decode. A card may omit unloaded speech or hold none."""
    return isinstance(row.get('transcript_segments') or [], list)


def decoded_transcript(row: dict) -> bool:
    return has_transcript_list(row) and all(
        isinstance(segment, dict) for segment in row.get('transcript_segments') or []
    )


def readable_list_transcript(row: dict, site: transcript_omissions.Site | None = None) -> bool:
    if decoded_transcript(row):
        return True
    transcript_omissions.record_undecodable(site)
    return False
