"""Rule batch_cleanup_pace (SCA-8001): a fleet-wide rows-per-second pace with an expiring drain setting."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from config import reliability_experiments
from utils.batch_pipeline import cleanup_pace

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
DEFAULT = cleanup_pace.DEFAULT_ROWS_PER_SECOND


def until(delta):
    return (NOW + delta).isoformat().replace('+00:00', 'Z')


@pytest.mark.parametrize(
    'payload,expected',
    [
        (None, (DEFAULT, 'default')),
        ({'rows_per_second': 0}, (0.0, 'rule')),
        ({'rows_per_second': 30}, (30.0, 'rule')),
        ({'rows_per_second': DEFAULT}, (DEFAULT, 'rule')),
        # A drain pace needs an expiry, and ends on it.
        ({'rows_per_second': 295}, (DEFAULT, 'ignored')),
        ({'rows_per_second': 295, 'until': until(timedelta(days=3))}, (295.0, 'rule')),
        ({'rows_per_second': 295, 'until': until(-timedelta(seconds=1))}, (DEFAULT, 'expired')),
        ({'rows_per_second': 0, 'until': until(-timedelta(seconds=1))}, (DEFAULT, 'expired')),
        ({'rows_per_second': 295, 'until': until(timedelta(days=15))}, (DEFAULT, 'ignored')),
        ({'rows_per_second': 295, 'until': '2026-12-13T00:00:00'}, (DEFAULT, 'ignored')),  # no zone
        ({'rows_per_second': 295, 'until': 'soon'}, (DEFAULT, 'ignored')),
        (
            {'rows_per_second': cleanup_pace.MAX_ROWS_PER_SECOND + 1, 'until': until(timedelta(days=1))},
            (DEFAULT, 'ignored'),
        ),
        ({'rows_per_second': -1}, (DEFAULT, 'ignored')),
        ({'rows_per_second': True}, (DEFAULT, 'ignored')),
        ({'rows_per_second': '100'}, (DEFAULT, 'ignored')),
        ({'interval_seconds': 30}, (DEFAULT, 'ignored')),
        ([295], (DEFAULT, 'ignored')),
    ],
)
def test_payload_pace(payload, expected):
    assert cleanup_pace.payload_pace(None if payload is None else json.dumps(payload), NOW) == expected


@pytest.mark.parametrize('text', ['not json', '{"rows_per_second": NaN, "until": "x"}', '1e999', '[[[[', ''])
def test_any_operator_text_reads_as_the_default(text):
    assert cleanup_pace.payload_pace(text, NOW) == (DEFAULT, 'ignored')


def test_the_rule_is_read_through_the_admits_everyone_read(monkeypatch, caplog):
    seen = []

    def payload(key):
        seen.append(key)
        return json.dumps({'rows_per_second': 100, 'until': until(timedelta(days=2))})

    monkeypatch.setattr(reliability_experiments, 'payload_for_everyone', payload)
    caplog.set_level('INFO')
    assert cleanup_pace.rows_per_second(NOW) == 100.0
    assert cleanup_pace.rows_per_second(NOW) == 100.0
    assert seen == [reliability_experiments.BATCH_CLEANUP_PACE_FLAG_KEY] * 2
    # One line per payload edit, with the value only.
    lines = [r.getMessage() for r in caplog.records if 'event=batch_cleanup_pace' in r.getMessage()]
    assert lines == ['event=batch_cleanup_pace outcome=rule rows_per_second=100']
    assert cleanup_pace.PACE.labels(source='rule')._value.get() == 100.0


def test_no_rule_or_an_unreadable_store_keeps_the_shipped_pace(monkeypatch):
    monkeypatch.setattr(reliability_experiments, '_everyone_payload', None)
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    assert cleanup_pace.rows_per_second(NOW) == DEFAULT

    def unreadable(_key):
        raise RuntimeError('flag store unavailable')

    monkeypatch.setattr(reliability_experiments, '_everyone_payload', unreadable)
    assert cleanup_pace.rows_per_second(NOW) == DEFAULT


def test_the_shipped_pace_keeps_up_with_inflow_and_the_ceiling_stays_under_the_index_limit():
    # About 2.5M rows come due a day (29 a second, ro-prod 2026-12-10).
    assert DEFAULT * 86400 > 1.3 * 2_500_000
    assert cleanup_pace.MAX_ROWS_PER_SECOND < 500
