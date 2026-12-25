"""Shared processing retry vocabulary; no provider imports on the listen path."""

PROCESSING_BURST_ATTEMPTS = 4  # Initial dispatch plus three retries.
DETERMINISTIC_PROCESSING_FAILURE = 'deterministic_processing_failed'
TRANSIENT_PROCESSING_FAILURE = 'transient_processing_failed'


class RetryableDependencyFailure(RuntimeError):
    """A dependency outside the job answered a retryable failure.

    The durable finalization lane classifies it as a transient processing
    failure, so it keeps the full attempt budget instead of the deterministic
    burst. That makes ``finalization_attempt_is_terminal(..., TRANSIENT)`` the
    exact attempt on which such a failure would dead-letter.
    """


def finalization_attempt_is_terminal(this_attempt: int, max_attempts: int, failure_code: str) -> bool:
    """Whether a failed finalization attempt dead-letters (or takes its one budget requeue).

    The single terminality rule for both the Cloud Tasks handler and the pusher.
    ``this_attempt`` is 1-based: failed processing so far plus this try.
    """
    if this_attempt >= max_attempts:
        return True
    return failure_code == DETERMINISTIC_PROCESSING_FAILURE and this_attempt >= PROCESSING_BURST_ATTEMPTS
