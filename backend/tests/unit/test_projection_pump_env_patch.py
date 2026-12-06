"""SCA-6964: the cache-only pump activation preserves the serving env and changes only the named payload.

Offline: these tests build Cloud Run-shaped documents and the rendered manifest state, then
exercise the patch verifier's prepare/verify contract. Nothing here calls a cloud API.
"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

from scripts import verify_projection_pump_env_patch as patch
from scripts import verify_projection_pump_guard as pump_guard

SOURCE = '1a73773bb534' + '0' * 28
CONTROL = 'b' * 40
IMAGE = 'gcr.io/based-hardware/backend@sha256:' + 'a' * 64
BASE_REVISION = 'backend-projection-pump-69ba4fa-45432239458-1'
CANDIDATE_REVISION = 'backend-projection-pump-1a73773-47480000000-1'
GUARD = f'cx1.pump-guard2v ^backend-projection-pump-1a73773-[0-9]+-[0-9]+$ {SOURCE} {IMAGE}'


def _stamp(value):
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _guard_record(**overrides):
    now = datetime.now(timezone.utc)
    record = {
        'schema': 1,
        'service': 'backend-projection-pump',
        'guard_id': 'cx1.pump-guard2v',
        'state': 'armed',
        'source': SOURCE,
        'image': IMAGE,
        'revision_pattern': '^backend-projection-pump-1a73773-[0-9]+-[0-9]+$',
        'armed_at': _stamp(now - timedelta(hours=1)),
        'expires_at': _stamp(now + timedelta(hours=2)),
    }
    record.update(overrides)
    return record


def _env():
    return [
        {'name': 'BATCH_PIPELINE_SERVING_ENABLED', 'value': 'false'},
        {'name': 'BATCH_PIPELINE_PROJECTION_PUMP_ENABLED', 'value': 'false'},
        {'name': 'OMI_PROCESS_ROLE', 'value': 'projection_pump'},
        {'name': 'FIRESTORE_READ_LEDGER_SERVICE', 'value': 'backend-projection-pump'},
        {'name': 'AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT', 'value': '5'},
        {'name': 'AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED', 'value': 'true'},
        {'name': 'OMI_BACKEND_RELEASE_SHA', 'value': 'f7060aa1a0c9e3481790d497140096ae99f9b062'},
        {'name': 'OMI_ENV_STAGE', 'value': 'prod'},
        {'name': 'OMI_FLAGS_SOURCE', 'value': 'old-flags'},
        {'name': 'SONIOX_API_KEY', 'valueFrom': {'secretKeyRef': {'name': 'SONIOX_API_KEY', 'key': 'latest'}}},
        {'name': 'REDIS_DB_PASSWORD', 'valueFrom': {'secretKeyRef': {'name': 'REDIS_DB_PASSWORD', 'key': '5'}}},
    ]


def _revision(name=BASE_REVISION, env=None, ready=True):
    return {
        'metadata': {
            'name': name,
            'labels': {'serving.knative.dev/service': 'backend-projection-pump'},
        },
        'spec': {
            'containers': [
                {
                    'name': 'backend-projection-pump',
                    'image': 'gcr.io/based-hardware/backend:69ba4fa',
                    'env': copy.deepcopy(env or _env()),
                },
                {'name': 'collector'},
            ]
        },
        'status': {'conditions': [{'type': 'Ready', 'status': 'True' if ready else 'False'}]},
    }


def _service(env=None, annotations=None):
    return {
        'metadata': {
            'name': 'backend-projection-pump',
            'annotations': (
                {pump_guard.ANNOTATION: json.dumps(_guard_record())} if annotations is None else annotations
            ),
        },
        'spec': {
            'template': {
                'metadata': {'name': BASE_REVISION},
                'spec': {
                    'containers': [
                        {
                            'name': 'backend-projection-pump',
                            'image': 'gcr.io/based-hardware/backend:69ba4fa',
                            'env': copy.deepcopy(env or _env()),
                        },
                        {'name': 'collector'},
                    ]
                },
            }
        },
    }


def _manifest_state(cache_percent='100'):
    env = copy.deepcopy(_env())
    for entry in env:
        if entry['name'] == 'AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT':
            entry['value'] = cache_percent
        if entry['name'] == 'OMI_BACKEND_RELEASE_SHA':
            entry['value'] = SOURCE
    return {
        'services': {
            'backend-projection-pump': {
                'env': env,
                'flags': {'--timeout': '3600s', '--vpc-egress': 'private-ranges-only'},
                'service_account': 'backend-runtime@based-hardware.iam.gserviceaccount.com',
            }
        }
    }


def _prepare(**overrides):
    live_service = overrides.pop('live_service', None)
    arguments = dict(
        expected_revision=BASE_REVISION,
        admitted_sha=SOURCE,
        control_sha=CONTROL,
        image=IMAGE,
        pump_enabled='true',
        cache_percent='100',
        guard_binding=GUARD,
    )
    arguments.update(overrides)
    return patch.prepare(live_service or _service(), _revision(), _manifest_state(), **arguments)


def _prepared_env(state):
    return {entry['name']: entry for entry in state['services']['backend-projection-pump']['env']}


def test_prepare_changes_only_the_payload_and_the_source_stamp():
    state, receipt = _prepare()
    prepared = _prepared_env(state)

    assert prepared['BATCH_PIPELINE_PROJECTION_PUMP_ENABLED'] == {
        'name': 'BATCH_PIPELINE_PROJECTION_PUMP_ENABLED',
        'value': 'true',
    }
    assert prepared['AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT']['value'] == '100'
    assert prepared['OMI_BACKEND_RELEASE_SHA']['value'] == SOURCE
    # Everything else is the serving value, including secret refs by name and version.
    live = {entry['name']: entry for entry in _env()}
    for name in ('OMI_FLAGS_SOURCE', 'AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED', 'OMI_ENV_STAGE'):
        assert prepared[name] == live[name]
    assert prepared['SONIOX_API_KEY'] == {
        'name': 'SONIOX_API_KEY',
        'valueFrom': {'secretKeyRef': {'name': 'SONIOX_API_KEY', 'key': 'latest'}},
    }
    assert prepared['REDIS_DB_PASSWORD']['valueFrom']['secretKeyRef']['key'] == '5'
    assert receipt['changed_keys'] == [
        'AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT',
        'BATCH_PIPELINE_PROJECTION_PUMP_ENABLED',
        'OMI_BACKEND_RELEASE_SHA',
    ]
    assert receipt['payload']['AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT'] == {'before': '5', 'after': '100'}
    assert receipt['source_stamp']['changed'] is True
    assert {ref['name'] for ref in receipt['secret_refs']} == {'SONIOX_API_KEY', 'REDIS_DB_PASSWORD'}
    assert 'value' not in json.dumps(receipt['secret_refs'])
    assert receipt['receipt_sha256'] == patch.receipt_sha256(receipt)


def test_prepare_allows_a_one_key_flag_rollback():
    manifest = _manifest_state()
    for entry in manifest['services']['backend-projection-pump']['env']:
        if entry['name'] == 'OMI_BACKEND_RELEASE_SHA':
            entry['value'] = 'f7060aa1a0c9e3481790d497140096ae99f9b062'
    state, receipt = patch.prepare(
        _service(),
        _revision(),
        manifest,
        expected_revision=BASE_REVISION,
        admitted_sha=SOURCE,
        control_sha=CONTROL,
        image=IMAGE,
        pump_enabled='false',
        cache_percent='100',
        guard_binding=GUARD,
    )
    assert receipt['payload'] == {'AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT': {'before': '5', 'after': '100'}}
    assert _prepared_env(state)['BATCH_PIPELINE_PROJECTION_PUMP_ENABLED']['value'] == 'false'


def test_prepare_surfaces_a_cache_percent_conflict_with_the_admitted_manifest():
    with pytest.raises(patch.PatchError, match='conflict with the two-key activation diff'):
        patch.prepare(
            _service(),
            _revision(),
            _manifest_state(cache_percent='50'),
            expected_revision=BASE_REVISION,
            admitted_sha=SOURCE,
            control_sha=CONTROL,
            image=IMAGE,
            pump_enabled='true',
            cache_percent='100',
            guard_binding=GUARD,
        )


def test_prepare_refuses_a_service_template_that_drifted_from_the_serving_revision():
    service = _service(env=[*_env()[:-1], {'name': 'EXTRA_KEY', 'value': 'newer'}])
    with pytest.raises(patch.PatchError, match='template env differs from the serving dark successor'):
        patch.prepare(
            service,
            _revision(),
            _manifest_state(),
            expected_revision=BASE_REVISION,
            admitted_sha=SOURCE,
            control_sha=CONTROL,
            image=IMAGE,
            pump_enabled='true',
            cache_percent='100',
            guard_binding=GUARD,
        )


@pytest.mark.parametrize(
    ('name', 'value'),
    [
        ('BATCH_PIPELINE_SERVING_ENABLED', 'true'),
        ('FIRESTORE_READ_LEDGER_SERVICE', 'backend-integration'),
        ('OMI_PROCESS_ROLE', 'all'),
    ],
)
def test_prepare_refuses_a_live_run_identity_drift(name, value):
    env = _env()
    for entry in env:
        if entry['name'] == name:
            entry['value'] = value
    with pytest.raises(patch.PatchError, match=name):
        patch.prepare(
            _service(env=env),
            _revision(env=env),
            _manifest_state(),
            expected_revision=BASE_REVISION,
            admitted_sha=SOURCE,
            control_sha=CONTROL,
            image=IMAGE,
            pump_enabled='true',
            cache_percent='100',
            guard_binding=GUARD,
        )


def test_prepare_refuses_a_revision_that_is_not_the_named_inverse():
    with pytest.raises(patch.PatchError, match='not the named serving inverse'):
        patch.prepare(
            _service(),
            _revision(name='backend-projection-pump-other-1-1'),
            _manifest_state(),
            expected_revision=BASE_REVISION,
            admitted_sha=SOURCE,
            control_sha=CONTROL,
            image=IMAGE,
            pump_enabled='true',
            cache_percent='100',
            guard_binding=GUARD,
        )


@pytest.mark.parametrize(
    'binding',
    [
        f'cx1.pump-guard2v ^backend-projection-pump-9efb42f-[0-9]+-[0-9]+$ {SOURCE} {IMAGE}',
        f'cx1.pump-guard2v ^backend-projection-pump-1a73773-[0-9]+-[0-9]+$ {"9" * 40} {IMAGE}',
        f'cx1.pump-guard2v ^backend-projection-pump-1a73773-[0-9]+-[0-9]+$ {SOURCE} gcr.io/based-hardware/backend@sha256:{"b" * 64}',
        'only two fields',
    ],
)
def test_prepare_requires_a_guard_binding_for_this_source_and_image(binding):
    with pytest.raises(patch.PatchError, match='guard'):
        _prepare(guard_binding=binding)


def _service_with_record(**overrides):
    return _service(annotations={pump_guard.ANNOTATION: json.dumps(_guard_record(**overrides))})


def test_prepare_refuses_a_missing_guard_record():
    with pytest.raises(patch.PatchError, match='no .*pump-guard'):
        _prepare(live_service=_service(annotations={}))


@pytest.mark.parametrize(
    ('record', 'match'),
    [
        ({'state': 'tripped'}, 'not armed'),
        ({'guard_id': 'cx1.pump-guard2w'}, 'armed guard is'),
        (
            {'source': '9' * 40, 'revision_pattern': '^backend-projection-pump-9999999-[0-9]+-[0-9]+$'},
            'source does not match',
        ),
        ({'image': 'gcr.io/based-hardware/backend@sha256:' + 'c' * 64}, 'image does not match'),
        (
            {'revision_pattern': '^backend-projection-pump-9efb42f-[0-9]+-[0-9]+$'},
            'not the canonical generated candidate',
        ),
        (
            {
                'armed_at': _stamp(datetime.now(timezone.utc) - timedelta(hours=3)),
                'expires_at': _stamp(datetime.now(timezone.utc) - timedelta(hours=1)),
            },
            'expired',
        ),
        (
            {
                'armed_at': _stamp(datetime.now(timezone.utc) + timedelta(hours=1)),
                'expires_at': _stamp(datetime.now(timezone.utc) + timedelta(hours=2)),
            },
            'armed_at is in the future',
        ),
        (
            {'expires_at': _stamp(datetime.now(timezone.utc) + timedelta(hours=30))},
            'window exceeds',
        ),
        ({'schema': 2}, 'schema'),
        ({'service': 'backend-integration'}, 'not bound'),
    ],
)
def test_prepare_requires_an_armed_guard_record_for_this_binding(record, match):
    with pytest.raises(patch.PatchError, match=match):
        _prepare(live_service=_service_with_record(**record))


def test_prepare_binds_the_armed_guard_record_digest():
    record = _guard_record()
    _, receipt = _prepare(live_service=_service(annotations={pump_guard.ANNOTATION: json.dumps(record)}))
    assert receipt['guard']['record_sha256'] == pump_guard.record_sha256(record)


def test_verify_accepts_the_candidate_that_matches_the_prepared_state():
    state, receipt = _prepare()
    candidate = _revision(
        name=CANDIDATE_REVISION,
        env=state['services']['backend-projection-pump']['env'],
    )
    patch.verify(
        candidate,
        state,
        receipt,
        admitted_sha=SOURCE,
        control_sha=CONTROL,
        image=IMAGE,
    )


@pytest.mark.parametrize(
    ('mutate', 'match'),
    [
        (
            lambda env: [entry for entry in env if entry['name'] != 'OMI_FLAGS_SOURCE'],
            'missing prepared env keys',
        ),
        (
            lambda env: [*env, {'name': 'NEW_KEY', 'value': 'x'}],
            'unexpected env keys',
        ),
        (
            lambda env: [
                {**entry, 'value': 'drifted'} if entry['name'] == 'OMI_FLAGS_SOURCE' else entry for entry in env
            ],
            'differs from the prepared state',
        ),
        (
            lambda env: [
                (
                    {**entry, 'valueFrom': {'secretKeyRef': {'name': 'OTHER_SECRET', 'key': 'latest'}}}
                    if entry['name'] == 'SONIOX_API_KEY'
                    else entry
                )
                for entry in env
            ],
            'differs from the prepared state',
        ),
        (
            lambda env: [
                (
                    {**entry, 'valueFrom': {'secretKeyRef': {'name': 'SONIOX_API_KEY', 'key': '7'}}}
                    if entry['name'] == 'SONIOX_API_KEY'
                    else entry
                )
                for entry in env
            ],
            'differs from the prepared state',
        ),
    ],
)
def test_verify_refuses_env_drift(mutate, match):
    state, receipt = _prepare()
    env = mutate(copy.deepcopy(state['services']['backend-projection-pump']['env']))
    candidate = _revision(name=CANDIDATE_REVISION, env=env)
    with pytest.raises(patch.PatchError, match=match):
        patch.verify(candidate, state, receipt, admitted_sha=SOURCE, control_sha=CONTROL, image=IMAGE)


def test_verify_refuses_a_candidate_outside_the_guard_predicate():
    state, receipt = _prepare()
    candidate = _revision(
        name='backend-projection-pump-1a73773-47480000000-1-extra',
        env=state['services']['backend-projection-pump']['env'],
    )
    with pytest.raises(patch.PatchError, match='guard binding pattern'):
        patch.verify(candidate, state, receipt, admitted_sha=SOURCE, control_sha=CONTROL, image=IMAGE)


def test_verify_refuses_a_receipt_for_another_source_or_control_sha():
    state, receipt = _prepare()
    candidate = _revision(
        name=CANDIDATE_REVISION,
        env=state['services']['backend-projection-pump']['env'],
    )
    with pytest.raises(patch.PatchError, match='does not bind the admitted source and control SHA'):
        patch.verify(candidate, state, receipt, admitted_sha='9' * 40, control_sha=CONTROL, image=IMAGE)
    with pytest.raises(patch.PatchError, match='does not bind the admitted source and control SHA'):
        patch.verify(candidate, state, receipt, admitted_sha=SOURCE, control_sha='9' * 40, image=IMAGE)


def test_verify_refuses_a_tampered_receipt():
    state, receipt = _prepare()
    receipt = dict(receipt, base_env_sha256='0' * 64)
    candidate = _revision(
        name=CANDIDATE_REVISION,
        env=state['services']['backend-projection-pump']['env'],
    )
    with pytest.raises(patch.PatchError, match='receipt hash'):
        patch.verify(candidate, state, receipt, admitted_sha=SOURCE, control_sha=CONTROL, image=IMAGE)


def test_verify_refuses_a_receipt_without_the_armed_guard_record():
    state, receipt = _prepare()
    guard = dict(receipt['guard'])
    guard.pop('record_sha256')
    tampered = dict(receipt, guard=guard)
    tampered['receipt_sha256'] = patch.receipt_sha256(tampered)
    candidate = _revision(
        name=CANDIDATE_REVISION,
        env=state['services']['backend-projection-pump']['env'],
    )
    with pytest.raises(patch.PatchError, match='does not bind the armed guard record'):
        patch.verify(candidate, state, tampered, admitted_sha=SOURCE, control_sha=CONTROL, image=IMAGE)


def test_env_hash_ignores_entry_order_and_secret_payload_absence():
    entries = _env()
    forward = patch.decode_env(entries)
    backward = patch.decode_env(list(reversed(entries)))
    assert patch.env_sha256(forward) == patch.env_sha256(backward)


def test_prepare_cli_writes_the_payload_only_env_vars(tmp_path):
    service = tmp_path / 'service.json'
    revision = tmp_path / 'revision.json'
    manifest = tmp_path / 'manifest.json'
    prepared = tmp_path / 'prepared.json'
    receipt = tmp_path / 'receipt.json'
    output = tmp_path / 'output'
    service.write_text(json.dumps(_service()))
    revision.write_text(json.dumps(_revision()))
    manifest.write_text(json.dumps(_manifest_state()))
    output.touch()

    assert (
        patch.main(
            [
                'prepare',
                '--live-service',
                str(service),
                '--live-revision',
                str(revision),
                '--expected-revision',
                BASE_REVISION,
                '--manifest-state',
                str(manifest),
                '--admitted-sha',
                SOURCE,
                '--control-sha',
                CONTROL,
                '--image',
                IMAGE,
                '--pump-enabled',
                'true',
                '--guard-binding',
                GUARD,
                '--prepared-state',
                str(prepared),
                '--receipt',
                str(receipt),
                '--github-output',
                str(output),
            ]
        )
        == 0
    )
    lines = output.read_text().split('env_vars<<', 1)[1].splitlines()
    delimiter = lines[0]
    payload = lines[1 : lines.index(delimiter, 1)]
    assert payload == [
        f'BATCH_PIPELINE_PROJECTION_PUMP_ENABLED=true',
        'AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT=100',
        f'OMI_BACKEND_RELEASE_SHA={SOURCE}',
    ]
    assert f'remove_env_flags=' in output.read_text()
    assert f'identity_flags=' in output.read_text()
