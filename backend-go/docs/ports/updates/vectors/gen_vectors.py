"""Record vector parity for the updates unit's pure rules from the serving Python.

Run from ``backend/`` with the unit-test stubs loaded, no credentials in the environment:

    UPDATES_VECTORS_OUT=<abs path>/vectors.json .venv/bin/python -m pytest -p tests.unit.conftest \
        -p no:cacheprovider <abs path to this file>

Every expected value in the output is produced by calling the Python functions the Go rules
replace. Nothing here is typed by hand: to add a vector, add an input below and re-run.
"""

import asyncio
import copy
import hashlib
import json
import os
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from starlette.responses import Response

import desktop_download_page as page
import routers.firmware as fw
import routers.updates as up
import utils.github_releases as gh
from database import desktop_previews as pv
from database import desktop_update_channels as ch
from database import desktop_update_policy as pol

SHA_A = 'a' * 64
SHA_B = 'b' * 64
UID_HASH = hashlib.sha256(b'uid-test-1').hexdigest()


def kv_body(*lines, pre='notes\n', post=''):
    return pre + '<!-- KEY_VALUE_START\n' + '\n'.join(lines) + '\nKEY_VALUE_END -->' + post


def fw_release(tag, version, *policy, published='2026-11-03T00:00:00Z', assets=None, **extra):
    release = {
        'tag_name': tag,
        'published_at': published,
        'draft': False,
        'prerelease': False,
        'body': kv_body(f'release_firmware_version: {version}', *policy),
        'assets': (
            [{'name': 'omi-ota.zip', 'browser_download_url': f'https://example.com/{tag}.zip'}]
            if assets is None
            else assets
        ),
    }
    release.update(extra)
    return release


VERSION_INPUTS = [
    '', ' ', 'v', '1', '1.2', '1.2.3', 'v1.2.3', 'V1.2.3', ' 1.2.3 ', '1.2.3\x00', '\x001.2.3', '1.2.3.4', '01.2.3',
    '1.02.3', '1.2.3+abc', '1.2.3+abc.def-1', '1.2+abc', '01.2.3+abc', '1.2.3+', '1.2.3+a_b', '1.2.3+a..b', 'vv1.2.3',
    '1..3', '1.2.x', '1.-2.3', '+1.2.3', '1.2.3-rc1', '1_0.2.3', '_1.2.3', '1. 2.3', '１.２.３', '3.0.15', '3.0.9',
    '3.0.10', '10.0.0', '9.9.9', '0.0.0', '-0.0.0', '99999999999999999999999.1.1', 'v3.0.15+g1a2b3c', '1.2.3\n',
    '2.0', '2.0.0', '2.0.0.0', 'abc', '1,2,3',
]  # fmt: skip

KV_BODIES = [
    '', 'no block', kv_body('a: 1', 'b:2', 'c : 3 '), kv_body('a: 1', 'a: 2'), kv_body('no colon', 'k: v: w'),
    kv_body('ota_update_steps: a, b,,c ', 'changelog: one | two || three'), kv_body('changelog:'), kv_body(''),
    kv_body('ota_update_steps:'), '<!-- KEY_VALUE_START a: 1 KEY_VALUE_END -->',
    '<!-- KEY_VALUE_STARTKEY_VALUE_END -->', '<!-- KEY_VALUE_START\na: 1\n', kv_body('a: 1') + kv_body('b: 2'),
    kv_body('a: 1\r', 'b: 2'), kv_body('  spaced key  :  spaced value  '), kv_body(': empty key'),
    kv_body('isLive: true', 'channel: Stable', 'edSignature: abc==', 'mandatory: TRUE'),
    '<!-- KEY_VALUE_START\x1fa: 1\x1fKEY_VALUE_END -->', kv_body('a: 1\x0bb: 2'),
]  # fmt: skip

BOOTLOADER_BODIES = [
    None, '', 'plain', kv_body('release_firmware_version: 1.0.0'),
    kv_body('release_firmware_version: 1.0.0', f'required_bootloader_sha256: {SHA_A}'),
    kv_body(f'required_bootloader_sha256: {SHA_A}', f'required_bootloader_sha256: {SHA_B}'),
    kv_body(f'Required_Bootloader_SHA256: {SHA_A}'), kv_body(f'required_bootloader_sha256 : {SHA_A}'),
    kv_body(f'required_bootloader_sha256x: {SHA_A}'), kv_body(f'required_bootloader_sha256:{SHA_A}', 'not a pair'),
    kv_body(f'required_bootloader_sha256: {SHA_A}') + kv_body('other: 1'),
    f'required_bootloader_sha256: {SHA_A}\n' + kv_body('a: 1'),
    kv_body(f'required_bootloader_sha256: {SHA_A}\rmore: 1'), kv_body(f'a: 1 required_bootloader_sha256: {SHA_A}'),
    f'<!-- KEY_VALUE_START required_bootloader_sha256: {SHA_A} KEY_VALUE_END -->',
    kv_body(f'required_bootloader_sha256: {SHA_A}', '9bad: 1'),
    kv_body(f'required_bootloader_sha256: {SHA_A} b: 1'),
    kv_body(f'required_bootloader_sha256: {SHA_A},{SHA_B}'),
]  # fmt: skip


def eligibility_cases():
    devices = [None, '   ', 'bench-device-0', 'bench-device-7']
    policies = [
        [], ['blocked: true'], ['blocked: FALSE'], ['blocked: no'], ['rollout_percent: 0'], ['rollout_percent: 1'],
        ['rollout_percent: 50'], ['rollout_percent: 99'], ['rollout_percent: 100'], ['rollout_percent: 101'],
        ['rollout_percent: 050'], ['rollout_percent: -1'], ['rollout_percent: ten'], ['rollout_percent:'],
        ['rollout_percent: 5 0'], [f'allow_uid_sha256: {UID_HASH}'], [f'allow_uid_sha256: {UID_HASH}, {SHA_A}'],
        [f'allow_uid_sha256: {SHA_A}'], ['allow_uid_sha256: nothex'], [f'allow_uid_sha256: {UID_HASH},'],
        [f'allow_uid_sha256: {UID_HASH.upper()}', 'rollout_percent: 0'], ['channels: beta'], ['channels: Beta, store'],
        ['channels: store'], ['channels: alpha'], ['channels: beta,,store'],
        ['channels: beta', 'rollout_percent: 0'], [f'allow_uid_sha256: {SHA_A}', 'rollout_percent: 0'],
        [f'allow_uid_sha256: {SHA_A}', 'channels: store', 'rollout_percent: 100'],
        [f'required_bootloader_sha256: {SHA_A}'], [f'required_bootloader_sha256: {SHA_A}, {SHA_B}'],
        [f'required_bootloader_sha256: {SHA_A},bad'], ['required_bootloader_sha256:'],
        [f'required_bootloader_sha256: {SHA_A}', 'blocked: true'],
    ]  # fmt: skip
    callers = [
        {'known': False},
        {'known': True, 'uid': None, 'channel': 'unknown'},
        {'known': True, 'uid': UID_HASH, 'channel': 'unknown'},
        {'known': True, 'uid': None, 'channel': 'beta'},
        {'known': True, 'uid': UID_HASH, 'channel': 'store'},
    ]
    bodies, rows = [], []
    for policy in policies:
        body = kv_body('release_firmware_version: 1.0.0', *policy)
        bodies.append(body)
        kv = gh.extract_key_value_pairs(body)
        for device in devices:
            for caller in callers:
                for bootloader in (None, SHA_A, SHA_B, 'short'):
                    if bootloader is not None and not any('bootloader' in p for p in policy):
                        continue
                    for explicit in (False, True):
                        audience = (
                            fw.ReleaseAudience(uid_sha256=caller['uid'], channel=caller['channel'])
                            if caller['known']
                            else None
                        )
                        eligible = fw._release_is_eligible(
                            kv, device, ignore_rollout_percent=explicit, audience=audience, bootloader_sha256=bootloader
                        )
                        rows.append(
                            [
                                len(bodies) - 1,
                                device,
                                caller['known'],
                                caller.get('uid'),
                                caller.get('channel', 'unknown'),
                                bootloader,
                                explicit,
                                eligible,
                            ]
                        )
    return {'bodies': bodies, 'rows': rows}


class FakeRequest:
    def __init__(self, headers):
        self.headers = {k.lower(): v for k, v in headers.items()}
        self.headers.get = self.headers.get  # type: ignore[method-assign]


class Headers(dict):
    def get(self, key, default=None):
        return super().get(key.lower(), default)


def firmware_route(case):
    releases = copy.deepcopy(case['releases'])
    request = type('R', (), {'headers': Headers({k.lower(): v for k, v in case.get('headers', {}).items()})})()
    params = case['params']
    try:
        with patch.object(fw, 'get_omi_github_releases', AsyncMock(return_value=releases)), patch.object(
            fw, '_verified_uid', lambda authorization: case.get('uid')
        ):
            if case['route'] == 'latest':
                result = asyncio.run(
                    fw.get_latest_version(
                        params['device_model'],
                        params['firmware_revision'],
                        '1',
                        'Omi',
                        params.get('device_id'),
                        request,
                        params.get('bootloader_sha256'),
                    )
                )
            elif case['route'] == 'stable':
                result = asyncio.run(fw.get_stable_version(params['device_model'], params.get('bootloader_sha256')))
            else:
                result = asyncio.run(
                    fw.get_firmware_version(params['device_model'], params['version'], params.get('bootloader_sha256'))
                )
    except HTTPException as exc:
        return {'status': exc.status_code, 'detail': exc.detail}
    return {'status': 200, 'body': fw.FirmwareVersionResponse(**result).model_dump()}


def firmware_cases():
    cv1 = [
        fw_release('Omi_CV1_v3.0.15', '3.0.15', published='2026-11-03T00:00:00Z'),
        fw_release('Omi_CV1_v3.0.16', 'v3.0.16', 'minimum_firmware_required: 3.0.10', published='2026-11-10T00:00:00Z'),
        fw_release('Omi_CV1_v3.0.17', '3.0.17', 'rollout_percent: 50', published='2026-11-17T00:00:00Z'),
        fw_release('Omi_CV1_v3.0.18', '3.0.18', 'channels: beta', published='2026-11-20T00:00:00Z'),
        fw_release('Omi_CV1_v3.0.19', '3.0.19', f'allow_uid_sha256: {UID_HASH}', 'rollout_percent: 0',
                   published='2026-11-21T00:00:00Z'),
        fw_release('Omi_CV1_v3.0.20', '3.0.20', 'blocked: true', published='2026-11-22T00:00:00Z'),
        fw_release('Omi_CV1_v3.0.21', '3.0.21', published='2026-11-23T00:00:00Z', draft=True),
        fw_release('Omi_CV1_v3.0.22', '3.0.22', published='2026-11-24T00:00:00Z', prerelease=True),
        fw_release('Omi_CV1_v3.0.23', 'garbage', published='2026-11-25T00:00:00Z'),
        fw_release('omi_cv1_V2.9', '2.9', 'ota_update_steps: a,b', 'is_legacy_secure_dfu: false',
                   'changelog: one|two', 'minimum_app_version: 1.0.50', 'minimum_app_version_code: 300',
                   published='2026-10-01T00:00:00Z'),
        fw_release('Omi_DK2_v2.0.10', '2.0.10', published='2026-11-01T00:00:00Z'),
        fw_release('OmiGlass_v2.3.2', '2.3.2', published='2026-11-02T00:00:00Z',
                   assets=[{'name': 'fw.zip', 'browser_download_url': 'https://example.com/g.zip'},
                           {'name': 'firmware.bin', 'browser_download_url': 'https://example.com/g.bin'}]),
        fw_release('Friend_v1.0.4', '1.0.4', published='2026-09-01T00:00:00Z',
                   assets=[{'name': 'notes.txt', 'browser_download_url': 'https://example.com/n.txt'}]),
        fw_release('OpenGlass_v1.1', '1.1', published='2026-09-02T00:00:00Z',
                   assets=[{'name': 'OTA-package.zip', 'browser_download_url': ''}]),
        {'tag_name': 'v0.11.300+11300-macos', 'published_at': '2026-11-30T00:00:00Z', 'body': '', 'assets': []},
    ]  # fmt: skip
    guarded = [
        fw_release('Omi_CV1_v4.0.0', '4.0.0', f'required_bootloader_sha256: {SHA_A}', published='2026-12-01T00:00:00Z'),
        fw_release('Omi_CV1_v3.9.0', '3.9.0', published='2026-11-01T00:00:00Z'),
        fw_release('Omi_CV1_v4.1.0', '4.1.0', f'required_bootloader_sha256: {SHA_A}',
                   f'required_bootloader_sha256: {SHA_B}', published='2026-12-02T00:00:00Z'),
    ]  # fmt: skip
    ties = [
        fw_release('Omi_CV1_v5.0.0', '5.0.0', published='2026-12-01T00:00:00Z'),
        fw_release('Omi_CV1_v5.0.1', '5.0.1', published='2026-12-01T00:00:00Z'),
        fw_release('Omi_CV1_v5.0.1', '5.0.1', published='2026-12-03T00:00:00Z',
                   assets=[{'name': 'second-ota.zip', 'browser_download_url': 'https://example.com/second.zip'}]),
    ]  # fmt: skip
    cases = []

    def add(name, route, releases, headers=None, uid=None, **params):
        cases.append({'name': name, 'route': route, 'releases': releases, 'headers': headers or {}, 'uid': uid,
                      'params': params})  # fmt: skip

    for revision in [
        '3.0.10',
        '3.0.9',
        '3.0.14',
        '3.0.15',
        '3.0.16',
        '3.0.19',
        '3.0.99',
        '',
        'garbage',
        'v3.0.10',
        '2.8',
    ]:
        add(f'latest cv1 from {revision!r}', 'latest', cv1, device_model='Omi CV 1', firmware_revision=revision)
    for device in ['bench-device-0', 'bench-device-7', 'bench-device-3', '   ']:
        add(f'latest cv1 device {device!r}', 'latest', cv1, device_model='Omi CV 1', firmware_revision='3.0.10',
            device_id=device)  # fmt: skip
    add('latest cv1 beta channel', 'latest', cv1, headers={'X-Omi-App-Channel': ' BETA '}, device_model='Omi CV 1',
        firmware_revision='3.0.10')  # fmt: skip
    add('latest cv1 store channel', 'latest', cv1, headers={'X-Omi-App-Channel': 'store'}, device_model='Omi CV 1',
        firmware_revision='3.0.10')  # fmt: skip
    add('latest cv1 allow-listed account', 'latest', cv1, uid='uid-test-1', headers={'Authorization': 'Bearer t'},
        device_model='Omi CV 1', firmware_revision='3.0.10')  # fmt: skip
    add('latest cv1 other account buckets', 'latest', cv1, uid='uid-test-2', headers={'Authorization': 'Bearer t'},
        device_model='Omi CV 1', firmware_revision='3.0.10')  # fmt: skip
    add('latest nrf5340 alias', 'latest', cv1, device_model='nrf5340', firmware_revision='3.0.10')
    for model in ['Omi DevKit 2', 'Friend DevKit 1', 'Friend', 'OpenGlass', 'OMI Glass', 'OmiGlass', 'Omi CV 2', '',
                  'omi cv 1']:  # fmt: skip
        add(f'latest model {model!r}', 'latest', cv1, device_model=model, firmware_revision='1.0.0')
        add(f'stable model {model!r}', 'stable', cv1, device_model=model)
    add('latest no releases', 'latest', [], device_model='Omi CV 1', firmware_revision='1.0.0')
    add('stable no releases', 'stable', [], device_model='Omi CV 1')
    add('version no releases', 'version', [], device_model='Omi CV 1', version='3.0.15')
    add('stable cv1', 'stable', cv1, device_model='Omi CV 1')
    for version in ['3.0.15', 'v3.0.16', '3.0.17', '3.0.18', '3.0.20', '3.0.21', '2.9', '2.9.0', '9.9.9', 'nope', '']:
        add(f'version cv1 {version!r}', 'version', cv1, device_model='Omi CV 1', version=version)
    for bootloader in [None, SHA_A, SHA_B, 'short']:
        add(f'latest guarded {bootloader!r}', 'latest', guarded, device_model='Omi CV 1', firmware_revision='3.0.0',
            bootloader_sha256=bootloader)  # fmt: skip
        add(f'stable guarded {bootloader!r}', 'stable', guarded, device_model='Omi CV 1', bootloader_sha256=bootloader)
        add(f'version guarded {bootloader!r}', 'version', guarded, device_model='Omi CV 1', version='4.0.0',
            bootloader_sha256=bootloader)  # fmt: skip
    add('latest ties keep list order', 'latest', ties, device_model='Omi CV 1', firmware_revision='4.0.0')
    add('version ties newest published', 'version', ties, device_model='Omi CV 1', version='5.0.1')
    for case in cases:
        case['want'] = firmware_route(case)
    return cases


MAC_TAG = 'v0.11.300+11300-macos'


def manifest(tag=MAC_TAG, **overrides):
    version, build = tag[1:].split('-macos')[0].split('+')
    base = f'https://github.com/BasedHardware/omi/releases/download/{tag}'
    doc = {
        'schema_version': 1,
        'release_id': tag,
        'platform': 'macos',
        'version': version,
        'build_number': int(build),
        'app_source_sha': '1' * 40,
        'zip_url': f'{base}/Omi.zip',
        'zip_sha256': 'sha256:' + 'a' * 64,
        'dmg_url': f'{base}/omi.dmg',
        'dmg_sha256': 'sha256:' + 'b' * 64,
        'ed_signature': 'sig==',
        'qualification_evidence_asset': 'desktop-smoke-result-beta.json',
        'qualification_evidence_sha256': 'sha256:' + 'c' * 64,
        'qualification_tier': 'signed-smoke',
        'qualification_passed': False,
        'backend_mode': 'app_only',
        'compatibility_contract': {
            'schema_version': 1,
            'app_release_id': tag,
            'app_version': version,
            'app_build_number': int(build),
            'backend_mode': 'app_only',
            'environment_contract_version': 'desktop-backend-env-v1',
        },
        'environment_contract_version': 'desktop-backend-env-v1',
        'created_at': '2026-12-01T10:00:00Z',
        'published_at': '2026-12-01T10:00:00Z',
        'changelog': ['Fixed a crash', 'New & improved <search>'],
        'mandatory': False,
    }
    for key, value in overrides.items():
        if value is ...:
            doc.pop(key, None)
        else:
            doc[key] = value
    return doc


def sanitized(call):
    try:
        return {'ok': call()}
    except ValueError as exc:
        with patch.object(up.logger, 'warning'):
            return {'refused': up._sanitize_update_error(exc)}


def manifest_cases():
    encoded = f'https://github.com/BasedHardware/omi/releases/download/{MAC_TAG.replace("+", "%2B")}'
    compat = manifest()['compatibility_contract']
    backend = {
        'backend_mode': 'backend_required',
        'desktop_backend_source_sha': '1' * 40,
        'desktop_backend_oci_index_digest': 'sha256:' + 'd' * 64,
        'desktop_backend_platform_digest': 'sha256:' + 'e' * 64,
    }
    mutations = {
        'valid': {},
        'valid two-part version': None,
        'valid encoded tag urls': {'zip_url': f'{encoded}/Omi.zip', 'dmg_url': f'{encoded}/omi.dmg'},
        'valid without optionals': {'published_at': ..., 'changelog': ..., 'mandatory': ...},
        'valid T2': {'qualification_tier': 'T2', 'qualification_passed': True,
                     'qualification_evidence_asset': 'qualification-evidence-x.json'},
        'valid emergency': {'qualification_tier': 'emergency', 'qualification_evidence_asset': 'desktop-smoke-result.json'},
        'valid backend required': {**backend, 'compatibility_contract': {**compat, **backend}},
        'missing field': {'ed_signature': ...},
        'unknown field': {'extra': 1},
        'schema version 2': {'schema_version': 2},
        'platform windows': {'platform': 'windows'},
        'release id not text': {'release_id': 7},
        'release id padded': {'release_id': MAC_TAG + ' '},
        'release id windows tag': {'release_id': 'v1.2.3-windows'},
        'release id zero build': {'release_id': 'v0.11.300+0-macos'},
        'version mismatch': {'version': '0.11.301'},
        'build mismatch': {'build_number': 11301},
        'build as text': {'build_number': '11300'},
        'build boolean': {'build_number': True},
        'build zero': {'build_number': 0},
        'source sha uppercase': {'app_source_sha': 'A' * 40},
        'source sha short': {'app_source_sha': '1' * 39},
        'zip url http': {'zip_url': f'http://github.com/BasedHardware/omi/releases/download/{MAC_TAG}/Omi.zip'},
        'zip url other host': {'zip_url': f'https://evil.example/BasedHardware/omi/releases/download/{MAC_TAG}/Omi.zip'},
        'zip url credentials': {'zip_url': f'https://u:p@github.com/BasedHardware/omi/releases/download/{MAC_TAG}/Omi.zip'},
        'zip url query': {'zip_url': f'https://github.com/BasedHardware/omi/releases/download/{MAC_TAG}/Omi.zip?x=1'},
        'zip url fragment': {'zip_url': f'https://github.com/BasedHardware/omi/releases/download/{MAC_TAG}/Omi.zip#x'},
        'zip url other repo': {'zip_url': f'https://github.com/Other/omi/releases/download/{MAC_TAG}/Omi.zip'},
        'zip url other tag': {'zip_url': 'https://github.com/BasedHardware/omi/releases/download/v1.0.0+1-macos/Omi.zip'},
        'zip url other asset': {'zip_url': f'https://github.com/BasedHardware/omi/releases/download/{MAC_TAG}/omi.zip'},
        'zip url no asset': {'zip_url': 'https://github.com/BasedHardware/omi/releases/download/Omi.zip'},
        'zip sha bare hex': {'zip_sha256': 'a' * 64},
        'dmg url is zip': {'dmg_url': f'https://github.com/BasedHardware/omi/releases/download/{MAC_TAG}/Omi.zip'},
        'signature blank': {'ed_signature': '  '},
        'evidence asset other': {'qualification_evidence_asset': 'evidence.json'},
        'evidence asset with slash': {'qualification_evidence_asset': 'qualification-evidence-a/b.json'},
        'tier unknown': {'qualification_tier': 'T3'},
        'signed smoke passed true': {'qualification_passed': True},
        'passed not boolean': {'qualification_passed': 0},
        'T2 with smoke asset': {'qualification_tier': 'T2', 'qualification_passed': True},
        'emergency with beta smoke asset': {'qualification_tier': 'emergency'},
        'signed smoke with stable smoke asset': {'qualification_evidence_asset': 'desktop-smoke-result.json'},
        'backend mode unknown': {'backend_mode': 'hybrid'},
        'app only with backend field': {'desktop_backend_source_sha': '1' * 40},
        'backend required missing fields': {'backend_mode': 'backend_required'},
        'backend other source': {**backend, 'desktop_backend_source_sha': '2' * 40,
                                 'compatibility_contract': {**compat, **backend}},
        'backend same digests': {**backend, 'desktop_backend_platform_digest': 'sha256:' + 'd' * 64,
                                 'compatibility_contract': {**compat, **backend}},
        'environment contract v0': {'environment_contract_version': 'desktop-backend-env-v0'},
        'created at no zone': {'created_at': '2026-12-01T10:00:00'},
        'created at offset': {'created_at': '2026-12-01T10:00:00+00:00'},
        'created at garbage': {'created_at': 'yesterdayZ'},
        'created at fraction': {'created_at': '2026-12-01T10:00:00.123456Z'},
        'created at bad month': {'created_at': '2026-13-01T10:00:00Z'},
        'published at garbage': {'published_at': 'soonZ'},
        'changelog text': {'changelog': 'one'},
        'changelog blank item': {'changelog': ['ok', ' ']},
        'changelog empty list': {'changelog': []},
        'mandatory text': {'mandatory': 'true'},
        'compatibility not object': {'compatibility_contract': 'x'},
        'compatibility missing field': {'compatibility_contract': {k: v for k, v in compat.items() if k != 'app_version'}},
        'compatibility unknown field': {'compatibility_contract': {**compat, 'extra': 1}},
        'compatibility schema 2': {'compatibility_contract': {**compat, 'schema_version': 2}},
        'compatibility build mismatch': {'compatibility_contract': {**compat, 'app_build_number': 1}},
        'compatibility mode mismatch': {'compatibility_contract': {**compat, 'backend_mode': 'backend_required'}},
    }  # fmt: skip
    cases = []
    for name, overrides in mutations.items():
        doc = manifest('v11.0+11000-macos') if overrides is None else manifest(**overrides)
        result = sanitized(lambda doc=doc: ch.normalize_release_manifest(copy.deepcopy(doc)))
        want = {'refused': result['refused']} if 'refused' in result else {'ok': True}
        if 'ok' in result:
            want['canonical_ascii'] = json.dumps(doc, sort_keys=True, separators=(',', ':'))
            want['canonical_utf8'] = json.dumps(doc, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        cases.append({'name': name, 'manifest': doc, 'want': want})
    return cases


def canonical_cases():
    docs = [
        {}, {'b': 1, 'a': [True, False, None, 'x']}, {'k': 'quote " slash \\ / tab \t nl \n cr \r'},
        {'k': 'é ü 漢 😀   \x01 \x7f <>&'}, {'é': 1, 'z': 2, 'A': 3, 'a': 4}, {'n': {'y': [], 'x': {}}},
        {'i': 0, 'j': -5, 'big': 9007199254740993},
    ]  # fmt: skip
    return [
        {
            'doc': doc,
            'ascii': json.dumps(doc, sort_keys=True, separators=(',', ':')),
            'utf8': json.dumps(doc, sort_keys=True, separators=(',', ':'), ensure_ascii=False),
        }
        for doc in docs
    ]


def pointer_cases():
    cases = []
    stored = {'platform': 'macos', 'channel': 'stable', 'release_id': 'v0.11.200+11200-macos', 'version': '0.11.200',
              'build_number': 11200, 'generation': 4}  # fmt: skip
    targets = {'newer': manifest(), 'older': manifest('v0.11.100+11100-macos'), 'same': manifest('v0.11.200+11200-macos'),
               'emergency': manifest(qualification_tier='emergency',
                                     qualification_evidence_asset='desktop-smoke-result.json')}  # fmt: skip
    currents = {'absent': {}, 'stored': stored, 'text generation': {**stored, 'generation': '4'},
                'bad generation': {**stored, 'generation': -1}, 'no build': {k: v for k, v in stored.items() if k != 'build_number'},
                'text build': {**stored, 'build_number': '11200'}, 'bad build': {**stored, 'build_number': 'x'}}  # fmt: skip
    for transition in ('promote', 'repoint', 'breakglass'):
        for current_name, current in currents.items():
            for target_name, target in targets.items():
                for generation in (None, 4, 3):
                    for expected in (None, 'v0.11.200+11200-macos', 'v0.0.1+1-macos'):
                        args = dict(transition=transition, platform='macos', channel='stable',
                                    release_id=target['release_id'], expected_generation=generation,
                                    expected_current_release_id=expected)  # fmt: skip
                        result = sanitized(lambda c=current, t=target, a=args: ch._build_pointer(dict(c), t, **a))
                        if 'refused' in result:
                            want = result
                        elif result['ok'].get('updated_at') is None:
                            want = {'changed': False}
                        else:
                            ok = result['ok']
                            want = {'changed': True, 'generation': ok['generation'], 'build_number': ok['build_number'],
                                    'version': ok['version'], 'release_id': ok['release_id']}  # fmt: skip
                        cases.append([transition, current_name, target_name, generation, expected, want])
    return {'currents': currents, 'targets': targets, 'cases': cases}


def preview_doc(slug='new-onboarding', source_sha='ab' * 20, **overrides):
    sha = source_sha
    base_slug = slug if isinstance(slug, str) else 'new-onboarding'
    base_sha = sha.lower() if isinstance(sha, str) else 'ab' * 20
    identity = pv.preview_identity(base_slug)
    doc = {
        'slug': slug,
        'source_sha': sha,
        'dmg_url': f'https://storage.googleapis.com/omi_macos_updates/previews/{base_slug}/{base_sha}/Omi-Preview.dmg',
        'dmg_sha256': 'c' * 64,
        'app_name': 'Omi Preview (new-onboarding)',
        'bundle_id': f'com.omi.preview.{identity}',
        'url_scheme': f'omi-preview-{identity}',
        'built_at': '2026-12-01T10:00:00Z',
        'signer': 'Developer ID Application: Example (TEAMID)',
        'notarization': 'stapled',
        'notes': 'Try the <new> "flow" & report',
        'backend_url': None,
    }
    for key, value in list(doc.items()) + list(overrides.items()):
        if value is ...:
            doc.pop(key, None)
        else:
            doc[key] = value
    return doc


def preview_cases():
    sha = 'ab' * 20
    variants = {
        'valid': {}, 'valid uppercase sha': {'source_sha': 'AB' * 20, 'dmg_sha256': 'C' * 64},
        'valid no notes': {'notes': None}, 'valid blank notes': {'notes': '   '},
        'valid backend url': {'backend_url': 'https://preview.example.com'}, 'valid padded': {'signer': '  Signer  '},
        'valid notarization case': {'notarization': 'Stapled'}, 'slug uppercase': {'slug': 'New'},
        'slug leading hyphen': {'slug': '-a'}, 'slug missing': {'slug': ...}, 'slug not text': {'slug': 5},
        'slug too long': {'slug': 'a' * 64}, 'sha short': {'source_sha': 'ab'}, 'sha not hex': {'source_sha': 'zz' * 20},
        'app name other': {'app_name': 'Omi'}, 'bundle id other': {'bundle_id': 'com.omi.preview.pzzzzzzzzzz'},
        'url scheme other': {'url_scheme': 'omi-preview-other'}, 'notarization pending': {'notarization': 'pending'},
        'dmg url http': {'dmg_url': f'http://storage.googleapis.com/omi_macos_updates/previews/new-onboarding/{sha}/Omi-Preview.dmg'},
        'dmg url other bucket': {'dmg_url': f'https://storage.googleapis.com/other/previews/new-onboarding/{sha}/Omi-Preview.dmg'},
        'dmg url other host': {'dmg_url': f'https://example.com/omi_macos_updates/previews/new-onboarding/{sha}/Omi-Preview.dmg'},
        'dmg url query': {'dmg_url': f'https://storage.googleapis.com/omi_macos_updates/previews/new-onboarding/{sha}/Omi-Preview.dmg?x=1'},
        'dmg url params': {'dmg_url': f'https://storage.googleapis.com/omi_macos_updates/previews/new-onboarding/{sha}/Omi-Preview.dmg;x'},
        'dmg sha short': {'dmg_sha256': 'c' * 63}, 'built at garbage': {'built_at': 'yesterday'},
        'built at offset': {'built_at': '2026-12-01T10:00:00+02:00'}, 'signer blank': {'signer': ' '},
        'notes not text': {'notes': 5}, 'notes too long': {'notes': 'n' * 2001},
        'backend url http': {'backend_url': 'http://preview.example.com'},
    }  # fmt: skip
    cases = []
    for name, overrides in variants.items():
        doc = preview_doc(**overrides)
        result = sanitized(lambda doc=doc: pv.normalize_preview_manifest(copy.deepcopy(doc)))
        want = dict(result)
        if 'ok' in result:
            landing = up._preview_download_landing_html(result['ok'])
            want = {'ok': result['ok'], 'landing': landing if name == 'valid' else None, 'digest': digest(landing)}
        cases.append({'name': name, 'doc': doc, 'want': want})
    identities = [{'slug': slug, 'identity': pv.preview_identity(slug)} for slug in ['a', 'new-onboarding', 'x9']]
    return {'cases': cases, 'identities': identities}


class _Doc:
    def __init__(self, data):
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return copy.deepcopy(self._data)


class _PolicyClient:
    def __init__(self, data):
        self._data = data

    def collection(self, _name):
        return self

    def document(self, _id):
        return self

    def get(self):
        return _Doc(self._data)


def policy_cases():
    active = {'id': ' recover ', 'active': True, 'severity': 'required', 'maximum_build_number': '11000',
              'latest_build_number': 11300, 'title': ' Update required ', 'message': 'Please update.',
              'cta_text': 'Get it', 'download_url': 'https://omi.me/download', 'can_dismiss': False,
              'platforms': ['macos', ' ', 5, ' windows ']}  # fmt: skip
    docs = {
        'absent': None, 'empty': {}, 'active required': active, 'inactive': {**active, 'active': False},
        'active text': {**active, 'active': 'true'}, 'severity unknown': {**active, 'severity': 'loud'},
        'severity banner': {**active, 'severity': 'banner'}, 'no platforms': {**active, 'platforms': None},
        'linux only': {**active, 'platforms': ['linux']}, 'legacy minimum': {k: v for k, v in {**active, 'minimum_build_number': 500}.items() if k != 'maximum_build_number'},
        'maximum boolean': {**active, 'maximum_build_number': True}, 'maximum float': {**active, 'maximum_build_number': 11000.0},
        'maximum padded text': {**active, 'maximum_build_number': ' 1_1000 '}, 'maximum garbage': {**active, 'maximum_build_number': 'x'},
        'download url ftp': {**active, 'download_url': 'ftp://omi.me/x'}, 'download url no host': {**active, 'download_url': 'https:///x'},
        'download url http': {**active, 'download_url': ' http://omi.me/x '}, 'blank texts': {**active, 'title': ' ', 'cta_text': '', 'id': ''},
        'can dismiss text': {**active, 'can_dismiss': 'no'},
    }  # fmt: skip
    cases = []
    for name, doc in docs.items():
        for platform in ('macos', 'windows', 'linux'):
            for build in (None, 0, 11000, 11001):
                with patch.object(pol, 'serving_config', lambda _name, fetch, identity=None: fetch()):
                    policy = pol.get_desktop_update_policy(build, platform, firestore_client=_PolicyClient(doc))
                cases.append({'name': name, 'doc': doc, 'platform': platform, 'current_build': build,
                              'want': up.DesktopUpdatePolicyResponse(**policy).model_dump()})  # fmt: skip
    return cases


def desktop_release(tag, *kv, published='2026-12-01T00:00:00Z', assets=(), body=None, **extra):
    names = {'Omi.zip', 'omi.dmg', 'Omi.Beta.zip', 'omi-beta.dmg', 'omi-setup.exe', 'latest.yml'}
    release = {
        'tag_name': tag,
        'published_at': published,
        'draft': False,
        'prerelease': False,
        'body': (kv_body(*kv) if kv else '') if body is None else body,
        'assets': [
            {'name': n, 'browser_download_url': f'https://github.com/BasedHardware/omi/releases/download/{tag}/{n}'}
            for n in assets
            if n in names or True
        ],
    }
    release.update(extra)
    return release


def pointer_release(doc, channel, generation=3):
    return {
        'pointer': {'platform': 'macos', 'channel': channel, 'release_id': doc['release_id'], 'version': doc['version'],
                    'build_number': doc['build_number'], 'generation': generation, 'updated_at': None},
        'manifest': ch.normalize_release_manifest(copy.deepcopy(doc)),
    }  # fmt: skip


def desktop_route(case):
    releases = copy.deepcopy(case['releases'])
    pointers = case.get('pointers', {})

    def resolve(platform, channel):
        doc = pointers.get(channel) if platform == 'macos' else None
        if doc is None:
            return None, 'none', 'pointer_missing'
        return pointer_release(doc, channel), 'pointer', None

    params = case['params']
    env = {'DESKTOP_UPDATE_POINTERS_MODE': case.get('mode', 'primary'), 'DESKTOP_UPDATE_RECONCILE_SAMPLE_RATE': '0'}
    try:
        with patch.object(up, 'get_omi_github_releases', AsyncMock(return_value=releases)), patch.object(
            up, 'resolve_pointer_release', resolve
        ), patch.dict(os.environ, env), patch.object(up, 'record_fallback', lambda **_: None):
            if case['route'] == 'appcast':
                response = asyncio.run(up.get_desktop_appcast_xml(**params))
                return {
                    'status': 200,
                    'text': response.body.decode(),
                    'cache_control': response.headers['cache-control'],
                }
            if case['route'] == 'download_latest':
                response = asyncio.run(up.download_latest_desktop_release(**params))
            elif case['route'] == 'download_beta':
                response = asyncio.run(up.download_beta_desktop_release(**params))
            elif case['route'] == 'download_windows':
                response = asyncio.run(up.download_windows_desktop_release(**params))
            else:
                carrier = Response()
                body = asyncio.run(up.get_windows_desktop_update_feed(carrier, **params))
                return {'status': 200, 'body': body, 'cache_control': carrier.headers['cache-control']}
            return {'status': 200, 'digest': digest(response.body.decode())}
    except HTTPException as exc:
        return {'status': exc.status_code, 'detail': exc.detail}


def desktop_cases():
    mac = [
        desktop_release('v0.11.300+11300-macos', 'isLive: true', 'channel: beta', 'edSignature: betasig==',
                        'betaEdSignature: betaidsig==', 'changelog: Fixed sync|Improve speed|New "thing" <b>&</b>',
                        'mandatory: true', published='2026-12-05T00:00:00Z',
                        assets=['Omi.zip', 'omi.dmg', 'Omi.Beta.zip', 'omi-beta.dmg']),
        desktop_release('v0.11.200+11200-macos', 'isLive: true', 'channel: stable', 'edSignature: stablesig==',
                        published='2026-12-01T00:00:00Z', assets=['Omi.zip', 'omi.dmg'],
                        body=None),
        desktop_release('v0.11.100+11100-macos-cm', 'isLive: true', 'channel: stable', 'edSignature: old==',
                        published='2026-11-01T00:00:00Z', assets=['Omi.zip', 'omi.dmg']),
        desktop_release('v0.11.50+11050-macos', 'isLive: false', 'channel: stable', published='2026-12-06T00:00:00Z',
                        assets=['Omi.zip', 'omi.dmg']),
        desktop_release('v0.11.60+11060-macos', 'isLive: true', 'channel: nightly', 'edSignature: n==',
                        published='2026-10-01T00:00:00Z', assets=['Omi.zip']),
        desktop_release('v0.11.70+11070-desktop-auto', 'isLive: true', published='2026-09-01T00:00:00Z', assets=['Omi.zip']),
        desktop_release('v0.11.80+11080-macos', 'isLive: true', 'channel: stable', published='2026-12-07T00:00:00Z',
                        assets=['Omi.zip', 'omi.dmg'], draft=True),
        desktop_release('v0.11.90-macos', 'isLive: true', 'channel: stable', published='2026-12-08T00:00:00Z',
                        assets=['Omi.zip', 'omi.dmg']),
    ]  # fmt: skip
    whats = "## What's Changed\n* Fix login bug by @a\n* https://example.com/pr/1\n* Improve startup\n* Add widgets\n## Other\n* skipped"
    mac_notes = [
        desktop_release('v0.12.0+12000-macos', published='2026-12-09T00:00:00Z', assets=['Omi.zip', 'Omi.dmg'],
                        body=whats + '\n' + kv_body('isLive: true', 'channel: stable', 'edSignature: s==')),
        desktop_release('v0.12.1+12001-macos', 'isLive: true', 'channel: beta', 'edSignature: b==',
                        published='2026-12-10T00:00:00Z', assets=['Omi.zip', 'omi.dmg']),
    ]  # fmt: skip
    win = [
        desktop_release('v1.3.0-windows', published='2026-12-05T00:00:00Z', prerelease=True,
                        assets=['omi-setup.exe', 'latest.yml']),
        desktop_release('v1.2.0-windows', published='2026-12-01T00:00:00Z', assets=['omi-setup.exe', 'latest.yml']),
        desktop_release('v1.1.0+5-windows', 'isLive: true', 'channel: stable', published='2026-11-01T00:00:00Z',
                        assets=['Omi-Setup-1.1.0.exe']),
    ]  # fmt: skip
    win_beta_only = [win[0]]
    win_stable_only = [win[1]]
    win_no_assets = [desktop_release('v1.4.0-windows', published='2026-12-06T00:00:00Z')]
    stable_pointer = manifest('v0.11.250+11250-macos', published_at='2026-12-03T00:00:00Z', mandatory=True)
    beta_pointer = manifest('v0.11.300+11300-macos', published_at='2026-12-05T00:00:00Z')
    beta_pointer_unknown = manifest('v0.11.400+11400-macos', published_at='2026-12-09T00:00:00Z')
    cases = []

    def add(name, route, releases, pointers=None, mode='primary', **params):
        cases.append({'name': name, 'route': route, 'releases': releases, 'pointers': pointers or {}, 'mode': mode,
                      'params': params})  # fmt: skip

    for label, releases, pointers in [
        ('legacy only', mac, {}), ('no releases', [], {}), ('notes fallback', mac_notes, {}),
        ('stable pointer', mac, {'stable': stable_pointer}), ('both pointers', mac, {'stable': stable_pointer, 'beta': beta_pointer}),
        ('beta pointer unknown to github', mac, {'beta': beta_pointer_unknown}), ('pointers no github', [], {'stable': stable_pointer, 'beta': beta_pointer}),
    ]:  # fmt: skip
        for identity in ('stable', 'beta'):
            add(
                f'appcast macos {label} identity {identity}',
                'appcast',
                releases,
                pointers,
                platform='macos',
                identity=identity,
            )
            add(f'download latest macos {label} channel {identity}', 'download_latest', releases, pointers,
                platform='macos', channel=identity, identity=None)  # fmt: skip
        add(f'download latest macos {label} stable identity of beta channel', 'download_latest', releases, pointers,
            platform='macos', channel='beta', identity='stable')  # fmt: skip
        add(f'download latest macos {label} beta identity of stable channel', 'download_latest', releases, pointers,
            platform='macos', channel='stable', identity='beta')  # fmt: skip
        add(f'download beta macos {label}', 'download_beta', releases, pointers, platform='macos')
    add(
        'appcast macos forced legacy',
        'appcast',
        mac,
        {'stable': stable_pointer},
        mode='legacy',
        platform='macos',
        identity='stable',
    )
    add(
        'appcast macos forced legacy mixed case',
        'appcast',
        mac,
        {'stable': stable_pointer},
        mode='LEGACY',
        platform='macos',
        identity='beta',
    )
    for label, releases in [('all', win), ('beta only', win_beta_only), ('stable only', win_stable_only),
                            ('no assets', win_no_assets), ('none', [])]:  # fmt: skip
        for channel in ('stable', 'beta'):
            add(f'windows feed {label} {channel}', 'feed', releases, channel=channel)
            add(f'windows download {label} {channel}', 'download_windows', releases, channel=channel)
            add(
                f'download latest windows {label} {channel}',
                'download_latest',
                releases,
                platform='windows',
                channel=channel,
                identity=None,
            )
            add(f'appcast windows {label} {channel}', 'appcast', releases, platform='windows', identity=channel)
    add('download latest linux', 'download_latest', mac, platform='linux', channel='stable', identity=None)
    add('download beta windows', 'download_beta', win, platform='windows')
    for case in cases:
        case['want'] = desktop_route(case)
    return cases


TAGS = [
    'v1.0.77+464-desktop-cm', 'v1.0.77+464-macos-cm', 'v1.0.77+464-desktop-auto', 'v0.6.4+6004-macos', 'v11.0+11000-macos',
    '11.0+11000-macos', 'V11.0+11000-MACOS', 'v1.2.0-windows', 'v1.2.0-macos', 'v1.2.0-linux', 'v1.2.0+7-linux',
    'v1.2+3-windows-auto', 'v1+3-macos', 'v1.2.3.4+5-macos', 'v1.2.3+5-ios', 'v1.2.3+5-macos-beta', 'v1.2.3+-macos',
    'v1.2.+5-macos', 'v1.2.3+5-macos\n', 'v1.2.3+5-macos ', 'x1.2.3+5-macos', 'v１.2.3+5-macos', 'v1.2.3+5-macoſ',
    'Omi_CV1_v3.0.15', 'omi_cv1_V3.0', 'Omi_CV1_v3', 'Omi_CV1_v3.0.15.1', 'Omi_DK2_v2.0.10', 'OmiGlass_v2.3.2',
    'OpenGlass_v1.0', 'Friend_v1.0.4', 'Friend_v1.0.4\n', 'Friend_v1.a', 'Omi_CV2_v1.0.0', 'Omi_CV1_v3.0.15-rc1', '',
]  # fmt: skip


def tag_cases():
    return [
        {
            'tag': tag,
            'desktop': up._parse_desktop_version(tag),
            'desktop_filter': bool(up.DESKTOP_RELEASE_TAG_PATTERN.match(tag)),
            'firmware_filter': bool(fw.FIRMWARE_TAG_PATTERN.match(tag)),
        }
        for tag in TAGS
    ]


def digest(text):
    return {'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(), 'length': len(text.encode('utf-8'))}


def landing_cases():
    out = []
    for platform in ('macos', 'windows', 'linux'):
        for channel in ('stable', 'beta'):
            for version in ('', '0.11.300+11300'):
                for notice in (
                    '',
                    'No beta build is published right now &mdash; serving the latest stable release instead.',
                ):
                    url = 'https://github.com/BasedHardware/omi/releases/download/v0.11.300%2B11300-macos/omi.dmg'
                    html = page.download_landing_html(
                        url, channel=channel, version=version, platform=platform, notice=notice
                    )
                    full = platform != 'linux' and channel == 'beta' and version and notice
                    out.append({'url': url, 'platform': platform, 'channel': channel, 'version': version, 'notice': notice,
                                'html': html if full else None, 'digest': digest(html)})  # fmt: skip
    return out


def changes_cases():
    inputs = [
        ([], ''), (['Fixed a bug', 'Improve performance', 'Breaking change', 'Deprecated thing', 'Plain', ' ', 'ISSUE 12'], ''),
        ([], "## What's Changed\n* Fix a\n* http://x\n*  \n** Double star improve\n- dash\n<!-- stop\n* after"),
        ([], "intro\nWHAT'S CHANGED\n* one\n## next\n* two"), ([], 'nothing here'), (['only'], "## What's Changed\n* ignored"),
    ]  # fmt: skip
    return [{'changelog': c, 'body': b, 'changes': up._parse_changelog_to_changes(c, b)} for c, b in inputs]


def intern(table, value):
    for index, existing in enumerate(table):
        if existing == value:
            return index
    table.append(value)
    return len(table) - 1


def test_generate_vectors():
    out = os.environ['UPDATES_VECTORS_OUT']
    versions = []
    for raw in VERSION_INPUTS:
        parsed = fw._parse_firmware_version(raw)
        versions.append({'raw': raw, 'parts': None if parsed is None else [str(p) for p in parsed]})
    parsed_all = [(v['raw'], fw._parse_firmware_version(v['raw'])) for v in versions if v['parts'] is not None]
    comparisons = [{'a': a, 'b': b, 'cmp': (ta > tb) - (ta < tb)} for a, ta in parsed_all for b, tb in parsed_all]
    vectors = {
        'python_commit': os.environ.get('UPDATES_VECTORS_COMMIT', ''),
        'versions': versions,
        'version_comparisons': comparisons,
        'key_values': [{'body': body, 'kv': gh.extract_key_value_pairs(body)} for body in KV_BODIES],
        'bootloader_declarations': [
            {'body': body, 'valid': fw._bootloader_declaration_is_valid(body)} for body in BOOTLOADER_BODIES
        ],
        'eligibility': eligibility_cases(),
        'firmware': firmware_cases(),
        'tags': tag_cases(),
        'desktop': desktop_cases(),
        'changes': changes_cases(),
        'landing': landing_cases(),
        'manifests': manifest_cases(),
        'canonical': canonical_cases(),
        'pointers': pointer_cases(),
        'previews': preview_cases(),
        'policies': policy_cases(),
    }
    # Fixtures repeat across cases: store each once and let a case name it by index.
    release_sets, policy_docs = [], []
    for case in vectors['firmware'] + vectors['desktop']:
        case['releases'] = intern(release_sets, case['releases'])
    for case in vectors['policies']:
        case['doc'] = intern(policy_docs, case['doc'])
    vectors['release_sets'], vectors['policy_docs'] = release_sets, policy_docs
    with open(out, 'w', encoding='utf-8') as handle:
        json.dump(vectors, handle, ensure_ascii=True, separators=(',', ':'), sort_keys=True)
        handle.write('\n')
