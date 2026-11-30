"""Bounded outer retries for Firestore transaction contention.

The Firestore SDK retries ``Aborted`` errors raised by commit, but not errors
raised while the decorated transaction body performs reads.  A fresh outer
transaction is therefore required for read-time contention.  Keep this helper
narrow: ambiguous commit outcomes and unrelated provider failures must not be
replayed.

Attempts are bounded twice.  ``max_attempts`` bounds the chain count for every
caller.  A caller that owns a wall-clock budget — the sync handler's request
budget, a batch projection claim's lease — additionally scopes a deadline, and
a retry (attempt 2 onward) starts only while the remaining budget covers a
reserve derived from the last attempt's observed duration, so total retry wall
time stays at ``deadline + one in-flight attempt`` at worst.  The deadline
never refuses the first attempt: a caller that reached the transaction always
gets one try, so scoping a deadline can only remove retries, never the attempt
itself.  Expired-transaction retirements count as contention here (an expired
chain is atomic and wrote nothing, exactly like an aborted one), but only
under those bounds; with no deadline in scope they keep the three-fresh-chain
ceiling of the inner ``run_transactional`` default.
"""

from collections import deque
import logging
import math
import random
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterator, TypeVar

try:
    # The fallback classes below rebind these names in lightweight stub environments.
    from google.api_core.exceptions import Aborted as FirestoreAborted  # type: ignore[reportAssignmentType]
    from google.api_core.exceptions import InvalidArgument as FirestoreInvalidArgument  # type: ignore[reportAssignmentType]
except Exception:  # pragma: no cover - lightweight tests may stub only google.cloud

    class FirestoreAborted(Exception):
        """Stub-safe fallback for test environments without google-api-core."""

    class FirestoreInvalidArgument(Exception):
        """Stub-safe fallback for test environments without google-api-core."""


try:
    from google.cloud.firestore_v1.transaction import Transaction as _SDKTransaction
except ImportError:  # Unit tests may stub the Firestore SDK.
    _SDKTransaction = None  # type: ignore[reportAssignmentType]


logger = logging.getLogger(__name__)

T = TypeVar("T")

DEFAULT_MAX_ATTEMPTS = 5
_INITIAL_MAX_DELAY_SECONDS = 0.2
_MAX_DELAY_SECONDS = 1.0
_MAX_EXPONENT = 10
# Firestore retires any transaction chain after 270 seconds (the documented
# transaction lifetime quota — the same retirement that surfaces as
# "transaction has expired"), so an attempt that already started cannot run
# materially past this.  The deadline gate cannot stop an in-flight attempt,
# which is why the accepted bound below is "deadline + one in-flight attempt"
# rather than the deadline alone.
FIRESTORE_TRANSACTION_CHAIN_SECONDS = 270.0
# A retry (attempt 2 onward) starts only while the remaining budget covers this
# fraction of the last attempt's observed duration, and never less than the
# floor.  Fast Aborted contention (near-zero observed durations) therefore
# spends the full attempt cap inside a short budget — the claim lease or the
# sync handler window — while a chain that already consumed real time raises
# the reserve enough that another full chain still fits before the deadline.
RETRY_RESERVE_FACTOR = 1.5
RETRY_RESERVE_FLOOR_SECONDS = 30.0
# With no deadline in scope, expired-transaction retries keep today's ceiling
# of three fresh chains (database._client.run_transactional's default);
# Aborted contention keeps the full DEFAULT_MAX_ATTEMPTS policy either way.
_EXPIRED_CHAIN_CEILING_WITHOUT_DEADLINE = 3

_EXPIRED_TRANSACTION_MARKER = "transaction has expired"


class FirestoreContentionExhausted(RuntimeError):
    """Raised after every bounded transaction-contention attempt is used.

    ``reason`` is the closed outcome token ``attempts_exhausted`` or
    ``deadline_exhausted``; callers log it, never the message.
    """

    def __init__(self, message: str, *, reason: str = "attempts_exhausted") -> None:
        super().__init__(message)
        self.reason = reason


def _is_expired_transaction(error: BaseException) -> bool:
    # A retired chain reports itself as ``InvalidArgument`` at commit or as
    # ``Aborted`` on a streaming read; either way nothing was written.
    return (
        isinstance(error, (FirestoreInvalidArgument, FirestoreAborted))
        and _EXPIRED_TRANSACTION_MARKER in str(error).lower()
    )


def _as_base_exception(val: object) -> BaseException | None:
    return val if isinstance(val, BaseException) else None


def is_transaction_contention(error: BaseException) -> bool:
    """Return True if error or any explicit wrapped cause signals Firestore transaction contention.

    Strictly matches ``FirestoreAborted`` or expired transaction chains while traversing
    explicit ``__cause__``, SDK ``RetryError.cause``, and PEP 654 ``ExceptionGroup`` children
    via BFS. Never traverses implicit ``__context__``.
    """
    root = _as_base_exception(error)
    if root is None:
        return False

    queue: deque[BaseException] = deque([root])
    seen: set[int] = set()

    while queue:
        curr = queue.popleft()
        curr_id = id(curr)
        if curr_id in seen:
            continue
        seen.add(curr_id)

        if isinstance(curr, FirestoreAborted) or _is_expired_transaction(curr):
            return True

        # Explicit cause (__cause__)
        cause = _as_base_exception(getattr(curr, "__cause__", None))
        if cause is not None and id(cause) not in seen:
            queue.append(cause)

        # SDK wrapper cause (e.g. google.api_core.exceptions.RetryError.cause)
        sdk_cause = _as_base_exception(getattr(curr, "cause", None))
        if sdk_cause is not None and id(sdk_cause) not in seen:
            queue.append(sdk_cause)

        # PEP 654 ExceptionGroup / BaseExceptionGroup children
        exceptions: object = getattr(curr, "exceptions", None)
        if isinstance(exceptions, (tuple, list)):
            for raw_sub in exceptions:  # type: ignore[reportUnknownVariableType]
                sub_exc = _as_base_exception(raw_sub)
                if sub_exc is not None and id(sub_exc) not in seen:
                    queue.append(sub_exc)

    return False


_is_transaction_contention = is_transaction_contention


def is_transaction_retry_failure(error: BaseException) -> bool:
    """Classify expected storage failures for a request boundary, never for replay."""
    return isinstance(error, FirestoreContentionExhausted) or _is_transaction_contention(error)


def transaction_with_safe_rollback(transaction: Any) -> Any:
    """Keep Firestore 2.20's rollback from replacing begin, body, or commit failures."""
    if _SDKTransaction is None or not isinstance(transaction, _SDKTransaction):
        return transaction
    rollback: Callable[[], None] = getattr(transaction, '_rollback')

    def best_effort_rollback() -> None:
        if transaction.in_progress:
            try:
                rollback()
            except Exception as error:
                logger.warning('firestore_transaction_rollback_failed exception_type=%s', type(error).__name__)

    setattr(transaction, '_rollback', best_effort_rollback)
    return transaction


def is_expired_transaction(error: BaseException) -> bool:
    """True when ``error`` itself (not its causes) reports a retired transaction chain."""
    return _is_expired_transaction(error)


_retry_deadline: ContextVar[float | None] = ContextVar("firestore_transaction_retry_deadline", default=None)


@contextmanager
def transaction_retry_deadline_scope(deadline: float | None) -> Iterator[None]:
    """Bound nested Firestore transaction retries to ``deadline`` (monotonic seconds).

    ``run_blocking`` copies ContextVars into executor leaves, so a caller that
    owns a wall-clock budget scopes it once here and every nested
    ``run_with_transaction_contention_retry`` inherits it; ``None`` restores
    the default attempt-only bound.  Scopes nest by token, and a ``None``
    scope inside a bounded one opts a subregion back out.

    A caller may enter this scope in one Context and exit it in another: the
    batch projection follow-up enters its advisory claim in one
    ``run_blocking`` leaf and releases it in a later leaf, and each leaf runs
    in its own context copy.  The exit context never observed this scope's
    ``set`` — the scoped value lived and died with the entry context — so a
    token mismatch leaves nothing to undo and must not raise.
    """
    token = _retry_deadline.set(deadline)
    try:
        yield
    finally:
        try:
            _retry_deadline.reset(token)
        except ValueError:
            # ``reset`` refuses tokens created in another Context; that
            # context is already gone and this one was never modified.
            pass


def _validate_positive_int(val: object, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < 1:
        raise ValueError(f"{name} must be positive")
    return val


def _validate_retry_inputs(
    max_attempts: object,
    operation_name: object,
    transaction_factory: object,
    operation: object,
    sleep: object,
    random_value: object,
    monotonic: object,
    on_retry: object,
) -> str:
    _validate_positive_int(max_attempts, "max_attempts")
    if not isinstance(operation_name, str) or not operation_name.strip():
        raise ValueError("operation_name must be a non-empty string")
    if not callable(transaction_factory):
        raise TypeError("transaction_factory must be callable")
    if not callable(operation):
        raise TypeError("operation must be callable")
    if not callable(sleep):
        raise TypeError("sleep must be callable")
    if not callable(random_value):
        raise TypeError("random_value must be callable")
    if not callable(monotonic):
        raise TypeError("monotonic must be callable")
    if on_retry is not None and not callable(on_retry):
        raise TypeError("on_retry must be callable")
    return operation_name.strip()


def equal_jitter_delay(attempt: int, random_value: Callable[[], float] = random.random) -> float:
    """Equal-jitter delay for one failed attempt. ``attempt`` is 1-based.

    Two delays at the default schedule stay under half a second, so a
    three-attempt caller finishes well inside a few seconds.
    """
    valid_attempt = _validate_positive_int(attempt, "attempt")
    attempt_exp = min(valid_attempt - 1, _MAX_EXPONENT)
    high_delay = min(_INITIAL_MAX_DELAY_SECONDS * (2**attempt_exp), _MAX_DELAY_SECONDS)
    low_delay = high_delay / 2
    try:
        raw_rnd = float(random_value())
        if math.isnan(raw_rnd) or math.isinf(raw_rnd):
            raw_rnd = 0.5
    except (TypeError, ValueError, OverflowError):
        raw_rnd = 0.5
    jitter = min(max(raw_rnd, 0.0), 1.0)
    delay = low_delay + ((high_delay - low_delay) * jitter)
    if math.isnan(delay) or math.isinf(delay) or delay < 0.0:
        return low_delay
    return delay


def run_with_transaction_contention_retry(
    transaction_factory: Callable[[], Any],
    operation: Callable[[Any], T],
    *,
    operation_name: str,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    deadline: float | None = None,
    reserve_retry_time: bool = True,
    sleep: Callable[[float], None] = time.sleep,
    random_value: Callable[[], float] = random.random,
    monotonic: Callable[[], float] = time.monotonic,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
) -> T:
    """Run a decorated Firestore transaction with bounded equal-jitter retry.

    A new transaction is created for every outer attempt.  Only explicit
    ``Aborted`` contention — including the SDK's exhausted-attempt wrapper —
    and expired-transaction retirements are replayed.  Firestore aborts and
    expiries are atomic, so callers must keep all writes and idempotency
    checks inside ``operation``.  When this helper nests ``run_transactional``,
    the outer layer owns every attempt: the inner call runs with
    ``attempts=1`` so a single budget bounds the whole chain count.

    ``deadline`` (monotonic seconds; the ambient ``transaction_retry_deadline_scope``
    applies when the parameter is ``None``) adds a wall-clock bound.  The first
    attempt is never gated — a caller that reached the transaction always gets
    one try, so a deadline scope can only remove retries, never make the call
    worse than running the transaction once.  Each retry (attempt 2 onward)
    starts only while the remaining budget covers
    ``max(last attempt's observed duration × RETRY_RESERVE_FACTOR,
    RETRY_RESERVE_FLOOR_SECONDS)``, and a post-failure jitter sleep never runs
    past the deadline.  When the reserve does not fit, the loop stops with
    ``FirestoreContentionExhausted(reason='deadline_exhausted')``.  The
    accepted bound is ``deadline + one in-flight attempt``: an attempt that
    already started cannot be stopped, and Firestore retires any chain at
    270 s; callers keep a post-transaction margin (the sync handler's 120 s)
    to absorb that tail.  Callers without a deadline keep the attempt-only
    bound — expiry at three fresh chains, Aborted at ``max_attempts``.
    Callers that enforce the deadline on each RPC can set
    ``reserve_retry_time=False`` to retry in any remaining time.
    """

    op_name = _validate_retry_inputs(
        max_attempts, operation_name, transaction_factory, operation, sleep, random_value, monotonic, on_retry
    )

    if deadline is None:
        deadline = _retry_deadline.get()
    last_error: Exception | None = None
    last_attempt_seconds = 0.0
    expired_chains = 0
    for attempt in range(1, max_attempts + 1):
        if attempt > 1 and deadline is not None:
            remaining = deadline - monotonic()
            reserve = max(last_attempt_seconds * RETRY_RESERVE_FACTOR, RETRY_RESERVE_FLOOR_SECONDS)
            if remaining <= 0 or (reserve_retry_time and remaining < reserve):
                logger.error(
                    "firestore_transaction_contention operation=%s attempt=%d/%d outcome=deadline_exhausted "
                    "remaining_ms=%d reserve_ms=%d",
                    op_name,
                    attempt,
                    max_attempts,
                    round(remaining * 1000),
                    round(reserve * 1000),
                )
                error = FirestoreContentionExhausted(
                    f"Firestore transaction retry deadline exhausted for {op_name}",
                    reason="deadline_exhausted",
                )
                if last_error is not None:
                    raise error from last_error
                raise error
        attempt_started = monotonic()
        try:
            result = operation(transaction_with_safe_rollback(transaction_factory()))
            if attempt > 1:
                logger.info(
                    "firestore_transaction_contention operation=%s attempt=%d/%d outcome=recovered",
                    op_name,
                    attempt,
                    max_attempts,
                )
            return result
        except Exception as error:
            last_error = error
            last_attempt_seconds = monotonic() - attempt_started
            if not _is_transaction_contention(error):
                raise
            if _is_expired_transaction(error):
                expired_chains += 1
            if attempt >= max_attempts or (
                deadline is None and expired_chains >= _EXPIRED_CHAIN_CEILING_WITHOUT_DEADLINE
            ):
                # The attempt cap, or — with no wall-clock budget in scope —
                # the expired-chain ceiling at today's run_transactional default.
                logger.error(
                    "firestore_transaction_contention operation=%s attempt=%d/%d outcome=exhausted",
                    op_name,
                    attempt,
                    max_attempts,
                )
                raise FirestoreContentionExhausted(
                    f"Firestore transaction contention exhausted for {op_name}"
                ) from error

            delay = equal_jitter_delay(attempt, random_value)
            if deadline is not None and deadline - monotonic() < delay:
                # Never sleep past the deadline: after the attempts themselves,
                # the jitter would be the only remaining overspend.
                logger.error(
                    "firestore_transaction_contention operation=%s attempt=%d/%d outcome=deadline_exhausted "
                    "remaining_ms=%d delay_ms=%d",
                    op_name,
                    attempt,
                    max_attempts,
                    round((deadline - monotonic()) * 1000),
                    round(delay * 1000),
                )
                raise FirestoreContentionExhausted(
                    f"Firestore transaction retry deadline exhausted for {op_name}",
                    reason="deadline_exhausted",
                ) from error
            logger.warning(
                "firestore_transaction_contention operation=%s attempt=%d/%d outcome=retry delay_ms=%d",
                op_name,
                attempt,
                max_attempts,
                round(delay * 1000),
            )
            if on_retry is not None:
                try:
                    on_retry(attempt, error, delay)
                except Exception as cb_err:
                    logger.warning("firestore_transaction_on_retry_failed error=%s", type(cb_err).__name__)
            sleep(delay)

    raise AssertionError("unreachable")
