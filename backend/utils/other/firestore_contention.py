"""Whether an error means a Firestore transaction lost to contention or expired.

Reads only the exception, never the database, so async handlers may call it.
"""

from database._client import firestore_failure_reason


def is_contention(error: BaseException) -> bool:
    return firestore_failure_reason(error) in ('contention', 'expired_transaction')
