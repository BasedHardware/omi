"""Pure classification for Firestore transaction failures.

Reads only the exception, never the database, so async handlers may call it.
"""

from database._client import firestore_document_kind, firestore_failure_reason


def is_contention(error: BaseException) -> bool:
    return firestore_failure_reason(error) in ('contention', 'expired_transaction')


def failure_fields(error: BaseException) -> str:
    """Only bounded categories. The message itself can contain the owner's document path."""
    return f'reason={firestore_failure_reason(error)} document={firestore_document_kind(error)}'
