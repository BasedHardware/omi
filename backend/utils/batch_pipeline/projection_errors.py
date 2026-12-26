"""Retry policy shared with the playback saver, independent of projection delivery."""

from database.firestore_transaction_retry import FirestoreContentionExhausted
from database.legal_holds import DestructiveOperationInProgress
from google.api_core import exceptions as api_exceptions


def projection_exception_transient(error: BaseException) -> bool:
    """Whether a failing step is infrastructure contention, not content poison.

    Keeps the exception taxonomy's declared retryable kinds waiting (#23946):
    storage/authorization OSErrors (PermissionError included) wait for the
    sweep, under this rule's durable bound, never a first-failure hold.
    A deletion holding the account gate is a wait too (SCA-10493): each retry
    meets the privacy fences again, so data that is really deleted stays refused.
    """
    if isinstance(
        error,
        (ConnectionError, TimeoutError, OSError, FirestoreContentionExhausted, DestructiveOperationInProgress),
    ):
        return True
    if isinstance(
        error,
        (
            api_exceptions.Aborted,
            api_exceptions.BadGateway,
            api_exceptions.DeadlineExceeded,
            api_exceptions.ServiceUnavailable,
            api_exceptions.TooManyRequests,
            api_exceptions.ResourceExhausted,
            api_exceptions.InternalServerError,
            api_exceptions.GatewayTimeout,
            # What storage answers when access is withdrawn: the PermissionError of this rule.
            api_exceptions.Forbidden,
            api_exceptions.Unauthorized,
        ),
    ):
        return True
    # google-cloud-firestore's exhausted commit retry: contention, not content.
    return type(error) is ValueError and isinstance(error.__cause__, api_exceptions.Aborted)
