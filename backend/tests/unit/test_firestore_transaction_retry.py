"""Unit tests for Firestore transaction contention retry traversal, bounds, and jitter safety."""

import logging

import pytest
from google.api_core.exceptions import Aborted, InvalidArgument, RetryError

from database.firestore_transaction_retry import (
    FirestoreContentionExhausted,
    equal_jitter_delay,
    is_transaction_contention,
    run_with_transaction_contention_retry,
)


def test_is_transaction_contention_matches_direct_aborted_and_expired():
    assert is_transaction_contention(Aborted("read contention")) is True
    assert is_transaction_contention(InvalidArgument("The referenced transaction has expired")) is True
    assert is_transaction_contention(InvalidArgument("Bad field name")) is False
    assert is_transaction_contention(ValueError("unrelated")) is False
    assert is_transaction_contention("not-an-exception") is False  # type: ignore[arg-type]


def test_is_transaction_contention_native_sdk_retry_error():
    root = Aborted("commit contention")
    wrapper = RetryError("Deadline exceeded", cause=root)
    assert is_transaction_contention(wrapper) is True


def test_is_transaction_contention_traverses_explicit_cause_and_exception_group():
    root = Aborted("nested contention")
    try:
        try:
            raise root
        except Aborted as exc:
            raise RuntimeError("wrapped") from exc
    except RuntimeError as outer:
        assert is_transaction_contention(outer) is True

    group = ExceptionGroup("batch", [ValueError("other"), Aborted("group contention")])
    assert is_transaction_contention(group) is True


def test_is_transaction_contention_handles_cycles_safely():
    e1 = RuntimeError("e1")
    e2 = RuntimeError("e2")
    e1.__cause__ = e2
    e2.__cause__ = e1
    assert is_transaction_contention(e1) is False


def test_is_transaction_contention_context_does_not_retry():
    outer = RuntimeError("replacement error")
    outer.__context__ = Aborted("implicit context only")
    outer.__cause__ = None
    assert is_transaction_contention(outer) is False


def test_is_transaction_contention_excludes_unrelated_aborted_like_errors():
    class CustomAborted(Exception):
        code = 10
        grpc_status_code = "ABORTED"

    CustomAborted.__module__ = "stripe.error"
    assert is_transaction_contention(CustomAborted("not firestore")) is False


def test_input_validation_guards():
    with pytest.raises(ValueError, match="max_attempts must be positive"):
        run_with_transaction_contention_retry(lambda: None, lambda tx: None, operation_name="op", max_attempts=0)

    with pytest.raises(ValueError, match="max_attempts must be positive"):
        run_with_transaction_contention_retry(
            lambda: None, lambda tx: None, operation_name="op", max_attempts=True  # type: ignore[arg-type]
        )

    with pytest.raises(ValueError, match="operation_name must be a non-empty string"):
        run_with_transaction_contention_retry(lambda: None, lambda tx: None, operation_name="   ")

    with pytest.raises(TypeError, match="operation must be callable"):
        run_with_transaction_contention_retry(lambda: None, "nope", operation_name="op")  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), float("-inf"), 1e309])
def test_equal_jitter_delay_nan_inf_safety(bad_val):
    delay = equal_jitter_delay(1, random_value=lambda: bad_val)
    assert 0.1 <= delay <= 0.2


def test_equal_jitter_delay_overflow_safety():
    def bad_rng():
        raise OverflowError("overflow")

    delay = equal_jitter_delay(2, random_value=bad_rng)
    assert 0.2 <= delay <= 0.4


def test_retry_backoff_progression_and_cap():
    observed = [equal_jitter_delay(a, random_value=lambda: 1.0) for a in range(1, 6)]
    assert observed == pytest.approx([0.2, 0.4, 0.8, 1.0, 1.0])


def test_on_retry_hook_and_exception_isolation(caplog):
    attempts = 0
    hook_calls = []

    def op(_tx):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise Aborted("retry me")
        return "ok"

    def broken_hook(attempt, err, delay):
        hook_calls.append((attempt, type(err).__name__, delay))
        raise RuntimeError("hook boom")

    with caplog.at_level(logging.WARNING):
        res = run_with_transaction_contention_retry(
            lambda: object(),
            op,
            operation_name="test_op",
            max_attempts=4,
            sleep=lambda _: None,
            random_value=lambda: 0.5,
            on_retry=broken_hook,
        )

    assert res == "ok"
    assert len(hook_calls) == 2
    assert "firestore_transaction_on_retry_failed" in caplog.text


def test_exhausted_raises_firestore_contention_exhausted():
    with pytest.raises(FirestoreContentionExhausted) as exc_info:
        run_with_transaction_contention_retry(
            lambda: object(),
            lambda _tx: (_ for _ in ()).throw(Aborted("always aborted")),
            operation_name="always_fail",
            max_attempts=2,
            sleep=lambda _: None,
        )
    assert exc_info.value.reason == "attempts_exhausted"
