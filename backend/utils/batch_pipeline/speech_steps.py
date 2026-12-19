"""Fair-use speech step replay for durable batch-pipeline usage commits.

Kept separate from ``projection.py`` so worker images that settle Go native
Record or backfill usage do not pull conversation-processing modules into their
runtime import closure.
"""


def record_speech_step(binding, source: str, previous: float, committed: float) -> None:
    """Fair-use speech for one durable charge step, exactly once per step."""
    if committed <= previous:
        return
    from utils.fair_use import record_speech_ms

    record_speech_ms(
        binding.owner_id,
        int(committed * 1000) - int(previous * 1000),
        source=source,
        # The first charge keeps the historical key; a later one is keyed by
        # what was already charged, so each step lands once.
        idempotency_key=binding.content_id if not previous else f'{binding.content_id}:{int(previous * 1000)}',
        raise_on_error=True,
    )


def reissue_window_seconds() -> float:
    """Re-issue a step only while its once-key is certainly live (TTL less a two-day margin)."""
    from utils.fair_use import FAIR_USE_REDIS_RETENTION_SECONDS

    return max(0.0, FAIR_USE_REDIS_RETENTION_SECONDS - 2 * 86400)


def record_speech_steps(binding, source: str, steps, times, now: float) -> None:
    """Re-issue every recent durable charge step; each once-key lands at most once.

    A step whose Redis write was lost after its commit is repaired by any later
    attempt, even one that charges a newer step. A step of unknown age, or older
    than the window, is skipped: its once-key may have expired, and re-admitting
    it would count the same speech twice (it is outside the fair-use read anyway).
    """
    window = reissue_window_seconds()
    for (previous, committed), at in zip(zip(steps, steps[1:]), times):
        if at is not None and now - at <= window:
            record_speech_step(binding, source, previous, committed)
