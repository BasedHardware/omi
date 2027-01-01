"""Which errors are Firestore's size limits. Pure text checks: safe on the event loop and free of any client."""

# Firestore's size rejections carry no machine-readable detail, only text, and the text differs by which
# check refuses the write. Every spelling belongs here; callers ask ``firestore_size_limit``.
_DOCUMENT_SIZE_LIMIT_MARKERS = (
    ("exceeds the maximum allowed size",),  # the document as a whole
    ("the value of property", "is longer than"),  # one field, such as an inline transcript
    ("maximum entity size is",),  # the emulator's wording for the document
    ("entity is too big",),  # the datastore layer's wording for the document
)
_REQUEST_SIZE_LIMIT_MARKERS = (
    "request payload size exceeds the limit",
    "transaction too big",
    "transaction or write too big",
)


def firestore_size_limit(error: object) -> str | None:
    """'document' or 'request' when an error, or its text, is one of Firestore's size limits, else None.

    'document' covers the whole row and one field of it: either way that row cannot take the write.
    """
    text = str(error).lower()
    if any(all(marker in text for marker in markers) for markers in _DOCUMENT_SIZE_LIMIT_MARKERS):
        return 'document'
    if any(marker in text for marker in _REQUEST_SIZE_LIMIT_MARKERS):
        return 'request'
    return None
