"""Equal-jitter delay arithmetic for large valid attempt numbers."""

from database.firestore_transaction_retry import equal_jitter_delay


def test_equal_jitter_delay_large_valid_attempt_does_not_overflow():
    # Attempt 1025 used to convert 2**1024 to float before applying the cap.
    assert equal_jitter_delay(1025, lambda: 0.5) == 0.75
    assert equal_jitter_delay(1024, lambda: 0.5) == 0.75
    assert equal_jitter_delay(4, lambda: 0.5) == 0.75
    assert equal_jitter_delay(3, lambda: 1.0) == 0.8
