# Listen recording rollover

A promoted preview carries its batch custody marker and stored language into its next
recording. The current sync setting and the protection level resolved at creation still
govern storage. Permission to look up an earlier preview alone cannot admit a new one.

Listen tries at most three generations per create. On exhaustion a rotation restores the
current binding, keeps audio on that recording and retries after the existing 60 seconds.
The rotation counter records `attempt_limit`. No new flags or client messages are needed.

[Generation tests](../../../tests/unit/test_listen_generation_limit.py) exercise the
lifecycle reservation, failed rotation and subsequent audio delivery.
