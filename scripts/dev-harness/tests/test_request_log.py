"""A harness backend records its HTTP answers: production leaves that to its load balancer, a local stack has none."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(REPO_ROOT / "backend"))

from dev_harness import log_timestamps  # noqa: E402

omi_logging = pytest.importorskip("omi_logging")


def _request(method: str, path: str, status: int) -> logging.LogRecord:
    # uvicorn's access record: (client, method, path, http version, status)
    return logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 0, '%s - "%s %s HTTP/%s" %d', ("127.0.0.1:5", method, path, "1.1", status), None
    )


@pytest.fixture
def platform_access_filter():
    """The filter backend/main.py installs (access_policy='platform'): every request line off."""
    access = logging.getLogger("uvicorn.access")
    saved = list(access.filters)
    access.filters.clear()
    installed = omi_logging.AccessFilter(off=True)
    access.addFilter(installed)
    yield installed
    access.filters[:] = saved


def test_an_end_refused_with_429_is_logged(platform_access_filter) -> None:
    refused = _request("POST", "/v1/conversations", 429)
    assert not platform_access_filter.filter(refused)  # production's entrypoint drops it
    assert log_timestamps.keep_request_lines() == 1
    assert platform_access_filter.filter(refused)
    assert platform_access_filter.filter(_request("POST", "/v1/conversations", 200))


def test_health_probes_stay_quiet(platform_access_filter) -> None:
    log_timestamps.keep_request_lines()
    assert not platform_access_filter.filter(_request("GET", "/v1/health", 200))
    assert platform_access_filter.filter(_request("GET", "/v1/health", 503))


def test_switching_twice_is_a_no_op(platform_access_filter) -> None:
    assert log_timestamps.keep_request_lines() == 1
    assert log_timestamps.keep_request_lines() == 0


def test_query_strings_never_reach_the_log(platform_access_filter) -> None:
    log_timestamps.keep_request_lines()
    record = _request("GET", "/v1/sync/audio/c1/urls?token=secret-value&x=1", 200)
    for log_filter in logging.getLogger("uvicorn.access").filters:
        assert log_filter.filter(record)
    assert "secret-value" not in record.getMessage()
    assert "/v1/sync/audio/c1/urls?[redacted]" in record.getMessage()


def test_the_redaction_is_installed_once(platform_access_filter) -> None:
    log_timestamps.keep_request_lines()
    log_timestamps.keep_request_lines()
    redactors = [f for f in logging.getLogger("uvicorn.access").filters if type(f).__name__ == "_RedactQuery"]
    assert len(redactors) == 1


@pytest.mark.parametrize(
    ("target", "logged"),
    [
        ("/v2/messages/shared/abc123TOKEN", "/v2/messages/shared/[redacted]"),
        ("/v1/action-items/shared/tok_9?x=1", "/v1/action-items/shared/[redacted]?[redacted]"),
        ("/v1/conversations/c1", "/v1/conversations/c1"),
        ("/v1/conversations", "/v1/conversations"),
    ],
)
def test_share_link_tokens_in_the_path_are_redacted(target: str, logged: str) -> None:
    assert log_timestamps.redact_target(target) == logged
