"""Operator runs never pin a recovery policy from their own process environment."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys

import pytest

from tests.unit.test_batch_pipeline_quarantine_recovery import (
    setup as setup,
    legacy_dependencies as legacy_dependencies,
    row,
)
from tests.unit.test_batch_multilingual_dispatch import enabled
from database.batch_pipeline_policy import UnpinnedPolicyRefused, load_stage_policy
from database.batch_pipeline_quarantine_recovery import SilenceDispositionStore
from database.batch_pipeline_terminal_empty import TerminalEmptyStore, intent_snapshot

OWNER = 'synthetic-owner'
SERVER = {
    'K_SERVICE': 'synthetic-serving-role',
    'BATCH_PIPELINE_RECOVERY_MODE': 'on',
    'BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST': OWNER,
    'BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED': 'true',
    'BATCH_PIPELINE_TERMINAL_EMPTY_DISPOSITION_ENABLED': 'true',
}


def laptop_env(monkeypatch, *, enabled_locally):
    """The operator's own env: deliberately different from the serving role."""
    value = 'true' if enabled_locally else 'false'
    monkeypatch.setenv('K_SERVICE', 'operator-laptop')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_MODE', 'on' if enabled_locally else 'off')
    monkeypatch.setenv('BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED', value)
    monkeypatch.setenv('BATCH_PIPELINE_TERMINAL_EMPTY_DISPOSITION_ENABLED', value)


def unpinned(client):
    job = row(client)
    assert 'recovery' not in (job.get('policy_parts') or {})
    return job


def test_other_operator_stores_refuse_unpinned_unit_without_writes(setup, monkeypatch, legacy_dependencies):
    client, store, binding, _, _, _, _ = enabled(setup, monkeypatch, legacy_dependencies)
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED', 'true')
    laptop_env(monkeypatch, enabled_locally=True)
    job = unpinned(client)
    before = deepcopy(client.rows)
    with pytest.raises(UnpinnedPolicyRefused):
        SilenceDispositionStore(store, server_flags=None).prepare_silence('bad', binding.owner_id, 'plan', 100)
    with pytest.raises(UnpinnedPolicyRefused):
        TerminalEmptyStore(store, server_flags=None).prepare(
            'bad', binding.owner_id, 'plan', intent_snapshot(job), 'silence', False, 100
        )
    assert client.rows == before


def test_operator_stores_require_an_explicit_choice(setup):
    _, store, *_ = setup
    for cls in (TerminalEmptyStore, SilenceDispositionStore):
        with pytest.raises(TypeError):
            cls(store)


@pytest.mark.parametrize('server_flags', [None, SERVER])
def test_operator_copies_a_stored_sibling_part_without_resolving(setup, monkeypatch, legacy_dependencies, server_flags):
    client, store, *_ = enabled(setup, monkeypatch, legacy_dependencies)
    laptop_env(monkeypatch, enabled_locally=True)
    stored = {**SERVER, 'K_SERVICE': 'anchor-serving-role'}
    from config.policy import resolve_stage_policy

    pinned = resolve_stage_policy(OWNER, 'recovery', flags=stored).to_dict()
    sibling = client.rows[('batch_pipeline_prod_jobs', 'good')]
    sibling.update(policy_parts={'recovery': pinned}, policy_part_sources={'recovery': 'fallback'})
    row(client)['projection_binding']['segment_ids'] = ['good', 'bad']
    unpinned(client)
    _, policy = load_stage_policy(store, 'bad', 'recovery', server_flags=server_flags)
    assert policy.to_dict() == pinned and policy.source_role == 'anchor-serving-role'
    job = row(client)
    assert job['policy_parts']['recovery'] == pinned
    assert job['policy_part_sources']['recovery'] == 'fallback'
    assert client.rows[('batch_pipeline_prod_jobs', 'good')]['policy_parts']['recovery'] == pinned


def test_inherited_recovery_prepare_uses_the_operator_choice(setup, monkeypatch, legacy_dependencies):
    client, store, binding, *_ = enabled(setup, monkeypatch, legacy_dependencies)
    laptop_env(monkeypatch, enabled_locally=True)
    unpinned(client)
    before = deepcopy(client.rows)
    with pytest.raises(UnpinnedPolicyRefused):
        SilenceDispositionStore(store, server_flags=None).prepare('bad', binding.owner_id, 100)
    assert client.rows == before


def test_serving_path_still_resolves_its_own_environment(setup, monkeypatch, legacy_dependencies):
    client, store, *_ = enabled(setup, monkeypatch, legacy_dependencies)
    monkeypatch.setenv('K_SERVICE', 'backend-integration')
    unpinned(client)
    _, policy = load_stage_policy(store, 'bad', 'recovery')
    job = row(client)
    assert policy.source_role == 'backend-integration' and policy.recovery_enabled
    assert job['policy_parts']['recovery'] == policy.to_dict()
    assert job['policy_part_sources']['recovery'] == 'fallback'


def load_held():
    path = Path(__file__).parents[2] / 'scripts'
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
    spec = importlib.util.spec_from_file_location('held_operator_flags', path / 'batch_pipeline_held_disposition.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_server_flags_file_is_explicit_scoped_and_validated(tmp_path, monkeypatch):
    held = load_held()
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_MODE', 'on')
    assert held.load_server_flags(None) is None
    source = tmp_path / 'server.json'
    source.write_text(json.dumps({**SERVER, 'ENCRYPTION_SECRET': 'synthetic-secret', 'OTHER': 'x'}))
    assert held.load_server_flags(str(source)) == SERVER
    for body, reason in (
        ('{', 'server_flags_unreadable'),
        (json.dumps(['K_SERVICE']), 'server_flags_invalid'),
        (json.dumps({'K_SERVICE': 'role', 'BATCH_PIPELINE_RECOVERY_MODE': True}), 'server_flags_invalid'),
        (json.dumps({'BATCH_PIPELINE_RECOVERY_MODE': 'on'}), 'server_flags_role_required'),
    ):
        source.write_text(body)
        with pytest.raises(held.Refused, match=reason):
            held.load_server_flags(str(source))
    with pytest.raises(held.Refused, match='server_flags_unreadable'):
        held.load_server_flags(str(tmp_path / 'missing.json'))
