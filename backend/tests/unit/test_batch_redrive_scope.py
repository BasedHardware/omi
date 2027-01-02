"""Scoped CLI dry-run/apply/replay without a cloud client or paid provider."""

import json

import pytest

from utils.batch_pipeline import redrive_scope as scope


def test_selection_excludes_old_spent_receipts_and_nonheld():
    base = dict(quarantined_at=100, state='quarantined', recovery_state='failed_held')
    assert scope.eligible(base, 100, 110)
    for patch in [
        dict(quarantined_at=99),
        dict(quarantined_at=111),
        dict(state='committed'),
        dict(recovery_state='running'),
        dict(speech_redrive={'state': 'failed_held'}),
        dict(silence_disposition={'state': 'completed'}),
    ]:
        assert not scope.eligible({**base, **patch}, 100, 110)


def test_manifest_is_private_create_only_and_binds_scope(tmp_path):
    path = tmp_path / 'private.json'
    spec = scope.scope_body('synthetic-owner', 'batch_pipeline_prod', 50, 150, True, None)
    manifest = {'scope': spec, 'units': [['a', 'f' * 64, 'speech']]}
    scope.write(path, manifest)
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        scope.write(path, manifest)
    assert scope.load(path, spec, 1) == manifest
    for change in [dict(owner_id='foreign'), dict(after=49), dict(before=151), dict(silent=False)]:
        with pytest.raises(scope.ScopeRefused, match='cohort_scope_changed'):
            scope.load(path, {**spec, **change}, 1)
        assert scope.digest({'scope': {**spec, **change}, 'units': manifest['units']}) != scope.digest(manifest)
    manifest['units'].append(manifest['units'][0])
    path.write_text(json.dumps(manifest))
    with pytest.raises(scope.ScopeRefused, match='invalid_cohort_unit'):
        scope.load(path, spec, 2)
