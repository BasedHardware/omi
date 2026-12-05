from concurrent.futures import Future

import pytest

from utils.other.request_deadline import (
    RequestDeadlineExceeded,
    future_result_within_request_deadline,
    reset_request_deadline,
    set_request_deadline,
)


def test_completed_worker_returns_within_request_deadline():
    future = Future()
    future.set_result('complete')
    token = set_request_deadline(1)
    try:
        assert future_result_within_request_deadline(future) == 'complete'
    finally:
        reset_request_deadline(token)


def test_pending_worker_wait_stops_at_request_deadline():
    future = Future()
    token = set_request_deadline(0.01)
    try:
        with pytest.raises(RequestDeadlineExceeded, match='waiting for a worker'):
            future_result_within_request_deadline(future)
    finally:
        reset_request_deadline(token)
