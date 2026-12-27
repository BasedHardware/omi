"""SCA-6184: the FinOps run records which Firestore database it read, so a stale (default) read after cutover is visible."""

import importlib.util
import pathlib
import sys

import pytest

FINOPS = pathlib.Path(__file__).resolve().parents[2] / 'scripts' / 'finops'


def _load(name, monkeypatch):
    monkeypatch.syspath_prepend(str(FINOPS))
    spec = importlib.util.spec_from_file_location('test_fsdb_' + name, FINOPS / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(('value', 'expected'), [(None, 'omi-uc1'), ('', 'omi-uc1'), ('omi-uc1', 'omi-uc1')])
def test_run_manifest_records_the_resolved_database(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)
    else:
        monkeypatch.setenv('FIRESTORE_DATABASE_ID', value)
    run_unit_cost = _load('run_unit_cost', monkeypatch)
    assert run_unit_cost.firestore_database() == expected
    fs = _load('fs', monkeypatch)
    assert fs.DATABASE == expected
    pull_ledger = _load('pull_ledger', monkeypatch)
    monkeypatch.setattr(pull_ledger, 'get_token', lambda: 'stub')
    assert f'/databases/{expected}/' in pull_ledger.Api('based-hardware', 'llm_gateway_attempts').base


def test_finops_rejects_the_legacy_production_database(monkeypatch):
    monkeypatch.setenv('FIRESTORE_DATABASE_ID', '(default)')
    run_unit_cost = _load('run_unit_cost', monkeypatch)
    with pytest.raises(ValueError, match='requires a named Firestore database'):
        run_unit_cost.firestore_database()
    with pytest.raises(SystemExit, match='requires a named Firestore database'):
        _load('fs', monkeypatch)
    pull_ledger = _load('pull_ledger', monkeypatch)
    with pytest.raises(ValueError, match='requires a named Firestore database'):
        pull_ledger.Api('based-hardware', 'llm_gateway_attempts')


def test_finops_keeps_production_pinned_to_omi_uc1(monkeypatch):
    monkeypatch.setenv('FIRESTORE_DATABASE_ID', 'staging')
    run_unit_cost = _load('run_unit_cost', monkeypatch)
    with pytest.raises(SystemExit, match='FinOps requires Firestore database omi-uc1'):
        run_unit_cost.firestore_database()
    with pytest.raises(SystemExit, match='FinOps requires Firestore database omi-uc1'):
        _load('fs', monkeypatch)


@pytest.mark.parametrize('database', ['(default)', 'staging'])
def test_cloud_run_finops_uses_the_selected_development_database(monkeypatch, database):
    monkeypatch.setenv('FINOPS_AUTH', 'cloudrun')
    monkeypatch.setenv('FINOPS_FIRESTORE_PROJECT', 'based-hardware-dev')
    monkeypatch.setenv('FIRESTORE_DATABASE_ID', database)
    run_unit_cost = _load('run_unit_cost', monkeypatch)
    assert run_unit_cost.FIRESTORE_PROJECT == 'based-hardware-dev'
    assert run_unit_cost.firestore_database() == database
    fs = _load('fs', monkeypatch)
    assert fs.BASE.endswith(f'/projects/based-hardware-dev/databases/{database}/documents')
    pull_ledger = _load('pull_ledger', monkeypatch)
    monkeypatch.setattr(pull_ledger, 'get_token', lambda: 'stub')
    assert pull_ledger.Api(run_unit_cost.FIRESTORE_PROJECT, 'llm_gateway_attempts').base == fs.BASE


def test_both_manifest_builders_and_the_users_snapshot_carry_the_database():
    # Both run_manifest.json builders (full run and spend-only) and the users snapshot name the database.
    run_source = (FINOPS / 'run_unit_cost.py').read_text()
    assert run_source.count('"firestore_database": firestore_database(),') == 2
    assert '"firestore_database": fs.DATABASE,' in (FINOPS / 'pull_users.py').read_text()


def test_pull_ledger_refuses_dates_the_ledger_ttl_may_have_expired(monkeypatch):
    import datetime as dt

    pull_ledger = _load('pull_ledger', monkeypatch)
    today = dt.date(2027, 2, 1)
    dates = ['2026-12-01', '2026-12-15', '2026-12-16', '2027-01-02', '2027-01-03', '2027-01-30']
    # Back-stamped history can also be incomplete.
    assert pull_ledger.expired_dates(dates, today) == dates[:4]


def test_expired_ledger_notice_does_not_promise_a_rollup_after_deletion(monkeypatch, tmp_path, capsys):
    ledger = _load('pull_ledger', monkeypatch)
    monkeypatch.setattr(ledger, 'Api', lambda *a: pytest.fail('no Firestore access for expired dates'))
    monkeypatch.setattr(sys, 'argv', ['pull_ledger', '--out', str(tmp_path), '--dates', '2000-01-01'])
    with pytest.raises(SystemExit) as error:
        ledger.main()
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert '30-day TTL' in message
    assert 'may be missing for deleted accounts' in message
