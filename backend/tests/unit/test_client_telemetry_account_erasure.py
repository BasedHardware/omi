"""Every telemetry collection that names an account is on the account wipe's list."""

from datetime import datetime, timezone

from config import client_telemetry as contract
from database import client_telemetry as store
from database.owner_data_registry import owner_stores


def test_rows_that_name_an_account_are_erased_with_it():
    declared = {name: field for name, field, _keep in owner_stores()}
    now = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
    observation = {
        'event_id': 'event-1',
        'content_hash': 'digest',
        'day': '2026-12-25',
        'series_key': 'series',
        'dimensions': {},
        'durations': {},
        'occurred_at': contract.iso_z(now),
        'platform': 'macos',
        'channel': 'stable',
        'family': 'upload',
        'attributes': {'attempt_id': 'attempt-1', 'phase': 'started'},
    }
    plan = contract.plan_batch(
        owner='uid-1', observations=[observation], now=now, rate=None, dedup={}, attempts={}, days={}
    )
    rows = {
        store.RATE: plan['rate'],
        store.DEDUP: plan['dedup']['event-1'],
        store.OBSERVATIONS: plan['observations']['event-1'],
        store.ATTEMPTS: plan['attempts']['attempt-1'],
    }
    for collection, row in rows.items():
        assert row[declared.get(collection, '')] == 'uid-1', collection
