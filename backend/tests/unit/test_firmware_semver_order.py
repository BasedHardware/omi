"""Latest/stable firmware pick the highest version; publish time only breaks ties.

A backport (``3.0.20`` published after ``3.1.0``) used to win because candidates were
sorted by ``published_at`` alone, offering an older firmware as the newest one.
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

import routers.firmware as fw

# Versions below 3.0.28: later CV1 releases also need the encrypted-link gates
# (test_firmware_secure_link_gate.py), which are not what this file orders by.


def release(version, published, url=None):
    return {
        'tag_name': f'Omi_CV1_v{version}',
        'published_at': published,
        'body': f'<!-- KEY_VALUE_START\nrelease_firmware_version:{version}\nKEY_VALUE_END -->',
        'assets': [{'name': 'ota.zip', 'browser_download_url': url or f'https://example.com/{version}.zip'}],
    }


def _latest(releases):
    with patch.object(fw, 'get_omi_github_releases', AsyncMock(return_value=releases)):
        return asyncio.run(fw.get_latest_version('Omi CV 1', '3.0.10', '1', 'Omi', None))


def _stable(releases):
    with patch.object(fw, 'get_omi_github_releases', AsyncMock(return_value=releases)):
        return asyncio.run(fw.get_stable_version('Omi CV 1'))


@pytest.mark.parametrize('pick', [_latest, _stable])
def test_higher_version_beats_later_published_backport(pick):
    releases = [
        release('3.0.20', '2026-11-10T00:00:00Z'),  # backport, published Tuesday
        release('3.0.26', '2026-11-09T00:00:00Z'),  # newer line, published Monday
    ]
    assert pick(releases)['version'] == '3.0.26'


@pytest.mark.parametrize('pick', [_latest, _stable])
def test_equal_version_breaks_tie_by_published_at(pick):
    releases = [
        release('3.0.26', '2026-11-09T00:00:00Z', url='https://example.com/old.zip'),
        release('3.0.26', '2026-11-11T00:00:00Z', url='https://example.com/new.zip'),
    ]
    assert pick(releases)['zip_url'] == 'https://example.com/new.zip'
