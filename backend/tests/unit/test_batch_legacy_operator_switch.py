"""SCA-6157: operator scripts refuse to run unless the legacy-month switch is set explicitly.

The services pin BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED in runtime_env; an operator shell has
no manifest, so the code default (on) would bill legacy months while the services are dark.
Synthetic argv only; every refusal happens before any identity check or cloud read.
"""

import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config.batch_legacy_operator import OPERATOR_FIELD, SWITCH, operator_switch
from utils.batch_pipeline import allowance_legacy_release as release

SCRIPTS = Path(__file__).parents[2] / 'scripts'
CUTOFF = '2026-12-01T00:00:00Z'


@pytest.mark.parametrize(
    'raw,expected',
    [
        (None, None),
        ('', None),
        ('  ', None),
        ('on', 'on'),
        (' OFF ', 'off'),
        ('On', 'on'),
        # The service parser reads these as on; an operator must not rely on that.
        ('false', None),
        ('true', None),
        ('0', None),
    ],
)
def test_operator_switch_requires_an_explicit_on_or_off(raw, expected):
    assert operator_switch({} if raw is None else {SWITCH: raw}) == expected


def load(name):
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))  # the scripts import their adjacent held-disposition module
    spec = importlib.util.spec_from_file_location(f'legacy_guard_{name}', SCRIPTS / f'{name}.py')
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def unset(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    # No identity at all: a refusal for the switch proves it is checked first.
    monkeypatch.delenv('GCP_AGENT_TIER', raising=False)


REPAIR_SCRIPTS = [
    ('batch_pipeline_held_disposition', ['--stage', 'prod', '--quarantined-before', CUTOFF, '--expect-count', '1']),
    ('batch_pipeline_terminal_empty', ['--stage', 'prod', '--quarantined-before', CUTOFF, '--expect-count', '1']),
    (
        'batch_pipeline_speech_redrive',
        [
            '--stage',
            'prod',
            '--quarantined-before',
            CUTOFF,
            '--quarantined-after',
            '2026-11-01T00:00:00Z',
            '--cohort-file',
            'unused.json',
            '--expect-count',
            '1',
            '--expect-speech-count',
            '1',
            '--paid-epoch',
            '2',
        ],
    ),
]


@pytest.mark.parametrize('name,argv', REPAIR_SCRIPTS)
@pytest.mark.parametrize('value', [None, 'false'])
def test_redrive_scripts_refuse_without_an_explicit_switch(monkeypatch, unset, name, argv, value):
    if value is not None:
        monkeypatch.setenv(SWITCH, value)
    module = load(name)
    monkeypatch.setattr(sys, 'argv', [name, *argv])
    with pytest.raises(RuntimeError) as refused:
        module.main()
    assert type(refused.value).__name__ == 'Refused'
    assert str(refused.value) == 'legacy_period_switch_required'


@pytest.mark.parametrize('name,argv', REPAIR_SCRIPTS)
@pytest.mark.parametrize('mode', [[], ['--apply']])
@pytest.mark.parametrize('value', ['on', 'off'])
def test_repair_scripts_run_with_the_serving_value_in_either_mode(monkeypatch, unset, name, argv, mode, value):
    """The runbook's operator switch contract: a repair runs with whatever the services serve.

    Apply with ``off`` is accepted while the services are dark, as is ``on`` after activation.
    The switch check passes, so the run stops at the next precondition (no identity is set).
    """
    monkeypatch.setenv(SWITCH, value)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    module = load(name)
    monkeypatch.setattr(sys, 'argv', [name, *argv, *mode])
    with pytest.raises(RuntimeError) as refused:
        module.main()
    assert type(refused.value).__name__ == 'Refused'
    assert str(refused.value) == 'wrong_identity'


@pytest.mark.parametrize('mode', [[], ['--apply']])
@pytest.mark.parametrize('value', ['on', 'off'])
def test_projection_repair_runs_with_the_serving_value_in_either_mode(monkeypatch, capsys, unset, mode, value):
    monkeypatch.setenv(SWITCH, value)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    module = load('batch_pipeline_projection_repair')
    monkeypatch.setattr(sys, 'argv', ['repair', '--stage', 'prod', *mode])
    with pytest.raises(SystemExit) as stopped:
        module.main()
    assert stopped.value.code == 2
    err = capsys.readouterr().err
    assert 'wrong identity' in err and SWITCH not in err


def test_projection_repair_refuses_without_an_explicit_switch(monkeypatch, capsys, unset):
    module = load('batch_pipeline_projection_repair')
    monkeypatch.setattr(sys, 'argv', ['repair', '--stage', 'prod'])
    with pytest.raises(SystemExit) as stopped:
        module.main()
    assert stopped.value.code == 2
    assert SWITCH in capsys.readouterr().err


@pytest.mark.parametrize('value', ['on', 'off'])
def test_projection_repair_receipt_prints_the_resolved_switch(monkeypatch, capsys, value):
    from scripts import batch_pipeline_projection_repair as repair

    monkeypatch.setenv(SWITCH, value)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    monkeypatch.setenv('SYNTHETIC_OWNER', 'synthetic-owner')
    monkeypatch.setattr(sys, 'argv', ['repair', '--stage', 'prod', '--owner-env', 'SYNTHETIC_OWNER'])
    monkeypatch.setattr(repair, 'get_firestore_client', lambda: object())
    monkeypatch.setattr(repair, 'FirestoreStore', lambda namespace, **kwargs: object())
    monkeypatch.setattr(
        repair, 'plan_owner', lambda *a, **kw: {'units': [], 'plan_sha256': 'plan', 'unpinned_units': 0}
    )
    repair.main()
    assert json.loads(capsys.readouterr().out)[OPERATOR_FIELD] == value


@pytest.mark.parametrize(
    'value,apply,error',
    [
        (None, False, 'must be set explicitly'),
        ('false', False, 'must be set explicitly'),
        (None, True, 'must be set explicitly'),
        ('off', True, 'switch is off'),
    ],
)
def test_legacy_release_refuses_unless_the_switch_is_explicit_and_on_for_apply(monkeypatch, value, apply, error):
    monkeypatch.delenv(SWITCH, raising=False)
    monkeypatch.delenv('BATCH_ALLOWANCE_PARK_ENABLED', raising=False)
    if value is not None:
        monkeypatch.setenv(SWITCH, value)
    with pytest.raises(ValueError, match=error):
        release.require_enabled(apply=apply)


@pytest.mark.parametrize('value', ['on', 'off'])
def test_legacy_release_dry_run_sizes_the_release_while_dark(monkeypatch, value):
    """Panel F3 (#27051): a dry run accepts off, so the release can be sized before activation."""
    monkeypatch.setenv(SWITCH, value)
    monkeypatch.delenv('BATCH_ALLOWANCE_PARK_ENABLED', raising=False)
    assert release.require_enabled(apply=False) == value


def test_legacy_release_apply_runs_only_with_on(monkeypatch):
    monkeypatch.setenv(SWITCH, 'on')
    monkeypatch.delenv('BATCH_ALLOWANCE_PARK_ENABLED', raising=False)
    assert release.require_enabled(apply=True) == 'on'


def test_legacy_release_prints_the_resolved_switch_first(monkeypatch, capsys):
    from scripts import batch_pipeline_allowance_legacy_release as cli

    monkeypatch.setenv(SWITCH, 'off')  # a dry run while dark
    monkeypatch.delenv('BATCH_ALLOWANCE_PARK_ENABLED', raising=False)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    monkeypatch.setattr(sys, 'argv', ['release', '--stage', 'prod', '--dry-run'])
    monkeypatch.setattr(cli, 'FirestoreStore', lambda namespace: SimpleNamespace(namespace=namespace))
    monkeypatch.setattr(cli, 'firestore_rows', lambda store: Mock())
    drive = Mock()
    monkeypatch.setattr(cli, 'drive', drive)
    cli.main()
    first = capsys.readouterr().out.splitlines()[0]
    assert json.loads(first) == {OPERATOR_FIELD: 'off', 'mode': 'dry_run'}
    drive.assert_called_once()
    assert drive.call_args.kwargs['restart'] is False


def test_legacy_release_restart_is_apply_only(monkeypatch, capsys):
    from scripts import batch_pipeline_allowance_legacy_release as cli

    monkeypatch.setattr(sys, 'argv', ['release', '--stage', 'dev', '--dry-run', '--restart'])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2 and '--restart' in capsys.readouterr().err


# --- Panel F2 (#27051): each receipt names the resolved switch -------------------------------------


@pytest.fixture
def operator_env(monkeypatch):
    monkeypatch.setenv(SWITCH, 'off')
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    monkeypatch.setenv('SYNTHETIC_OWNER', 'synthetic-owner')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-bucket')
    monkeypatch.setenv('ENCRYPTION_SECRET', 's' * 32)


def owner_jobs(job):
    """A Firestore client whose owner query returns one synthetic quarantined unit."""
    client = Mock()
    doc = SimpleNamespace(id='unit-1', to_dict=lambda: dict(job))
    client.collection.return_value.where.return_value.limit.return_value.stream.return_value = [doc]
    return client


HELD_JOB = {'state': 'quarantined', 'recovery_state': 'failed_held', 'quarantined_at': 10.0}


def test_held_disposition_dry_run_receipt_names_the_switch(monkeypatch, capsys, operator_env):
    from google.cloud import firestore, storage
    from database import batch_pipeline_store
    from utils.batch_pipeline import artifact_policy

    module = load('batch_pipeline_held_disposition')
    client = owner_jobs(HELD_JOB)
    monkeypatch.setattr(firestore, 'Client', lambda **kw: client)
    monkeypatch.setattr(storage, 'Client', lambda **kw: object())
    monkeypatch.setattr(
        batch_pipeline_store,
        'FirestoreStore',
        lambda namespace, **kw: SimpleNamespace(namespace=namespace, client=client),
    )
    monkeypatch.setattr(artifact_policy, 'create_artifact_store', lambda *a: SimpleNamespace())
    monkeypatch.setattr(module, 'configure_rollout_runtime', lambda: None)
    monkeypatch.setattr(module, 'inspect_unit', lambda *a: 'silent')
    argv = ['--stage', 'prod', '--owner-env', 'SYNTHETIC_OWNER', '--quarantined-before', CUTOFF, '--expect-count', '1']
    monkeypatch.setattr(sys, 'argv', ['held', *argv])
    module.main()
    output = json.loads(capsys.readouterr().out)
    assert output['mode'] == 'dry_run' and output[OPERATOR_FIELD] == 'off'


def test_terminal_empty_metadata_receipt_names_the_switch(monkeypatch, capsys, operator_env):
    module = load('batch_pipeline_terminal_empty')
    monkeypatch.setattr(module.firestore, 'Client', lambda **kw: owner_jobs(HELD_JOB))
    monkeypatch.setattr(module, 'FirestoreStore', lambda *a, **kw: object())
    monkeypatch.setattr(module, 'configure_rollout_runtime', lambda: None)
    monkeypatch.setattr(module, 'checked_job', lambda store, sid, uid, key: dict(HELD_JOB))
    argv = ['--stage', 'prod', '--owner-env', 'SYNTHETIC_OWNER', '--quarantined-before', CUTOFF]
    monkeypatch.setattr(sys, 'argv', ['terminal', *argv, '--expect-count', '1', '--metadata-only'])
    module.main()
    output = json.loads(capsys.readouterr().out)
    assert output['mode'] == 'metadata_only' and output[OPERATOR_FIELD] == 'off'
