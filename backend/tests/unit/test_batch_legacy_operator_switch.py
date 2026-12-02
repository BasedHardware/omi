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


@pytest.mark.parametrize(
    'name,argv',
    [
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
    ],
)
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
    'value,error',
    [(None, 'must be set explicitly'), ('false', 'must be set explicitly'), ('off', 'switch is off')],
)
def test_legacy_release_refuses_unless_the_switch_is_explicitly_on(monkeypatch, value, error):
    monkeypatch.delenv(SWITCH, raising=False)
    monkeypatch.delenv('BATCH_ALLOWANCE_PARK_ENABLED', raising=False)
    if value is not None:
        monkeypatch.setenv(SWITCH, value)
    with pytest.raises(ValueError, match=error):
        release.require_enabled()


def test_legacy_release_prints_the_resolved_switch_first(monkeypatch, capsys):
    from scripts import batch_pipeline_allowance_legacy_release as cli

    monkeypatch.setenv(SWITCH, 'on')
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
    assert json.loads(first) == {OPERATOR_FIELD: 'on', 'mode': 'dry_run'}
    drive.assert_called_once()
