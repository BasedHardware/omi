"""The stored document ``commit_projection`` writes for a planned v3 row.

One codec for the commit and the merge check (``utils/conversations/v3/size_merge``). A row that check
accepted carries its checked encoding in ``CHECKED_ENCODING``, and the commit writes exactly those bytes.
"""

from database import conversations, home_visibility_index
from utils.open_loops.extraction import OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, OPEN_LOOP_EXTRACTIONS_FIELD

# Transient (``_v3_``): the encoded document a merged row was checked as; never stored itself.
CHECKED_ENCODING = '_v3_checked_encoding'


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
