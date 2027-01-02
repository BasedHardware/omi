"""Source overlays must compose exactly to the checked-in deploy manifest."""

import runpy
import json
from pathlib import Path

import yaml
import pytest

ROOT = Path(__file__).resolve().parents[3]
SAFE_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
COMPOSER = runpy.run_path(str(ROOT / 'backend/deploy/compose_runtime_env.py'))


def test_checked_in_manifest_matches_sources():
    manifest = yaml.load((ROOT / 'backend/deploy/runtime_env.yaml').read_text(), Loader=SAFE_LOADER)
    assert COMPOSER['compose_manifest']() == manifest


@pytest.mark.parametrize('name, percent', [('dev', '0'), ('prod', '0')])
def test_live_stt_background_pause_on_listen(name, percent):
    key = 'LISTEN_CLOSE_VENDOR_STT_ON_BACKGROUND_PERCENT'
    environment = COMPOSER['compose_manifest']()['environments'][name]
    env = environment['gke']['backend-listen']['env']
    assert env[key] == {'value': percent, 'category': 'rollout'}
    chart = ROOT / f'backend/charts/backend-listen/{name}_omi_backend_listen_values.yaml'
    values = yaml.load(chart.read_text(), Loader=SAFE_LOADER)
    assert [item for item in values['env'] if item['name'] == key] == [{'name': key, 'value': percent}]


def test_derived_service_forbidden_env_removes_inherited_values_and_keeps_inherited_forbidden():
    config = {
        'cloud_run': {
            'services': {
                'backend-integration': {
                    'env': {
                        'INTEGRATION_ONLY': {'value': 'true'},
                        'SHARED': {'value': 'present'},
                    },
                    'forbidden_env': ['SOURCE_FORBIDDEN'],
                },
                'backend-derived': {
                    'derive_from': 'backend-integration',
                    'forbidden_env': ['INTEGRATION_ONLY'],
                },
            }
        }
    }

    COMPOSER['_resolve_derived_services'](config)

    derived = config['cloud_run']['services']['backend-derived']
    assert derived['env'] == {'SHARED': {'value': 'present'}}
    assert derived['forbidden_env'] == ['SOURCE_FORBIDDEN', 'INTEGRATION_ONLY']


def test_docket_retirements_have_no_source_bindings():
    registry = yaml.load((ROOT / 'config/feature-flags.yaml').read_text(), Loader=SAFE_LOADER)
    retired = {row['key'] for row in registry['retired'] if 'David flag docket 2026-11-09' in row.get('reason', '')}
    assert retired

    def mapping_keys(value):
        if isinstance(value, dict):
            yield from value
            for child in value.values():
                yield from mapping_keys(child)
        elif isinstance(value, list):
            for child in value:
                yield from mapping_keys(child)

    for name in ('_base.yaml', 'dev.overlay.yaml', 'prod.overlay.yaml'):
        source = yaml.load((ROOT / 'backend/deploy/runtime_env' / name).read_text(), Loader=SAFE_LOADER)
        assert retired.isdisjoint(mapping_keys(source)), name


@pytest.mark.parametrize(
    'mapping',
    [
        "AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT:\n  value: '0'\n  value: '0'\n",
        "AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT:\n  category: rollout\n  category: rollout\n",
        "AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT: {value: '0', value: '1'}\n",
    ],
)
def test_runtime_env_composer_rejects_duplicate_mapping_keys(tmp_path, mapping):
    composer = runpy.run_path(str(ROOT / 'backend/deploy/compose_runtime_env.py'))
    source = tmp_path / 'duplicate.yaml'
    source.write_text(mapping)
    with pytest.raises(ValueError, match='duplicate YAML mapping key'):
        composer['_load_yaml'](source)


@pytest.mark.parametrize('prod_enabled', [None, False, True])
def test_go_queue_erase_setting_is_shared_by_deletion_runtimes(tmp_path, prod_enabled):
    runtime_env = ROOT / 'backend/deploy/runtime_env'
    for name in ('dev', 'prod', 'staging'):
        overlay = yaml.load((runtime_env / f'{name}.overlay.yaml').read_text(), Loader=SAFE_LOADER)
        if name == 'prod':
            if prod_enabled is None:
                overlay['overlay'].pop('go_queue_erase_required', None)
            else:
                overlay['overlay']['go_queue_erase_required'] = prod_enabled
        (tmp_path / f'{name}.overlay.yaml').write_text(yaml.safe_dump(overlay, sort_keys=False))

    environments = COMPOSER['compose_manifest'](runtime_env_dir=tmp_path)['environments']
    environments['staging'] = COMPOSER['compose_staging'](
        runtime_env_dir=tmp_path, inputs={'STAGING_REDIS_HOST': '10.0.0.7'}
    )
    for name, env in environments.items():
        expected = str(prod_enabled).lower() if name == 'prod' and prod_enabled is not None else None
        assert all(
            service['env'].get('GO_QUEUE_ERASE_REQUIRED', {}).get('value') == expected
            for service in env['cloud_run']['services'].values()
        )
        if name != 'staging':
            entry = env['gke']['config_map']['entries'].get('GO_QUEUE_ERASE_REQUIRED', {})
            assert entry.get('value') == expected


def test_go_queue_erase_setting_rejects_service_override():
    env = {'cloud_run': {'services': {'backend': {'env': {'GO_QUEUE_ERASE_REQUIRED': {'value': 'true'}}}}}}
    with pytest.raises(ValueError, match='at environment scope'):
        COMPOSER['_apply_go_queue_erase_setting'](env)


def test_conversations_v3_stage_is_shared_across_creator_finalizer_readers():
    manifest = COMPOSER['compose_manifest']()
    for env in manifest['environments'].values():
        for service in env['cloud_run']['services'].values():
            assert service['env']['CONVERSATIONS_V3_STAGE']['value'] == 'all'
        for job in env['cloud_run'].get('jobs', {}).values():
            if isinstance(job, dict):
                assert job['env']['CONVERSATIONS_V3_STAGE']['value'] == 'all'
        for name in ('backend-listen', 'pusher'):
            assert env['gke'][name]['env']['CONVERSATIONS_V3_STAGE']['config_map']['key'] == 'CONVERSATIONS_V3_STAGE'
        assert env['gke']['config_map']['entries']['CONVERSATIONS_V3_STAGE']['value'] == 'all'


def test_one_stage_source_moves_all_runtime_roles(tmp_path):
    base = ROOT / 'backend/deploy/runtime_env/_base.yaml'
    expanded = tmp_path / 'base.yaml'
    expanded.write_text(base.read_text().replace('conversations_v3_stage: all', 'conversations_v3_stage: beta'))
    manifest = COMPOSER['compose_manifest'](base_path=expanded)
    for env in manifest['environments'].values():
        assert all(s['env']['CONVERSATIONS_V3_STAGE']['value'] == 'beta' for s in env['cloud_run']['services'].values())
        assert all(
            j['env']['CONVERSATIONS_V3_STAGE']['value'] == 'beta'
            for j in env['cloud_run'].get('jobs', {}).values()
            if isinstance(j, dict)
        )
        assert env['gke']['config_map']['entries']['CONVERSATIONS_V3_STAGE']['value'] == 'beta'
        desktop_env = env['desktop_backend']['env']
        backend_env = env['cloud_run']['services']['backend']['env']
        for key in ('CONVERSATIONS_V3_STAGE', 'CONVERSATIONS_V3_FIRST_APP_BUILD'):
            assert desktop_env[key] == backend_env[key]
        assert desktop_env.get('CONVERSATIONS_V3') == backend_env.get('CONVERSATIONS_V3')


@pytest.mark.parametrize('name', ['CONVERSATIONS_V3_STAGE', 'CONVERSATIONS_V3_FIRST_APP_BUILD'])
def test_shared_v3_settings_are_public_runtime_configuration(name):
    policy = json.loads((ROOT / 'config/deployment-setting-classification.json').read_text())
    assert name in policy['kinds']['config']
    assert name not in policy['kinds']['secret']
    manifest = COMPOSER['compose_manifest']()
    for env in manifest['environments'].values():
        for service in env['cloud_run']['services'].values():
            assert name in service['env']
            assert name not in service.get('secrets', {})


def test_prod_v3_kill_switch_reaches_every_writer():
    manifest = COMPOSER['compose_manifest']()
    prod = manifest['environments']['prod']
    values = {service['env']['CONVERSATIONS_V3']['value'] for service in prod['cloud_run']['services'].values()}
    for job in prod['cloud_run'].get('jobs', {}).values():
        if isinstance(job, dict):
            values.add(job['env']['CONVERSATIONS_V3']['value'])
    values.add(prod['gke']['config_map']['entries']['CONVERSATIONS_V3']['value'])
    values.add(prod['desktop_backend']['env']['CONVERSATIONS_V3']['value'])
    assert len(values) == 1 and values <= {'on', 'off'}
    assert 'CONVERSATIONS_V3' not in manifest['environments']['dev']['gke']['config_map']['entries']


@pytest.mark.parametrize('key', ['CONVERSATIONS_V3', 'CONVERSATIONS_V3_STAGE', 'CONVERSATIONS_V3_FIRST_APP_BUILD'])
def test_v3_rejects_rendered_names_at_source_scope(key):
    with pytest.raises(ValueError, match=f'use {key.lower()} at environment scope'):
        COMPOSER['_apply_conversations_v3_stage']({key: 'value'})


def test_v3_desktop_env_is_created_when_missing():
    env = {'conversations_v3_stage': 'beta', 'conversations_v3': 'off'}
    COMPOSER['_apply_conversations_v3_stage'](env)
    assert env['desktop_backend']['env']['CONVERSATIONS_V3_STAGE']['value'] == 'beta'
    assert env['desktop_backend']['env']['CONVERSATIONS_V3']['value'] == 'off'


def test_batch_step0_bindings_are_prod_only():
    environments = COMPOSER['compose_manifest']()['environments']
    staging = COMPOSER['compose_staging'](inputs={'STAGING_REDIS_HOST': '10.0.0.7'})
    for name in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'):
        prod = environments['prod']['cloud_run']['services'][name]
        assert prod['secrets']['GO_BATCH_SESSION_EDGE_KEY'] == {'secret': 'go-batch-session-edge-key', 'version': '1'}
        assert prod['secrets']['GO_BATCH_SESSION_UID_ALLOWLIST'] == {
            'secret': 'go-batch-session-uid-allowlist',
            'version': '1',
        }
        local = environments['dev']['cloud_run']['services'][name]
        staged = staging['cloud_run']['services'][name]
        for key in ('GO_BATCH_WORKERD_URL', 'GO_BATCH_WORKERD_AUDIENCE'):
            assert prod['env'][key]['value'] == 'https://workerd-intake.internal.omi.me'
            assert key not in local['env']
            assert staged['env'][key]['value'] == ''
        for key in ('GO_BATCH_SESSION_EDGE_KEY', 'GO_BATCH_SESSION_UID_ALLOWLIST'):
            assert key not in staged['secrets']
            assert key not in local['secrets']


def test_every_prod_service_that_exports_tasks_can_renew_task_app_sign_ins():
    """Any main.py service can run utils.task_sync; without these the export stops and the task never leaves Omi.

    Pusher and backend-listen can also finalize a conversation and do not bind these yet.
    """
    services = COMPOSER['compose_manifest']()['environments']['prod']['cloud_run']['services']
    needed = {'GOOGLE_TASKS_CLIENT_ID', 'GOOGLE_TASKS_CLIENT_SECRET', 'ASANA_CLIENT_ID', 'ASANA_CLIENT_SECRET'}
    missing = {name: sorted(needed - set(service.get('secrets') or {})) for name, service in services.items()}
    assert {name: keys for name, keys in missing.items() if keys} == {}


def test_record_repair_hold_requires_matching_serving_and_producer_pins(monkeypatch):
    services = COMPOSER['compose_manifest']()['environments']['prod']['cloud_run']['services']
    manifest = 'RECORD_REPAIR_HOLD_MANIFEST_JSON'
    assert all(manifest not in service['secrets'] for service in services.values())
    for service in services.values():
        service['env']['RECORD_REPAIR_HOLD_REVISION']['value'] = '7'
    services['backend-integration']['env']['RECORD_REPAIR_HOLD_REVISION']['value'] = ''
    with pytest.raises(ValueError, match='revisions differ'):
        COMPOSER['_bind_repair_hold'](services)
    services['backend-integration']['env']['RECORD_REPAIR_HOLD_REVISION']['value'] = '7'
    assert COMPOSER['_bind_repair_hold'](services) == '7'
    for service in services.values():
        assert service['secrets'][manifest] == {'secret': 'record-repair-hold', 'version': '7'}
    check = COMPOSER['_check_repair_charts']
    values = {'recordRepairHold': {'enabled': True, 'revision': '7', 'secretName': 'record-repair-hold-7'}}
    monkeypatch.setitem(check.__globals__, '_load_yaml', lambda path: values)
    check('7')
    with pytest.raises(ValueError, match='Cloud Run'):
        check('')
    with pytest.raises(ValueError, match='Cloud Run'):
        check('8')


@pytest.mark.parametrize('override', [{}, {'revision': '6'}, {'secretName': 'record-repair-hold-6'}])
def test_repair_hold_rejects_missing_or_stale_workerd_production_pin(monkeypatch, override):
    check = COMPOSER['_check_repair_charts']
    workerd = ROOT / 'backend-go/deploy/workerd'
    pin = {'enabled': True, 'revision': '7', 'secretName': 'record-repair-hold-7'}

    def values(path):
        if path == workerd / 'values.yaml':
            return {'recordRepairHold': {'enabled': False}}
        if path == workerd / 'values-prod.yaml':
            return {'recordRepairHold': {**pin, **override}} if override else {}
        return {'recordRepairHold': pin}

    monkeypatch.setitem(check.__globals__, '_load_yaml', values)
    with pytest.raises(ValueError, match='backend-go/deploy/workerd recordRepairHold'):
        check('7')


def test_request_tracing_is_off_in_production():
    names = {'LANGCHAIN_TRACING', 'LANGCHAIN_TRACING_V2', 'LANGSMITH_TRACING', 'LANGSMITH_TRACING_V2'}

    def settings(node):
        if isinstance(node, dict):
            if node.get('name') in names:
                yield node['name'], node.get('value')
            for key, value in node.items():
                if key in names:
                    yield key, value.get('value') if isinstance(value, dict) else value
                yield from settings(value)
        elif isinstance(node, list):
            for value in node:
                yield from settings(value)

    sources = [
        yaml.load((ROOT / 'backend/deploy/runtime_env.yaml').read_text(), Loader=SAFE_LOADER)['environments']['prod']
    ]
    sources += [yaml.load((ROOT / 'backend/deploy/ops/prod.yaml').read_text(), Loader=SAFE_LOADER)]
    charts = sorted((ROOT / 'backend/charts').glob('*/prod_*values.yaml'))
    sources += [yaml.load(path.read_text(), Loader=SAFE_LOADER) for path in charts]
    found = [setting for source in sources for setting in settings(source)]
    assert len(found) >= 7
    assert {value for _, value in found} == {'false'}


@pytest.mark.parametrize('key', ['GO_RECORDING_SHADOW', 'SYNC_PART_CUSTODY', 'SYNC_PART_TRANSCRIBE'])
def test_recording_shadow_is_dark_until_reader_and_retention_are_live(key):
    for stage, env in COMPOSER['compose_manifest']()['environments'].items():
        expected = 'true' if (key == 'GO_RECORDING_SHADOW' and stage == 'prod') else 'false'
        cloud = env['cloud_run']
        for service in (env['desktop_backend'], *cloud['services'].values(), *cloud['jobs'].values()):
            assert service['env'][key] == {'value': expected, 'category': 'ops_kill'}
        for chart in ('backend-listen', 'pusher'):
            assert env['gke'][chart]['env'][key] == {'value': expected, 'category': 'ops_kill'}
            folder = ROOT / 'backend/charts' / chart
            for filename in ('values.yaml', f"{stage}_omi_{chart.replace('-', '_')}_values.yaml"):
                chart_expected = 'true' if (key == 'GO_RECORDING_SHADOW' and filename.startswith('prod_')) else 'false'
                values = yaml.load((folder / filename).read_text(), Loader=SAFE_LOADER)
                assert [item['value'] for item in values['env'] if item['name'] == key] == [chart_expected]

    for folder in ('backend-go/deploy/pushd', 'backend-go/deploy/workerd', 'backend/charts/batch-pipeline-worker'):
        directory = ROOT / folder
        for manifest in (directory / 'values.yaml', *directory.glob('*prod*.yaml')):
            expected = 'true' if (key == 'GO_RECORDING_SHADOW' and 'prod' in manifest.name) else 'false'
            assert yaml.load(manifest.read_text(), Loader=SAFE_LOADER)[key] == expected, manifest
    slot = ROOT / 'backend/deploy/listen-canary-slot-b.values.yaml'
    slot_expected = 'true' if key == 'GO_RECORDING_SHADOW' else 'false'
    assert yaml.load(slot.read_text(), Loader=SAFE_LOADER)[key] == slot_expected


def test_part_custody_shadow_samples_one_percent_in_every_manifest():
    key, sampled = 'SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT', {'value': '1', 'category': 'ops_kill'}
    for stage, env in COMPOSER['compose_manifest']()['environments'].items():
        cloud = env['cloud_run']
        for service in (env['desktop_backend'], *cloud['services'].values(), *cloud['jobs'].values()):
            assert service['env'][key] == sampled
        for chart in ('backend-listen', 'pusher'):
            assert env['gke'][chart]['env'][key] == sampled
            for filename in ('values.yaml', f"{stage}_omi_{chart.replace('-', '_')}_values.yaml"):
                values = yaml.load((ROOT / 'backend/charts' / chart / filename).read_text(), Loader=SAFE_LOADER)
                assert [item['value'] for item in values['env'] if item['name'] == key] == ['1']
    worker = ROOT / 'backend/charts/batch-pipeline-worker'
    slot = ROOT / 'backend/deploy/listen-canary-slot-b.values.yaml'
    for manifest in (worker / 'values.yaml', *worker.glob('*prod*.yaml'), slot):
        assert yaml.load(manifest.read_text(), Loader=SAFE_LOADER)[key] == '1', manifest
