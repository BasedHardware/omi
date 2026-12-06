"""SCA-6184: the FinOps run records which Firestore database it read, so a stale (default) read after cutover is visible."""

import importlib.util
import pathlib

import pytest

FINOPS = pathlib.Path(__file__).resolve().parents[2] / 'scripts' / 'finops'


def _load(name, monkeypatch):
    monkeypatch.syspath_prepend(str(FINOPS))
    spec = importlib.util.spec_from_file_location('test_fsdb_' + name, FINOPS / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(('value', 'expected'), [(None, '(default)'), ('', '(default)'), ('omi-uc1', 'omi-uc1')])
def test_run_manifest_records_the_resolved_database(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)
    else:
        monkeypatch.setenv('FIRESTORE_DATABASE_ID', value)
    run_unit_cost = _load('run_unit_cost', monkeypatch)
    assert run_unit_cost.firestore_database() == expected


def test_both_manifest_builders_and_the_users_snapshot_carry_the_database():
    # Both run_manifest.json builders (full run and spend-only) and the users snapshot name the database.
    run_source = (FINOPS / 'run_unit_cost.py').read_text()
    assert run_source.count('"firestore_database": firestore_database(),') == 2
    assert '"firestore_database": fs.DATABASE,' in (FINOPS / 'pull_users.py').read_text()
