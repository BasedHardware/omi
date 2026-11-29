"""The stored document ``commit_projection`` writes for a planned v3 row.

One codec for the commit and the size check before it (``utils/conversations/v3/size_check``). A row that
check sized carries its encoding in ``CHECKED_ENCODING``, and the commit writes exactly those bytes.
"""

from database import conversations, home_visibility_index
from utils.open_loops.extraction import OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, OPEN_LOOP_EXTRACTIONS_FIELD

# Transient (``_v3_``): the encoded document a row was checked as, and the speaker-storage fallback outcomes its
# quiet encode did not report (reported once its write lands, ``report_written``); never stored themselves.
CHECKED_ENCODING = '_v3_checked_encoding'
SUPPRESSED = '_v3_suppressed_outcomes'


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

    The error is Firestore's ``InvalidArgument`` with its document-size message, so the caller parks exactly as on a
    real rejection, and it names the rejected document (``conversation_id``) for the one-seed size quarantine.
    """
    from google.api_core.exceptions import InvalidArgument

    field, document = staged_sizes(data, path)
    if field > HARD_FIELD_LIMIT or document > HARD_DOCUMENT_LIMIT:
        name = f'projects/-/databases/(default)/documents/{path}'  # Firestore's own message, which callers parse
        error = InvalidArgument(
            f"Document '{name}' cannot be written because its size ({document} bytes, largest field {field} bytes) "
            'exceeds the maximum allowed size'
        )
        error.conversation_id = path.rsplit('/', 1)[-1]  # pyright: ignore[reportAttributeAccessIssue]
        raise error
