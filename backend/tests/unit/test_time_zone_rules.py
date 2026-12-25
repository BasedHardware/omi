"""The pinned zone data knows the 2026 Canadian changes, is what the images read, and is not stale."""

import tomllib
from datetime import datetime, timedelta, timezone
from importlib import resources
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import pytz

BACKEND = Path(__file__).resolve().parents[2]
CHRISTMAS = datetime(2026, 12, 25, 12)
LOCKS = sorted([*BACKEND.glob('pylock*.toml'), *BACKEND.glob('*/pylock*.toml')])
MAX_AGE = timedelta(days=400)


@pytest.mark.parametrize(
    ('zone', 'hours'), [('America/Vancouver', -7), ('America/Edmonton', -6), ('America/Winnipeg', -5)]
)
def test_provinces_that_kept_summer_time(zone, hours):
    assert pytz.timezone(zone).localize(CHRISTMAS).utcoffset() == timedelta(hours=hours)
    # Not ZoneInfo(zone): that reads this machine's own files first and would hide an old pin.
    with resources.files('tzdata').joinpath('zoneinfo', *zone.split('/')).open('rb') as rules:
        assert CHRISTMAS.replace(tzinfo=ZoneInfo.from_file(rules)).utcoffset() == timedelta(hours=hours)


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
