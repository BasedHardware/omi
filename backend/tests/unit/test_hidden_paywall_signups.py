"""A released version left in hidden_versions must page within hours; a version in review must not."""

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from database import app_review_config, redis_db
from utils import hidden_paywall_signups as signups

MONITORING = Path(__file__).resolve().parents[2] / 'charts/monitoring'
UTC = timezone.utc
RELEASED = datetime(2026, 12, 19, 2, 53, tzinfo=UTC)
# iOS 1.0.615 sign-up times (UTC, times only) after it went live while still hidden.
DECEMBER_SIGNUPS = [
    datetime(2026, 12, 19, int(hhmm[:2]), int(hhmm[3:]), tzinfo=UTC)
    for hhmm in '03:22 03:27 03:47 03:51 03:58 03:59 04:03 04:04 04:09 04:14 04:16 05:05 05:10 05:16'.split()
]


@pytest.fixture
def world(monkeypatch):
    """Real config matching, dedupe and counter over in-memory Firestore and Redis values."""
    state = SimpleNamespace(now=RELEASED, signed_up={}, claimed=set(), hidden=['1.0.547+20', '1.0.615'], reads=0)

    def signup_at(uid):
        state.reads += 1
        return state.signed_up.get(uid)

    def redis_set(key, value, ex, nx):
        assert nx and ex > signups.NEW_ACCOUNT_AGE.total_seconds()
        if key in state.claimed:
            return None
        state.claimed.add(key)
        return True

    monkeypatch.setattr(signups, '_now_utc', lambda: state.now)
    monkeypatch.setattr(signups, 'get_signup_at', signup_at)
    monkeypatch.setattr(redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', SimpleNamespace(set=redis_set))
    monkeypatch.setattr(app_review_config, 'get_review_config', lambda platform: {'hidden_versions': state.hidden})
    return state


def count(platform='ios'):
    return signups.OMI_APP_REVIEW_HIDDEN_SIGNUPS_TOTAL.labels(platform=platform)._value.get()


def rule():
    rules = json.loads((MONITORING / 'alerts/app-review-config.json').read_text())
    (found,) = [r for r in rules if r['uid'] == 'omi-app-review-hidden-live-version']
    return found


def first_page(world, requests):
    """Replay (time, uid, version) requests; return when the committed rule's threshold is first met."""
    expression = rule()['data'][0]['model']['expr']
    match = re.search(r'omi_app_review_hidden_signups_total\{.*\}\[(\d+)h\]\)\)\) >= bool (\d+)$', expression)
    window, threshold = timedelta(hours=int(match[1])), int(match[2])
    counted = []
    for when, uid, version in requests:
        world.now = when
        before = count()
        signups.record_hidden_signup(uid, 'ios', version)
        counted += [when] * int(count() - before)
        if len([t for t in counted if when - t <= window]) >= threshold:
            return when
    return None


def test_december_released_version_pages_within_two_hours(world):
    requests = []
    for i, when in enumerate(DECEMBER_SIGNUPS):
        world.signed_up[f'new-{i}'] = when
        requests += [(when, f'new-{i}', '1.0.615')] * 3  # the app reads its subscription more than once

    paged = first_page(world, requests)

    assert paged is not None and paged - RELEASED < timedelta(hours=2)


def test_version_truly_in_review_never_pages(world):
    start = datetime(2026, 12, 18, 9, 1, tzinfo=UTC)
    world.signed_up = {'reviewer-1': start, 'reviewer-2': start + timedelta(hours=1)}
    world.signed_up.update({f'tester-{i}': start - timedelta(days=30) for i in range(40)})
    requests = [
        (start + timedelta(minutes=5 * step), uid, '1.0.615') for step in range(12, 200) for uid in world.signed_up
    ]
    before = count()

    assert first_page(world, requests) is None
    assert count() - before == 2


def test_versions_that_show_the_paywall_cost_no_reads(world):
    world.signed_up['new'] = RELEASED
    before = count()

    signups.record_hidden_signup('new', 'ios', '1.0.614')
    signups.record_hidden_signup('new', 'macos', '1.0.615')
    signups.record_hidden_signup('new', None, None)

    assert (count() - before, world.reads) == (0, 0)


def test_unstamped_account_is_counted_on_its_next_read(world):
    before = count()
    signups.record_hidden_signup('new', 'iOS', '1.0.615')
    assert count() == before

    world.signed_up['new'] = RELEASED
    signups.record_hidden_signup('new', 'iOS', '1.0.615')
    assert count() == before + 1


def test_a_failed_read_neither_counts_nor_raises(world, monkeypatch):
    world.signed_up['new'] = RELEASED

    def down(*args, **kwargs):
        raise RedisConnectionError('down')

    monkeypatch.setattr(redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', SimpleNamespace(set=down))
    before = count()
    signups.record_hidden_signup('new', 'ios', '1.0.615')
    assert count() == before


def test_rule_is_live_in_both_exports_and_quiet_without_data():
    combined = json.loads((MONITORING / 'alert-rules.json').read_text())
    assert [r for r in combined if r['uid'] == rule()['uid']] == [rule()]
    assert not rule()['isPaused'] and rule()['noDataState'] == 'OK'
    assert rule()['data'][0]['datasourceUid'] == 'gmp-cloud-run'
