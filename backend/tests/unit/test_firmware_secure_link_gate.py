"""CV1 firmware from 3.0.28 needs an encrypted, bonded link: its OTA offer is gated.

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
# 3.0.21 has no DIS serial: the app identifies the unit by the Bluetooth
# identifier it connects to, lowercased and hashed.
OWNER_IPHONE_PERIPHERAL = hashlib.sha256(b'e621e1f8-c36c-495a-93fc-0c247a3e6e5f').hexdigest()
OWNER_ANDROID_PERIPHERAL = hashlib.sha256(b'c6:05:04:03:02:01').hexdigest()
OTHER_PERIPHERAL = hashlib.sha256(b'd6:15:14:13:12:11').hexdigest()

GATES = (
    f'required_bootloader_sha256:{QUALIFIED}\n'
    'minimum_app_version:1.0.540\n'
    'minimum_app_version_code:700\n'
    'minimum_app_version_code_ios:710\n'
)
PILOT = f'rollout_percent:0\nallow_uid_sha256:{OWNER_HASH}\nallow_device_sha256:{OWNER_DEVICE}\n'


def release(version, policy, published='2026-11-29T00:00:00Z', tag=None):
    return {
        'tag_name': tag or f'Omi_CV1_v{version}',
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


def get(
    route,
    releases,
    headers,
    uid=OWNER_UID,
    device_id=OWNER_DEVICE,
    loader=QUALIFIED,
    version='3.0.28',
    peripheral_id=None,
):
    app = FastAPI()
    app.include_router(fw.router)
    params = {'device_model': 'Omi CV 1'}
    if loader is not None:
        params['bootloader_sha256'] = loader
    if route == 'latest':
        params.update(firmware_revision='3.0.21', hardware_revision='1', manufacturer_name='Omi')
    if route == 'version':
        params['version'] = version
    if device_id is not None:
        params['device_id'] = device_id
    if peripheral_id is not None and route != 'stable':
        params['peripheral_id'] = peripheral_id
    with patch.object(fw, 'get_omi_github_releases', AsyncMock(return_value=releases)), patch.object(
        fw, '_verified_uid', MagicMock(return_value=uid)
    ):
        with TestClient(app) as client:
            return client.get(f'/v2/firmware/{route}', params=params, headers=headers)


PILOT_RELEASE = [release('3.0.28', GATES + PILOT)]


@pytest.mark.parametrize('route', ['latest', 'version'])
def test_owner_device_on_qualified_loader_and_verified_app_gets_the_pilot(route):
    response = get(route, PILOT_RELEASE, app_headers())
    assert response.status_code == 200
    assert response.json()['version'] == '3.0.28'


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
    releases = [release('3.0.28', gates + 'rollout_stage:ramp\nrollout_percent:100\n')]
    assert get(route, releases, app_headers()).status_code == 404


def test_named_version_keeps_the_rollout_of_a_secure_link_release():
    releases = [release('3.0.28', GATES + 'rollout_percent:0\n')]
    assert get('version', releases, app_headers()).status_code == 404
    full = [release('3.0.28', GATES + 'rollout_stage:ramp\nrollout_percent:100\n')]
    assert get('version', full, app_headers()).status_code == 200


def test_staged_release_is_not_the_stable_target_and_older_firmware_still_is():
    releases = [release('3.0.28', GATES + PILOT), release('3.0.27', '', published='2026-11-20T00:00:00Z')]
    response = get('stable', releases, app_headers())
    assert response.status_code == 200
    assert response.json()['version'] == '3.0.27'
    # The owner still gets the pilot from the update check, not other firmware.
    assert get('latest', releases, app_headers()).json()['version'] == '3.0.28'
    # Anyone else is offered the older release.
    assert get('latest', releases, app_headers(), uid='someone-else').json()['version'] == '3.0.27'


def test_released_secure_link_firmware_is_stable_only_for_qualified_clients():
    releases = [release('3.0.28', GATES + 'rollout_stage:ramp\nrollout_percent:100\n')]
    assert get('stable', releases, app_headers()).status_code == 200
    assert get('stable', releases, app_headers(), device_id=None).status_code == 404  # no serial evidence
    assert get('stable', releases, app_headers(version='1.0.539+709', build='709')).status_code == 404
    assert get('stable', releases, app_headers(), loader=STOCK).status_code == 404


def test_older_firmware_keeps_named_version_support_and_reverts():
    releases = [release('3.0.27', 'rollout_percent:0\n')]
    response = get('version', releases, {}, uid=None, device_id=None, loader=None, version='3.0.27')
    assert response.status_code == 200


@pytest.mark.parametrize('devices', ['', 'not-a-hash', f'{OWNER_DEVICE},'])
def test_malformed_device_allowlist_fails_closed(devices):
    releases = [release('3.0.28', GATES + f'rollout_stage:ramp\nrollout_percent:100\nallow_device_sha256:{devices}\n')]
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
    releases = [release('3.0.28', GATES + 'rollout_percent:0\n' + audience)]
    headers = app_headers() | {'X-Omi-App-Channel': 'beta'}
    assert get('latest', releases, headers).status_code == 404
    assert get('version', releases, headers).status_code == 404


def test_pilot_owner_must_also_be_in_a_declared_channel():
    releases = [release('3.0.28', GATES + PILOT + 'channels:beta\n')]
    assert get('latest', releases, app_headers() | {'X-Omi-App-Channel': 'beta'}).status_code == 200
    assert get('latest', releases, app_headers() | {'X-Omi-App-Channel': 'store'}).status_code == 404


def _cohort_device(percent, inside=True):
    for i in range(10000):
        device = hashlib.sha256(f'unit-{i}'.encode()).hexdigest()
        bucket = int.from_bytes(hashlib.sha256(device.encode()).digest()[:8], 'big') % 100
        if (bucket < percent) == inside and device not in (OWNER_DEVICE, OTHER_DEVICE):
            return device
    raise AssertionError('no device found')


def test_missing_rollout_percent_never_defaults_to_100():
    # Omitting rollout_percent on an encrypted-link release must fail closed, never open to 100%.
    no_percent = [release('3.0.28', GATES + f'allow_uid_sha256:{OWNER_HASH}\nallow_device_sha256:{OWNER_DEVICE}\n')]
    assert get('latest', no_percent, app_headers()).status_code == 404
    assert get('latest', no_percent, app_headers(), uid='someone-else', device_id=OTHER_DEVICE).status_code == 404
    ramp_no_percent = [release('3.0.28', GATES + 'rollout_stage:ramp\n')]
    assert get('latest', ramp_no_percent, app_headers()).status_code == 404


def test_pre_ramp_pilot_never_widens_on_percent_without_explicit_ramp_transition():
    inside = _cohort_device(10)
    # Bumping rollout_percent without rollout_stage:ramp fails closed even with pilot metadata in place.
    unapproved_cohort = [release('3.0.28', GATES + PILOT.replace('rollout_percent:0', 'rollout_percent:10'))]
    assert get('latest', unapproved_cohort, app_headers(), uid='someone-else', device_id=inside).status_code == 404
    assert get('latest', unapproved_cohort, app_headers()).status_code == 404
    unapproved_full = [release('3.0.28', GATES + 'rollout_percent:100\n')]
    assert get('latest', unapproved_full, app_headers(), uid='someone-else', device_id=inside).status_code == 404
    # Explicit rollout_stage:pilot rejects wrong owner or wrong unit and rejects non-zero percentages.
    explicit_pilot = [release('3.0.28', GATES + 'rollout_stage:pilot\n' + PILOT)]
    assert get('latest', explicit_pilot, app_headers()).status_code == 200
    assert get('latest', explicit_pilot, app_headers(), uid='someone-else', device_id=OWNER_DEVICE).status_code == 404
    assert get('latest', explicit_pilot, app_headers(), uid=OWNER_UID, device_id=OTHER_DEVICE).status_code == 404
    bad_stage = [release('3.0.28', GATES + 'rollout_stage:general\nrollout_percent:100\n')]
    assert get('latest', bad_stage, app_headers()).status_code == 404


def test_ramp_starts_only_once_pilot_metadata_and_explicit_ramp_stage_are_in_place():
    inside = _cohort_device(10)
    outside = _cohort_device(10, inside=False)
    bare = [release('3.0.28', GATES + 'rollout_stage:ramp\nrollout_percent:10\n')]
    assert get('latest', bare, app_headers(), uid='someone-else', device_id=inside).status_code == 404
    ramped = [
        release('3.0.28', GATES + 'rollout_stage:ramp\n' + PILOT.replace('rollout_percent:0', 'rollout_percent:10'))
    ]
    assert get('latest', ramped, app_headers(), uid='someone-else', device_id=inside).status_code == 200
    assert get('latest', ramped, app_headers(), uid='someone-else', device_id=outside).status_code == 404
    assert get('latest', ramped, app_headers()).status_code == 200  # the pilot unit stays in


# 3.0.21 cannot report its installed loader: a unit-bound bench measurement stands in for it.

MEASURED = f'measured_bootloader_sha256:{OWNER_DEVICE}={QUALIFIED}\n'


def test_measured_loader_bridges_a_unit_that_cannot_report_one():
    releases = [release('3.0.28', GATES + PILOT + MEASURED)]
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
        # Duplicate/conflicting measurements for the same unit fail closed in BOTH orders.
        (
            f'measured_bootloader_sha256:{OWNER_DEVICE}={STOCK},{OWNER_DEVICE}={QUALIFIED}\n',
            None,
            OWNER_DEVICE,
        ),
        (
            f'measured_bootloader_sha256:{OWNER_DEVICE}={QUALIFIED},{OWNER_DEVICE}={STOCK}\n',
            None,
            OWNER_DEVICE,
        ),
        # Duplicate entries for any unit in the list also invalidate the measurement block.
        (
            f'measured_bootloader_sha256:{OWNER_DEVICE}={QUALIFIED},{OTHER_DEVICE}={STOCK},{OTHER_DEVICE}={QUALIFIED}\n',
            None,
            OWNER_DEVICE,
        ),
    ],
)
def test_measured_loader_fails_closed(measured, loader, device):
    releases = [release('3.0.28', GATES + PILOT + measured)]
    assert get('latest', releases, app_headers(), loader=loader, device_id=device).status_code == 404


# The 3.0.21 pilot: the unit is named by the peripheral identity each owner phone
# sees, with a jig measurement of its loader under that identity.

PERIPHERAL_PILOT = (
    'rollout_percent:0\n'
    f'allow_uid_sha256:{OWNER_HASH}\n'
    f'allow_peripheral_sha256:{OWNER_IPHONE_PERIPHERAL},{OWNER_ANDROID_PERIPHERAL}\n'
    f'measured_bootloader_sha256:{OWNER_IPHONE_PERIPHERAL}={QUALIFIED},{OWNER_ANDROID_PERIPHERAL}={QUALIFIED}\n'
)
PERIPHERAL_RELEASE = [release('3.0.28', GATES + PERIPHERAL_PILOT)]


@pytest.mark.parametrize('route', ['latest', 'version'])
@pytest.mark.parametrize('peripheral', [OWNER_IPHONE_PERIPHERAL, OWNER_ANDROID_PERIPHERAL])
def test_a_serialless_unit_joins_the_pilot_by_its_peripheral_identity(route, peripheral):
    android = app_headers(platform='android', version='1.0.540+700', build='700')
    headers = app_headers() if peripheral == OWNER_IPHONE_PERIPHERAL else android
    response = get(route, PERIPHERAL_RELEASE, headers, device_id=None, loader=None, peripheral_id=peripheral)
    assert response.status_code == 200
    assert response.json()['version'] == '3.0.28'


@pytest.mark.parametrize('route', ['latest', 'version'])
@pytest.mark.parametrize(
    'override',
    [
        {'uid': 'someone-else'},  # right unit, wrong owner
        {'uid': None},
        {'peripheral_id': OTHER_PERIPHERAL},  # right owner, wrong unit
        {'peripheral_id': None},  # right owner, no unit identity at all
        {'peripheral_id': 'E621E1F8-C36C-495A-93FC-0C247A3E6E5F'},  # a raw identifier is not a unit hash
        {'peripheral_id': None, 'device_id': OWNER_IPHONE_PERIPHERAL},  # a peripheral hash is not a serial hash
        {'loader': STOCK},  # the unit reports a loader its measurement disagrees with
    ],
)
def test_the_peripheral_pilot_still_needs_owner_unit_and_loader(route, override):
    request = {'device_id': None, 'loader': None, 'peripheral_id': OWNER_IPHONE_PERIPHERAL} | override
    assert get(route, PERIPHERAL_RELEASE, app_headers(), **request).status_code == 404


def test_an_unmeasured_peripheral_unit_stays_out():
    pilot = PERIPHERAL_PILOT.replace(f'{OWNER_IPHONE_PERIPHERAL}={QUALIFIED},', '')
    releases = [release('3.0.28', GATES + pilot)]
    params = {'device_id': None, 'loader': None, 'peripheral_id': OWNER_IPHONE_PERIPHERAL}
    assert get('latest', releases, app_headers(), **params).status_code == 404


@pytest.mark.parametrize('order', [(QUALIFIED, STOCK), (STOCK, QUALIFIED)])
def test_two_identities_of_one_unit_measured_differently_fail_closed(order):
    by_serial, by_peripheral = order
    measured = f'measured_bootloader_sha256:{OWNER_DEVICE}={by_serial},{OWNER_IPHONE_PERIPHERAL}={by_peripheral}\n'
    pilot = f'rollout_percent:0\nallow_uid_sha256:{OWNER_HASH}\nallow_peripheral_sha256:{OWNER_IPHONE_PERIPHERAL}\n'
    releases = [release('3.0.28', GATES + pilot + measured)]
    params = {'device_id': OWNER_DEVICE, 'loader': None, 'peripheral_id': OWNER_IPHONE_PERIPHERAL}
    assert get('latest', releases, app_headers(), **params).status_code == 404


@pytest.mark.parametrize('peripherals', ['', 'not-a-hash', f'{OWNER_IPHONE_PERIPHERAL},'])
def test_malformed_peripheral_allowlist_fails_closed(peripherals):
    pilot = f'rollout_percent:0\nallow_uid_sha256:{OWNER_HASH}\nallow_peripheral_sha256:{peripherals}\n'
    releases = [release('3.0.28', GATES + pilot)]
    params = {'loader': QUALIFIED, 'peripheral_id': OWNER_IPHONE_PERIPHERAL}
    assert get('latest', releases, app_headers(), **params).status_code == 404


def test_a_peripheral_identity_never_joins_a_rollout_cohort():
    # Only a serial-derived device_id buckets into a percentage; a peripheral
    # hash is per phone on iOS, so it would put one unit in several cohorts.
    ramped = [release('3.0.28', GATES + 'rollout_stage:ramp\n' + PERIPHERAL_PILOT.replace('percent:0', 'percent:99'))]
    params = {'uid': 'someone-else', 'device_id': None, 'loader': QUALIFIED}
    for peripheral in (_cohort_device(99), OTHER_PERIPHERAL):
        assert get('latest', ramped, app_headers(), peripheral_id=peripheral, **params).status_code == 404
    older = [release('3.0.27', 'rollout_percent:99\n')]
    assert (
        get('latest', older, {}, uid=None, device_id=None, loader=None, peripheral_id=OTHER_PERIPHERAL).status_code
        == 404
    )


# Round 5: one unambiguous policy block, tag agreement, receipts bound to the
# matched unit, and a serial for every offer outside the pilot.

RAMP_100 = 'rollout_stage:ramp\nrollout_percent:100\n'


@pytest.mark.parametrize(
    'policy',
    [
        # A repeated key: the legacy parser keeps the last one.
        PILOT + 'rollout_stage:pilot\nrollout_stage:ramp\nrollout_percent:100\n',
        PILOT.replace('rollout_percent:0\n', '') + 'rollout_percent:0\nrollout_percent:100\nrollout_stage:ramp\n',
        # A near-miss spelling of a policy key.
        PILOT + 'Rollout_stage:ramp\n',
        # A separator the legacy parser does not split on, but a reader or tool might.
        PILOT + 'notes:x\rrollout_stage:ramp\n',
    ],
)
def test_an_ambiguous_policy_block_is_never_offered(policy):
    releases = [release('3.0.28', GATES + policy)]
    for headers, params in [
        (app_headers(), {}),  # the owner's pilot unit
        (app_headers(), {'uid': 'someone-else', 'device_id': _cohort_device(100)}),
    ]:
        assert get('latest', releases, headers, **params).status_code == 404


def test_a_second_metadata_block_is_never_offered():
    # The legacy parser reads only the first block; a second one (here the
    # reviewed pilot) must not sit beside a block that widens the audience.
    body_widen = f'<!-- KEY_VALUE_START\nrelease_firmware_version:3.0.28\n{GATES}{RAMP_100}KEY_VALUE_END -->'
    body_pilot = f'<!-- KEY_VALUE_START\n{PILOT}KEY_VALUE_END -->'
    params = {'uid': 'someone-else', 'device_id': _cohort_device(100)}
    assert (
        get('latest', [dict(release('3.0.28', GATES + RAMP_100), body=body_widen)], app_headers(), **params).status_code
        == 200
    )
    twice = dict(release('3.0.28', GATES + PILOT), body=body_widen + '\n' + body_pilot)
    assert get('latest', [twice], app_headers(), **params).status_code == 404


@pytest.mark.parametrize(
    'tag,version',
    [
        ('Omi_CV1_v3.0.28', '3.0.27'),  # an encrypted-link tag whose metadata claims an older build: no gates
        ('Omi_CV1_v3.0.27', '3.0.28'),
    ],
)
def test_tag_and_metadata_version_must_agree(tag, version):
    releases = [release(version, GATES + RAMP_100, tag=tag)]
    assert get('latest', releases, app_headers()).status_code == 404


def test_a_loader_receipt_counts_only_for_the_unit_that_matched():
    # The pilot lists the owner iPhone's peripheral identity; the only receipt is
    # for a serial the pilot does not list. The receipt is not this unit's.
    pilot = (
        f'rollout_percent:0\nallow_uid_sha256:{OWNER_HASH}\nallow_peripheral_sha256:{OWNER_IPHONE_PERIPHERAL}\n'
        f'measured_bootloader_sha256:{OTHER_DEVICE}={QUALIFIED}\n'
    )
    releases = [release('3.0.28', GATES + pilot)]
    params = {'device_id': OTHER_DEVICE, 'loader': None, 'peripheral_id': OWNER_IPHONE_PERIPHERAL}
    assert get('latest', releases, app_headers(), **params).status_code == 404
    bound = [release('3.0.28', GATES + pilot.replace(OTHER_DEVICE, OWNER_IPHONE_PERIPHERAL))]
    assert get('latest', bound, app_headers(), **params).status_code == 200


@pytest.mark.parametrize('route', ['latest', 'version', 'stable'])
def test_outside_the_pilot_every_offer_needs_a_serial_even_at_100(route):
    releases = [release('3.0.28', GATES + RAMP_100)]
    base = {'uid': 'someone-else'}
    assert get(route, releases, app_headers(), device_id=None, **base).status_code == 404
    assert get(route, releases, app_headers(), device_id='not-a-serial-hash', **base).status_code == 404
    assert get(route, releases, app_headers(), device_id=_cohort_device(100), **base).status_code == 200


def test_unmeasured_serial_less_units_stay_out_at_every_percentage():
    # A 3.0.21 unit outside the pilot: no serial, no reported loader. Even a
    # receipt for its peripheral identity does not bring it in at 100%.
    measured = f'measured_bootloader_sha256:{OTHER_PERIPHERAL}={QUALIFIED}\n'
    for percent in (0, 10, 100):
        stage = 'rollout_stage:ramp\n' if percent else ''
        releases = [release('3.0.28', GATES + stage + f'rollout_percent:{percent}\n' + measured)]
        params = {'uid': 'someone-else', 'device_id': None, 'loader': None, 'peripheral_id': OTHER_PERIPHERAL}
        assert get('latest', releases, app_headers(), **params).status_code == 404
    # A serial-bearing unit is offered at 100% only with loader evidence for its serial.
    releases = [release('3.0.28', GATES + RAMP_100 + f'measured_bootloader_sha256:{OTHER_DEVICE}={QUALIFIED}\n')]
    unit = {'uid': 'someone-else', 'device_id': OTHER_DEVICE}
    assert get('latest', releases, app_headers(), loader=None, **unit).status_code == 200
    assert (
        get('latest', releases, app_headers(), loader=None, uid='someone-else', device_id=OWNER_DEVICE).status_code
        == 404
    )


def test_stable_never_serves_a_partial_cohort_even_with_a_serial():
    inside = {'uid': 'someone-else', 'device_id': _cohort_device(50)}
    secure = [release('3.0.28', GATES + 'rollout_stage:ramp\n' + PILOT.replace('percent:0', 'percent:50'))]
    assert get('latest', secure, app_headers(), **inside).status_code == 200
    assert get('stable', secure, app_headers(), **inside).status_code == 404
    legacy = [release('3.0.27', 'rollout_percent:50\n')]
    assert get('latest', legacy, app_headers(), **inside).status_code == 200
    assert get('stable', legacy, app_headers(), **inside).status_code == 404
    listed = [release('3.0.27', f'rollout_percent:0\nallow_device_sha256:{inside["device_id"]}\n')]
    assert get('stable', listed, app_headers(), **inside).status_code == 404
