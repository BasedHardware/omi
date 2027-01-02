import logging
from unittest.mock import MagicMock, patch

from database import firestore_cache as fc
from database import firestore_cache_metrics as fcm


class FakeRedis:
    """Minimal Redis stub; get_or_fetch never touches it while the cache is disabled."""

    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, ex=None):
        self.store[key] = value
        return True

    def delete(self, key):
        self.store.pop(key, None)
        return 1


def test_record_request_normal():
    with patch.object(fcm.FIRESTORE_CACHE_REQUESTS, 'labels') as mock_labels:
        mock_counter = MagicMock()
        mock_labels.return_value = mock_counter

        fcm.record_request('user_profile', 'hit')
        mock_labels.assert_called_once_with(namespace='user_profile', result='hit')
        mock_counter.inc.assert_called_once_with()


def test_record_request_labels_failure_does_not_raise():
    # record_request must safely degrade and not crash the caller if the
    # Prometheus client raises.
    with patch.object(fcm.FIRESTORE_CACHE_REQUESTS, 'labels', side_effect=Exception('Prometheus client error')):
        # Should not raise exception
        fcm.record_request('user_profile', 'hit')


def test_record_request_none_inputs_use_unknown():
    with patch.object(fcm.FIRESTORE_CACHE_REQUESTS, 'labels') as mock_labels:
        mock_counter = MagicMock()
        mock_labels.return_value = mock_counter

        fcm.record_request(None, None)
        mock_labels.assert_called_once_with(namespace='unknown', result='unknown')
        mock_counter.inc.assert_called_once_with()


def test_observe_fetch_normal():
    with patch.object(fcm.FIRESTORE_CACHE_FETCH_SECONDS, 'labels') as mock_labels:
        mock_hist = MagicMock()
        mock_labels.return_value = mock_hist

        fcm.observe_fetch('user_profile', 0.125)
        mock_labels.assert_called_once_with(namespace='user_profile')
        mock_hist.observe.assert_called_once_with(0.125)


def test_observe_fetch_negative_or_nan_safely_handled():
    # If seconds is negative, NaN, or infinite, observe_fetch must not crash
    # the caller and must not record the invalid duration.
    with patch.object(fcm.FIRESTORE_CACHE_FETCH_SECONDS, 'labels') as mock_labels:
        mock_hist = MagicMock()
        mock_labels.return_value = mock_hist

        # Test negative value
        fcm.observe_fetch('user_profile', -0.5)
        mock_hist.observe.assert_not_called()

        # Test NaN or Inf
        fcm.observe_fetch('user_profile', float('nan'))
        mock_hist.observe.assert_not_called()
        fcm.observe_fetch('user_profile', float('inf'))
        mock_hist.observe.assert_not_called()


def test_observe_fetch_non_numeric_does_not_raise():
    # A non-numeric duration fails float() inside observe_fetch and must be
    # swallowed, never reaching the Prometheus client.
    with patch.object(fcm.FIRESTORE_CACHE_FETCH_SECONDS, 'labels') as mock_labels:
        mock_hist = MagicMock()
        mock_labels.return_value = mock_hist

        fcm.observe_fetch('user_profile', 'abc')
        mock_labels.assert_not_called()
        mock_hist.observe.assert_not_called()


def test_observe_fetch_exception_suppressed():
    with patch.object(fcm.FIRESTORE_CACHE_FETCH_SECONDS, 'labels', side_effect=RuntimeError('Metrics registry broken')):
        fcm.observe_fetch('user_profile', 1.0)


def test_observe_payload_normal():
    with patch.object(fcm.FIRESTORE_CACHE_PAYLOAD_BYTES, 'labels') as mock_labels:
        mock_hist = MagicMock()
        mock_labels.return_value = mock_hist

        fcm.observe_payload('user_profile', 2048)
        mock_labels.assert_called_once_with(namespace='user_profile')
        mock_hist.observe.assert_called_once_with(2048)


def test_observe_payload_negative_does_not_observe():
    # -10 is rejected before labels() runs, so the client is never touched.
    with patch.object(fcm.FIRESTORE_CACHE_PAYLOAD_BYTES, 'labels') as mock_labels:
        mock_hist = MagicMock()
        mock_labels.return_value = mock_hist

        fcm.observe_payload('user_profile', -10)
        mock_labels.assert_not_called()
        mock_hist.observe.assert_not_called()


def test_observe_payload_labels_failure_does_not_raise():
    # A valid size whose labels() call raises must not propagate.
    with patch.object(fcm.FIRESTORE_CACHE_PAYLOAD_BYTES, 'labels', side_effect=ValueError('Invalid value')):
        # Should not raise exception
        fcm.observe_payload('user_profile', 2048)


def test_observe_payload_float_coerced_to_int():
    with patch.object(fcm.FIRESTORE_CACHE_PAYLOAD_BYTES, 'labels') as mock_labels:
        mock_hist = MagicMock()
        mock_labels.return_value = mock_hist

        fcm.observe_payload('user_profile', 2048.9)
        mock_labels.assert_called_once_with(namespace='user_profile')
        mock_hist.observe.assert_called_once_with(2048)


def test_get_or_fetch_returns_payload_when_fetch_metric_raises(monkeypatch):
    # Regression for the change: _fetch() observes the duration in a finally
    # block, so a raising Prometheus client used to replace the fetch_fn
    # payload with the metrics exception. With the hardened observe_fetch
    # the payload must still come back.
    fake = FakeRedis()
    monkeypatch.setattr(fc, 'r', fake)
    monkeypatch.delenv('FIRESTORE_CACHE_ENABLED', raising=False)
    monkeypatch.delenv('FIRESTORE_CACHE_TEST_PROJECTION_ENABLED', raising=False)

    policy = fc.CachePolicy(namespace='test_projection', ttl_seconds=60)

    with patch.object(
        fcm.FIRESTORE_CACHE_FETCH_SECONDS, 'labels', side_effect=RuntimeError('Prometheus registry broken')
    ):
        assert fc.get_or_fetch(policy, 'uid_1', lambda: {'value': 'from-firestore'}) == {'value': 'from-firestore'}


def test_metric_failure_logs_once_per_exception_type(caplog):
    # A broken registry must not emit a traceback per cache event: the first
    # failure of each (operation, exception type) logs with exc_info, repeats
    # of the same type are suppressed, a different type logs again. Callers
    # never see the exception either way.
    fcm._logged_metric_failures.clear()
    try:
        with caplog.at_level(logging.WARNING, logger='database.firestore_cache_metrics'):
            with patch.object(fcm.FIRESTORE_CACHE_REQUESTS, 'labels', side_effect=RuntimeError('registry broken')):
                fcm.record_request('user_profile', 'hit')
                fcm.record_request('user_profile', 'hit')
            with patch.object(fcm.FIRESTORE_CACHE_REQUESTS, 'labels', side_effect=ValueError('bad label')):
                fcm.record_request('user_profile', 'hit')
        records = [r for r in caplog.records if 'record_request failed' in r.getMessage()]
        assert len(records) == 2
        assert records[0].exc_info is not None and records[0].exc_info[0] is RuntimeError
        assert records[1].exc_info is not None and records[1].exc_info[0] is ValueError
    finally:
        fcm._logged_metric_failures.clear()
