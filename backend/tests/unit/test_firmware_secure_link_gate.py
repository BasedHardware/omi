"""CV1 firmware from 3.0.25 needs an encrypted, bonded link: its OTA offer is gated.

Every offer path (latest, stable, named version) must check the calling app build
against the release's app floors, the installed loader against its guard, and the
pilot audience, with real KV parsing and mocked GitHub reads.
"""

import hashlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routers.firmware as fw

QUALIFIED = 'a' * 64
STOCK = 'b' * 64
OWNER_UID = 'owner-uid'
OWNER_HASH = hashlib.sha256(OWNER_UID.encode()).hexdigest()
OWNER_DEVICE = hashlib.sha256(b'CV1-OWNER-SERIAL').hexdigest()
OTHER_DEVICE = hashlib.sha256(b'CV1-OTHER-SERIAL').hexdigest()

GATES = (
    f'required_bootloader_sha256:{QUALIFIED}\n'
    'minimum_app_version:1.0.540\n'
    'minimum_app_version_code:700\n'
    'minimum_app_version_code_ios:710\n'
)
PILOT = f'rollout_percent:0\nallow_uid_sha256:{OWNER_HASH}\nallow_device_sha256:{OWNER_DEVICE}\n'


def release(version, policy, published='2026-11-29T00:00:00Z'):
    return {
        'tag_name': f'Omi_CV1_v{version}',
        'published_at': published,
        'body': f'<!-- KEY_VALUE_START\nrelease_firmware_version:{version}\n{policy}KEY_VALUE_END -->',
        'assets': [{'name': 'ota.zip', 'browser_download_url': f'https://example.com/{version}.zip'}],
    }


def app_headers(platform='ios', version='1.0.540+710', build='710'):
    headers = {'Authorization': 'Bearer t'}
    if platform is not None:
        headers['X-App-Platform'] = platform
    if version is not None:
        headers['X-App-Version'] = version
    if build is not None:
        headers['X-App-Build'] = build
    return headers


def get(route, releases, headers, uid=OWNER_UID, device_id=OWNER_DEVICE, loader=QUALIFIED, version='3.0.25'):
    app = FastAPI()
    app.include_router(fw.router)
    params = {'device_model': 'Omi CV 1'}
    if loader is not None:
        params['bootloader_sha256'] = loader
    if route == 'latest':
        params.update(firmware_revision='3.0.21', hardware_revision='1', manufacturer_name='Omi')
    if route == 'version':
        params['version'] = version
    if device_id is not None and route != 'stable':
        params['device_id'] = device_id
    with patch.object(fw, 'get_omi_github_releases', AsyncMock(return_value=releases)), patch.object(
        fw, '_verified_uid', MagicMock(return_value=uid)
    ):
        with TestClient(app) as client:
            return client.get(f'/v2/firmware/{route}', params=params, headers=headers)


PILOT_RELEASE = [release('3.0.25', GATES + PILOT)]


@pytest.mark.parametrize('route', ['latest', 'version'])
def test_owner_device_on_qualified_loader_and_verified_app_gets_the_pilot(route):
    response = get(route, PILOT_RELEASE, app_headers())
    assert response.status_code == 200
    assert response.json()['version'] == '3.0.25'


@pytest.mark.parametrize('route', ['latest', 'version'])
@pytest.mark.parametrize(
    'override',
    [
        {'loader': STOCK},  # stock loader
        {'loader': None},  # unidentified loader
        {'uid': 'someone-else'},  # second account, owner's unit
        {'uid': None},  # unauthenticated
        {'device_id': OTHER_DEVICE},  # owner's account, another unit
        {'device_id': None},  # unit without a serial
    ],
)
def test_everyone_else_is_held_back_on_every_path(route, override):
    assert get(route, PILOT_RELEASE, app_headers(), **override).status_code == 404


@pytest.mark.parametrize('route', ['latest', 'version'])
@pytest.mark.parametrize(
    'headers',
    [
        app_headers(version='1.0.539+709', build='709'),  # preceding store build
        app_headers(version='1.0.540+700', build='700'),  # below the iOS build floor
        app_headers(version='1.0.539+720', build='720'),  # build passes, version does not
        app_headers(platform=None),
        app_headers(version=None),
        app_headers(build=None),
        app_headers(build='seven'),
        app_headers(platform='macos'),
        {'Authorization': 'Bearer t'},  # no app headers at all
    ],
)
def test_preceding_or_unidentified_app_builds_are_held_back(route, headers):
    assert get(route, PILOT_RELEASE, headers).status_code == 404


def test_platform_build_floor_overrides_the_shared_one():
    android = app_headers(platform='android', version='1.0.540+700', build='700')
    assert get('latest', PILOT_RELEASE, android).status_code == 200
    ios = app_headers(platform='ios', version='1.0.540+700', build='700')
    assert get('latest', PILOT_RELEASE, ios).status_code == 404


@pytest.mark.parametrize(
    'gates',
    [
        GATES.replace(f'required_bootloader_sha256:{QUALIFIED}\n', ''),
        GATES.replace('minimum_app_version:1.0.540\n', ''),
        'required_bootloader_sha256:{}\nminimum_app_version:1.0.540\n'.format(QUALIFIED),  # no build floor at all
        GATES.replace('minimum_app_version:1.0.540', 'minimum_app_version:latest'),
    ],
)
@pytest.mark.parametrize('route', ['latest', 'version'])
def test_a_secure_link_release_without_every_gate_is_never_offered(gates, route):
    releases = [release('3.0.25', gates + 'rollout_percent:100\n')]
    assert get(route, releases, app_headers()).status_code == 404


def test_named_version_keeps_the_rollout_of_a_secure_link_release():
    releases = [release('3.0.25', GATES + 'rollout_percent:0\n')]
    assert get('version', releases, app_headers()).status_code == 404
    full = [release('3.0.25', GATES + 'rollout_percent:100\n')]
    assert get('version', full, app_headers()).status_code == 200


def test_staged_release_is_not_the_stable_target_and_older_firmware_still_is():
    releases = [release('3.0.25', GATES + PILOT), release('3.0.24', '', published='2026-11-20T00:00:00Z')]
    response = get('stable', releases, app_headers())
    assert response.status_code == 200
    assert response.json()['version'] == '3.0.24'
    # The owner still gets the pilot from the update check, not other firmware.
    assert get('latest', releases, app_headers()).json()['version'] == '3.0.25'
    # Anyone else is offered the older release.
    assert get('latest', releases, app_headers(), uid='someone-else').json()['version'] == '3.0.24'


def test_released_secure_link_firmware_is_stable_only_for_qualified_clients():
    releases = [release('3.0.25', GATES + 'rollout_percent:100\n')]
    assert get('stable', releases, app_headers()).status_code == 200
    assert get('stable', releases, app_headers(version='1.0.539+709', build='709')).status_code == 404
    assert get('stable', releases, app_headers(), loader=STOCK).status_code == 404


def test_older_firmware_keeps_named_version_support_and_reverts():
    releases = [release('3.0.24', 'rollout_percent:0\n')]
    response = get('version', releases, {}, uid=None, device_id=None, loader=None, version='3.0.24')
    assert response.status_code == 200


@pytest.mark.parametrize('devices', ['', 'not-a-hash', f'{OWNER_DEVICE},'])
def test_malformed_device_allowlist_fails_closed(devices):
    releases = [release('3.0.25', GATES + f'rollout_percent:100\nallow_device_sha256:{devices}\n')]
    assert get('latest', releases, app_headers()).status_code == 404


@pytest.mark.parametrize(
    'audience',
    [
        f'allow_device_sha256:{OWNER_DEVICE}\n',  # unit only
        f'allow_uid_sha256:{OWNER_HASH}\n',  # account only: covers every unit it owns
        'channels:beta\n',  # a channel never grants a secure-link pilot
        f'allow_uid_sha256:{OWNER_HASH}\nchannels:beta\n',
    ],
)
def test_pilot_needs_both_owner_and_unit(audience):
    releases = [release('3.0.25', GATES + 'rollout_percent:0\n' + audience)]
    headers = app_headers() | {'X-Omi-App-Channel': 'beta'}
    assert get('latest', releases, headers).status_code == 404
    assert get('version', releases, headers).status_code == 404


def test_pilot_owner_must_also_be_in_a_declared_channel():
    releases = [release('3.0.25', GATES + PILOT + 'channels:beta\n')]
    assert get('latest', releases, app_headers() | {'X-Omi-App-Channel': 'beta'}).status_code == 200
    assert get('latest', releases, app_headers() | {'X-Omi-App-Channel': 'store'}).status_code == 404


def _cohort_device(percent, inside=True):
    for i in range(10000):
        device = hashlib.sha256(f'unit-{i}'.encode()).hexdigest()
        bucket = int.from_bytes(hashlib.sha256(device.encode()).digest()[:8], 'big') % 100
        if (bucket < percent) == inside and device not in (OWNER_DEVICE, OTHER_DEVICE):
            return device
    raise AssertionError('no device found')


def test_ramp_starts_only_once_the_pilot_metadata_is_in_place():
    inside = _cohort_device(10)
    outside = _cohort_device(10, inside=False)
    bare = [release('3.0.25', GATES + 'rollout_percent:10\n')]
    assert get('latest', bare, app_headers(), uid='someone-else', device_id=inside).status_code == 404
    piloted = [release('3.0.25', GATES + PILOT.replace('rollout_percent:0', 'rollout_percent:10'))]
    assert get('latest', piloted, app_headers(), uid='someone-else', device_id=inside).status_code == 200
    assert get('latest', piloted, app_headers(), uid='someone-else', device_id=outside).status_code == 404
    assert get('latest', piloted, app_headers()).status_code == 200  # the pilot unit stays in


# 3.0.21 cannot report its installed loader: a unit-bound bench measurement stands in for it.

MEASURED = f'measured_bootloader_sha256:{OWNER_DEVICE}={QUALIFIED}\n'


def test_measured_loader_bridges_a_unit_that_cannot_report_one():
    releases = [release('3.0.25', GATES + PILOT + MEASURED)]
    assert get('latest', releases, app_headers(), loader=None).status_code == 200
    assert get('version', releases, app_headers(), loader=None).status_code == 200


@pytest.mark.parametrize(
    'measured,loader,device',
    [
        ('', None, OWNER_DEVICE),  # no measurement: an unknown loader stays out
        (f'measured_bootloader_sha256:{OWNER_DEVICE}={STOCK}\n', None, OWNER_DEVICE),  # measured stock loader
        (f'measured_bootloader_sha256:{OTHER_DEVICE}={QUALIFIED}\n', None, OWNER_DEVICE),  # another unit's
        (MEASURED, STOCK, OWNER_DEVICE),  # the unit reports a loader that disagrees
        (f'measured_bootloader_sha256:{OWNER_DEVICE}={STOCK}\n', QUALIFIED, OWNER_DEVICE),  # and the other way
        (f'measured_bootloader_sha256:{OWNER_DEVICE}={QUALIFIED},bad\n', QUALIFIED, OWNER_DEVICE),  # malformed
        (MEASURED, None, None),  # a unit without a serial cannot be matched
    ],
)
def test_measured_loader_fails_closed(measured, loader, device):
    releases = [release('3.0.25', GATES + PILOT + measured)]
    assert get('latest', releases, app_headers(), loader=loader, device_id=device).status_code == 404
