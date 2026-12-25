"""The pinned zone data knows the 2026 Canadian changes, is what the images read, and is not stale."""

import tomllib
import zoneinfo
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from utils.other.notifications import _get_timezones_grouped_by_hour
from utils.task_intelligence.reminder_policy import resolve_due

BACKEND = Path(__file__).resolve().parents[2]
LOCKS = sorted([*BACKEND.glob('pylock*.toml'), *BACKEND.glob('*/pylock*.toml')])
MAX_AGE = timedelta(days=400)


@pytest.fixture
def pinned_zone_files():
    """zoneinfo without this machine's own files, which would hide an old pin."""
    zoneinfo.ZoneInfo.clear_cache()
    zoneinfo.reset_tzpath([])
    yield
    zoneinfo.reset_tzpath()
    zoneinfo.ZoneInfo.clear_cache()


@pytest.mark.parametrize(
    ('zone', 'hours'), [('America/Vancouver', -7), ('America/Edmonton', -6), ('America/Winnipeg', -5)]
)
def test_provinces_that_kept_summer_time(pinned_zone_files, zone, hours):
    offset = timezone(timedelta(hours=hours))
    assert zone in _get_timezones_grouped_by_hour(datetime(2026, 12, 25, 22, tzinfo=offset))[22]
    said_at = datetime(2026, 12, 24, 12, tzinfo=offset)
    due = resolve_due('2026-12-25T09:00', source_at=said_at, capture_timezone=zone)
    assert due.instant == datetime(2026, 12, 25, 9, tzinfo=offset)


@pytest.mark.parametrize(
    'dockerfile',
    [
        'Dockerfile',
        'Dockerfile.roles',
        'Dockerfile.desktop_backend',
        'pusher/Dockerfile',
        'modal/Dockerfile.notifications_job',
    ],
)
def test_images_read_the_pinned_rules(dockerfile):
    python = '.'.join((BACKEND / '.python-version').read_text().strip().split('.')[:2])
    line = f'ENV PYTHONTZPATH=/opt/venv/lib/python{python}/site-packages/pytz/zoneinfo\n'
    assert line in (BACKEND / dockerfile).read_text()


@pytest.mark.parametrize('lock', LOCKS, ids=lambda path: str(path.relative_to(BACKEND)))
def test_locked_zone_data_is_about_a_year_old_at_most(lock):
    packages = [p for p in tomllib.loads(lock.read_text())['packages'] if p['name'] in ('pytz', 'tzdata')]
    assert packages
    for package in packages:
        age = datetime.now(timezone.utc) - package['sdist']['upload-time']
        assert age <= MAX_AGE, (
            f"{package['name']} {package['version']} is {age.days} days old. Governments change clocks every year: "
            'raise pytz and tzdata in the requirements files, then run backend/scripts/update-python-lock.sh.'
        )
