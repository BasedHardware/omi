"""Offline spend-ledger contracts. Only reduced aggregate fixtures; no cloud IO."""

import datetime as dt
import importlib.util
import json
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from types import SimpleNamespace

import pytest

FINOPS = pathlib.Path(__file__).resolve().parents[2] / 'scripts' / 'finops'
FIXTURE = pathlib.Path(__file__).parent / 'fixtures' / 'finops' / 'spend_sample'
SYNTHETIC_CONFIG = pathlib.Path(__file__).parent / 'fixtures' / 'finops' / 'synthetic_config'
DAY = '2026-11-04'


def load(name):
    spec = importlib.util.spec_from_file_location('test_spend_' + name, FINOPS / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(FINOPS))
    monkeypatch.delenv('FINOPS_AUTH', raising=False)
    monkeypatch.setenv('FINOPS_CONFIG_DIR', str(SYNTHETIC_CONFIG))
    return SimpleNamespace(assemble=load('assemble_spend_daily'), loader=load('load_bigquery'))


def replay(modules, tmp_path):
    return modules.assemble.assemble(FIXTURE, tmp_path, DAY, DAY, DAY)


def write(path, value):
    path.write_text(json.dumps(value))


def test_projection_flags_cover_entire_taxonomy_and_match_embedded_classes(modules):
    basis = json.loads(modules.assemble.basis_path().read_text())
    generator = load('sync_spend_basis')
    assert basis['version']
    assert set(basis['lines']) == set(generator.TAXONOMY)
    for rule in basis['lines'].values():
        assert type(rule['in_all_in']) is bool
        assert type(rule['in_margin_basis']) is bool
        assert rule['basis_class'] in {'fixed', 'variable', 'memo', 'crosscheck'}
        # Basis 2026-11-28.1: variable implies all-in; neither flag is a memo line or a cross-check.
        assert rule['basis_class'] == (
            'variable' if rule['in_margin_basis'] else 'fixed' if rule['in_all_in'] else rule['basis_class']
        )
        assert rule['in_all_in'] or rule['basis_class'] in {'memo', 'crosscheck'}
        if rule['class_rule']:
            assert rule['basis_class'] == basis['line_classes'][rule['class_rule']]['class']
    source = dict(
        version=basis['version'],
        adjustments=basis['adjustments'],
        exclusions=basis['exclusions'],
        split=dict(line_classes=basis['line_classes'], stripe_and_pinecone={}),
    )
    assert generator.project(source) == basis  # no KB dependency
    assert generator.project(json.loads(json.dumps(source))) == basis
    assert basis['version'] == modules.loader.MARGIN_BASIS_VERSION


def test_pull_gcp_margin_class_sql_includes_variable_cloud_run_services():
    pull_gcp = load('pull_gcp')
    services = "('backend', 'backend-integration', 'backend-sync', 'desktop-backend')"
    assert f"IFNULL(resource.name, '') IN {services}" in pull_gcp.MARGIN_CLASS_SQL
    assert "backend-projection-pump" not in pull_gcp.MARGIN_CLASS_SQL


@pytest.mark.parametrize(
    ('sku', 'component'),
    [
        ('Cloud Firestore Read Ops', 'firestore_reads'),
        ('Cloud Firestore Read Ops (named databases)', 'firestore_reads'),
        ('Cloud Firestore Read Ops (named databases) Iowa', 'firestore_reads'),
        ('Cloud Firestore Entity Writes (named databases) Iowa', 'firestore_other'),
        ('Cloud Firestore Storage (named databases) Iowa', 'firestore_other'),
    ],
)
def test_gcp_component_classifier_firestore_skus(tmp_path, sku, component):
    classifier = load('pull_gcp').classifier(tmp_path / 'one_time_events.json')
    # Run the Firestore branches locally. The rest of the CASE uses BigQuery-only syntax.
    firestore_case = classifier.split(' firestore\n', 1)[1].split('--', 1)[0]
    firestore_case = firestore_case.replace('sku.description', 'sku').replace('service.description', 'service')
    with closing(sqlite3.connect(':memory:')) as db:
        result = db.execute(f"SELECT CASE {firestore_case} END FROM (SELECT ? AS sku, 'App Engine' AS service)", (sku,))
        assert result.fetchone() == (component,)


def test_memo_lines_are_exactly_the_ruled_ones(modules):
    lines = json.loads(modules.assemble.basis_path().read_text())['lines']
    assert {line for line, rule in lines.items() if rule['basis_class'] == 'crosscheck'} == {'stt_modulate_modelled'}
    memo = {line for line, rule in lines.items() if not rule['in_all_in']}
    assert memo == {
        'gcp_vertex_provisioned_throughput',  # (a)
        'gcp_dev',
        'gcp_one_time',  # one_time_events.json: dated one-off prod GCP charges
        'saas_anthropic_seats',  # (b)
        'saas_coding_plans',  # SCA-5477
        'xai',  # (c)
        'replicate',  # (c)
        'stripe_fees_other',  # (g)
        'stt_modulate_modelled',  # (f) cross-check
        'saas_company_overhead',  # ruling 18 class memo
        'saas_engineering_tooling',  # David 2026-12-06 Split A cleanup / Option A (memo)
        'saas_unknown',  # David 2026-12-06 Split A cleanup / Option A (memo)
        'saas_one_time',  # ruling 18
    }
    # David 2026-12-16: Redis and PostHog are real prod COGS, in all-in but not variable.
    for line in ('saas_product_runtime', 'saas_posthog'):
        assert lines[line]['in_all_in'] is True
        assert lines[line]['in_margin_basis'] is False
        assert lines[line]['basis_class'] == 'fixed'
    assert {'agent_tooling_claude_code', 'stripe_fees', 'openrouter', 'stt_modulate_cash', 'saas_tooling'}.isdisjoint(
        lines
    )


def test_fixture_replays_the_2026_11_28_basis(modules, tmp_path):
    artifact = replay(modules, tmp_path)
    rows = {r['line']: r for r in artifact['rows'] if r['date'] == DAY}
    variable = {line: r['usd'] for line, r in rows.items() if r['in_margin_basis']}
    assert variable == pytest.approx(
        {
            'gcp:firestore:usage': 120.0,
            'gcp_vertex_ai': 15.0,
            'gcp_gemini_api': 5.0,
            'llm_openai': 80.0,
            'llm_anthropic_api': 0,
            'openrouter_run_rate': 0,
            'stt_soniox': 12.50,
            'stt_modulate_run_rate': 300 / 30,
            'stripe_fees_subscription': 30.0,
        }
    )
    assert 'saas_unknown' not in rows
    fixed = {line: r['usd'] for line, r in rows.items() if r['in_all_in'] and not r['in_margin_basis']}
    assert fixed == pytest.approx(
        {
            'gcp:app_engine': 0,
            'gcp:compute_engine': 300.0,
            'infra_non_gcp': 10.0,
            'saas_product_runtime': 0,
            'saas_posthog': 0,
        }
    )
    memo = {line: r['usd'] for line, r in rows.items() if not r['in_all_in']}
    assert memo == pytest.approx(
        {
            'gcp_vertex_provisioned_throughput': 50.0,
            'gcp_dev': 1.0,
            'stripe_fees_other': 10.0,
            'saas_anthropic_seats': 0,
            'saas_coding_plans': 0,
            'xai': 0,
            'replicate': 0,
            'saas_company_overhead': 190,
            'saas_engineering_tooling': 0,
            'saas_one_time': 10,
        }
    )
    assert all(r['basis_class'] == 'memo' for r in rows.values() if not r['in_all_in'])
    assert 'pinecone' not in rows  # no Pinecone invoice in the window: unavailable, never a rate card
    assert rows['llm_anthropic_api']['status'] == 'measured'
    detail = json.loads((tmp_path / 'spend_daily_gcp_sku.json').read_text())
    assert sum(r['usd_net'] for r in detail) == pytest.approx(491.0)
    assert all(r['basis_version'] == '2026-11-28.1' and r['inputs_settled'] for r in artifact['rows'])
    assert set(artifact['scopes']) >= {'rate_card', 'stripe_api', 'prometheus', 'mercury', 'billing_export'}


def test_gcp_usage_split_is_required_and_must_reconcile(modules, tmp_path):
    raw = tmp_path / 'raw'
    shutil.copytree(FIXTURE, raw)
    (raw / 'gcp_day_margin_class.json').unlink()
    with pytest.raises(ValueError, match='usage split'):
        modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)
    rows = json.loads((FIXTURE / 'gcp_day_margin_class.json').read_text())
    rows[1]['net'] = '1100'
    write(raw / 'gcp_day_margin_class.json', rows)
    with pytest.raises(ValueError, match='usage split 2026-11-04'):
        modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)


ONE_TIME_EVENTS = {
    'events': [
        {
            'component': 'one_time_synthetic_backfill',
            'date_from': '2026-11-03',
            'date_to': '2026-11-04',
            'service': 'App Engine',
            'sku_like': 'Cloud Firestore Read Ops%',
            'resource_like': '%/databases/synthetic-migration%',
        },
        {
            'component': 'one_time_synthetic_restore',
            'date_from': '2026-11-04',
            'date_to': '2026-11-04',
            'sku_like': '%Restore%',
        },
    ]
}


def _local_sql(expr):
    """Make the one-time rule SQL runnable in sqlite (it uses only DATE, LIKE, IFNULL, =)."""
    for bq_name, local in (
        ('sku.description', 'sku'),
        ('service.description', 'service'),
        ('resource.global_name', 'resource_global_name'),
        ('resource.name', 'resource_name'),
    ):
        expr = expr.replace(bq_name, local)
    return expr


def test_pull_gcp_one_time_predicate_matches_exactly_the_classifier_one_time_branches(tmp_path):
    pull_gcp = load('pull_gcp')
    events = tmp_path / 'one_time_events.json'
    write(events, ONE_TIME_EVENTS)
    predicate = _local_sql(pull_gcp.one_time_predicate(events))
    case = _local_sql(pull_gcp.one_time_case(events))
    samples = [
        # (usage_start_time, service, sku, resource_global_name, resource_name)
        ('2026-11-04 10:00:00', 'App Engine', 'Cloud Firestore Read Ops', '//x/databases/synthetic-migration', None),
        (
            '2026-11-03 00:00:00',
            'App Engine',
            'Cloud Firestore Read Ops (named databases)',
            None,
            '//x/databases/synthetic-migration-2',
        ),
        ('2026-11-05 00:00:00', 'App Engine', 'Cloud Firestore Read Ops', '//x/databases/synthetic-migration', None),
        ('2026-11-04 10:00:00', 'App Engine', 'Cloud Firestore Read Ops', '//x/databases/(default)', None),
        ('2026-11-04 10:00:00', 'App Engine', 'Cloud Firestore Backup Restore', None, None),
        ('2026-11-04 10:00:00', 'Compute Engine', 'Synthetic Disk Restore', None, None),
        ('2026-11-02 10:00:00', 'App Engine', 'Cloud Firestore Backup Restore', None, None),
    ]
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('PRAGMA case_sensitive_like = ON')  # BigQuery LIKE is case-sensitive
        db.execute('CREATE TABLE t (usage_start_time, service, sku, resource_global_name, resource_name)')
        db.executemany('INSERT INTO t VALUES (?, ?, ?, ?, ?)', samples)
        got = db.execute(f'SELECT {predicate}, CASE {case} ELSE NULL END FROM t ORDER BY rowid').fetchall()
    assert [bool(flag) for flag, _ in got] == [True, True, False, False, True, True, False]
    assert all(bool(flag) == (component is not None) for flag, component in got)  # same rules, same rows


def test_pull_gcp_spend_inputs_carry_is_one_time_and_default_to_false(tmp_path):
    pull_gcp = load('pull_gcp')
    missing = tmp_path / 'absent.json'
    assert pull_gcp.one_time_predicate(missing) == 'FALSE'
    write(tmp_path / 'empty.json', {'events': []})
    assert pull_gcp.one_time_predicate(tmp_path / 'empty.json') == 'FALSE'
    events = tmp_path / 'one_time_events.json'
    write(events, ONE_TIME_EVENTS)
    predicate = pull_gcp.one_time_predicate(events)
    for render in (pull_gcp.service_sku_sql, pull_gcp.margin_class_sql):
        sql = render('t', 'WHERE TRUE', 'cost', events)
        assert '%s AS is_one_time' % predicate in sql
        assert '{' not in sql
        assert pull_gcp.one_time_predicate(missing) + ' AS is_one_time' in render('t', 'WHERE TRUE', 'cost', missing)
    assert 'GROUP BY 1,2,3,4,5 ' in pull_gcp.service_sku_sql('t', 'WHERE TRUE', 'cost', events)
    assert 'GROUP BY 1, 2, 3, 4, 5, 6 ' in pull_gcp.margin_class_sql('t', 'WHERE TRUE', 'cost', events)


def _one_time_raw(tmp_path, sku_rows=(), class_rows=(), split=None):
    """The replay fixture plus one-time rows. `split` moves part of an existing row to one-time."""
    raw = tmp_path / 'raw'
    shutil.copytree(FIXTURE, raw)
    sku = json.loads((FIXTURE / 'gcp_day_service_sku.json').read_text())
    margin = json.loads((FIXTURE / 'gcp_day_margin_class.json').read_text())
    if split:
        sku_index, class_index, usd = split
        for rows, index in ((sku, sku_index), (margin, class_index)):
            moved = dict(rows[index], net=str(usd), is_one_time=True)
            rows[index] = dict(rows[index], net=str(float(rows[index]['net']) - usd), is_one_time=False)
            rows.append(moved)
    write(raw / 'gcp_day_service_sku.json', sku + list(sku_rows))
    write(raw / 'gcp_day_margin_class.json', margin + list(class_rows))
    return raw


def _view_totals(rows):
    """margin_daily's sums (load_bigquery.MARGIN_DAILY_VIEW) over one day's rows."""
    return dict(
        variable=sum(r['usd'] for r in rows if r['in_margin_basis']),
        all_in=sum(r['usd'] for r in rows if r['in_all_in']),
        fixed_cloud=sum(
            r['usd'] for r in rows if r['in_all_in'] and not r['in_margin_basis'] and not r['line'].startswith('saas_')
        ),
        memo=sum(r['usd'] for r in rows if r['basis_class'] == 'memo'),
    )


def test_one_time_variable_sku_moves_to_memo_and_out_of_usage_and_fixed(modules, tmp_path):
    baseline = [r for r in replay(modules, tmp_path / 'base')['rows'] if r['date'] == DAY]
    # 30 of the 100 prod Firestore Read Ops dollars are a dated one-off backfill.
    raw = _one_time_raw(tmp_path, split=(0, 0, 30.0))
    artifact = modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)
    rows = [r for r in artifact['rows'] if r['date'] == DAY]
    by_line = {r['line']: r for r in rows}
    assert by_line['gcp:firestore:usage']['usd'] == pytest.approx(90.0)
    assert by_line['gcp:app_engine']['usd'] == pytest.approx(0.0)
    one_time = by_line['gcp_one_time']
    assert one_time['usd'] == pytest.approx(30.0)
    assert (one_time['in_all_in'], one_time['in_margin_basis'], one_time['basis_class']) == (False, False, 'memo')
    assert one_time['source'] == 'billing_export' and one_time['status'] == 'billed'
    before, after = _view_totals(baseline), _view_totals(rows)
    assert after['variable'] == pytest.approx(before['variable'] - 30.0)
    assert after['all_in'] == pytest.approx(before['all_in'] - 30.0)
    assert after['fixed_cloud'] == pytest.approx(before['fixed_cloud'])
    assert after['memo'] == pytest.approx(before['memo'] + 30.0)
    # Every prod dollar is still in exactly one line.
    gcp_prod = [r for r in rows if r['source'] == 'billing_export' and r['line'] != 'gcp_dev']
    assert sum(r['usd'] for r in gcp_prod) == pytest.approx(490.0)
    detail = json.loads((tmp_path / 'out' / 'spend_daily_gcp_sku.json').read_text())
    assert sum(r['usd_net'] for r in detail) == pytest.approx(491.0)  # the SKU detail is unchanged


def test_one_time_fixed_and_vertex_skus_move_to_memo_and_out_of_all_in(modules, tmp_path):
    baseline = [r for r in replay(modules, tmp_path / 'base')['rows'] if r['date'] == DAY]
    restore = dict(usage_day=DAY, project_id='based-hardware', service='App Engine', is_one_time=True)
    sku_rows = [
        dict(restore, sku='Cloud Firestore Backup Restore', net='40.0'),
        dict(restore, service='Vertex AI', sku='Synthetic Restore Job', net='7.0'),
    ]
    class_rows = [
        dict(
            usage_day=DAY,
            project_class='prod',
            service='App Engine',
            margin_group='firestore',
            usage_variable=False,
            is_one_time='true',
            net='40.0',
        ),
        dict(
            usage_day=DAY,
            project_class='prod',
            service='Vertex AI',
            margin_group='other',
            usage_variable=False,
            is_one_time='true',
            net='7.0',
        ),
    ]
    raw = _one_time_raw(tmp_path, sku_rows, class_rows)
    rows = [r for r in modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)['rows'] if r['date'] == DAY]
    by_line = {r['line']: r['usd'] for r in rows}
    assert by_line['gcp_one_time'] == pytest.approx(47.0)
    assert by_line['gcp:app_engine'] == pytest.approx(0.0)
    assert by_line['gcp:firestore:usage'] == pytest.approx(120.0)
    assert by_line['gcp_vertex_ai'] == pytest.approx(15.0)
    before, after = _view_totals(baseline), _view_totals(rows)
    assert {k: after[k] for k in ('variable', 'all_in', 'fixed_cloud')} == pytest.approx(
        {k: before[k] for k in ('variable', 'all_in', 'fixed_cloud')}
    )
    assert after['memo'] == pytest.approx(before['memo'] + 47.0)


def test_one_time_match_on_a_dev_row_stays_gcp_dev(modules, tmp_path):
    dev = dict(
        usage_day=DAY,
        project_id='based-hardware-dev',
        service='App Engine',
        sku='Cloud Firestore Backup Restore',
        net='4.0',
        is_one_time=True,
    )
    dev_class = dict(
        usage_day=DAY,
        project_class='dev',
        service='App Engine',
        margin_group='firestore',
        usage_variable=False,
        is_one_time=True,
        net='4.0',
    )
    raw = _one_time_raw(tmp_path, [dev], [dev_class])
    rows = {
        r['line']: r['usd']
        for r in modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)['rows']
        if r['date'] == DAY
    }
    assert rows['gcp_dev'] == pytest.approx(5.0)
    assert 'gcp_one_time' not in rows  # dev is already memo; never counted twice


def test_spend_inputs_without_one_time_flags_replay_unchanged(modules, tmp_path):
    baseline = replay(modules, tmp_path / 'base')['rows']
    assert not any(r['line'] == 'gcp_one_time' for r in baseline)  # artifacts pulled before the flag
    raw = tmp_path / 'raw'
    shutil.copytree(FIXTURE, raw)
    for name in ('gcp_day_service_sku.json', 'gcp_day_margin_class.json'):
        rows = json.loads((FIXTURE / name).read_text())
        write(raw / name, [dict(r, is_one_time='false') for r in rows])  # rules matched nothing
    flagged = modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)['rows']
    assert [(r['line'], r['usd']) for r in flagged] == [(r['line'], r['usd']) for r in baseline]


def test_a_basis_projected_before_gcp_one_time_still_writes_it_as_memo(modules, tmp_path):
    basis = json.loads(modules.assemble.basis_path().read_text())
    del basis['lines']['gcp_one_time']
    raw = _one_time_raw(tmp_path, split=(0, 0, 30.0))
    rows = modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY, basis=basis)['rows']
    one_time = next(r for r in rows if r['line'] == 'gcp_one_time')
    assert (one_time['usd'], one_time['in_all_in'], one_time['in_margin_basis'], one_time['basis_class']) == (
        pytest.approx(30.0),
        False,
        False,
        'memo',
    )
    with pytest.raises(KeyError):  # any other unknown line still fails loudly
        modules.assemble.rule_key(basis, 'gcp_unknown_line')


def test_one_time_flags_must_agree_across_both_spend_inputs(modules, tmp_path):
    raw = _one_time_raw(tmp_path, split=(0, 0, 30.0))
    margin = json.loads((raw / 'gcp_day_margin_class.json').read_text())
    write(raw / 'gcp_day_margin_class.json', [{k: v for k, v in r.items() if k != 'is_one_time'} for r in margin])
    with pytest.raises(ValueError, match='one-time split 2026-11-04'):
        modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)


def test_margin_daily_sums_memo_by_basis_class_not_by_line_name(modules):
    loader = modules.loader
    ddl = loader.MARGIN_DAILY_VIEW.format(
        p=loader.PROJECT,
        ds=loader.DATASET,
        v=loader.MARGIN_BASIS_VERSION,
        dpm=loader.MARGIN_DAYS_PER_MONTH,
        switch=loader.PROFIT_BASIS_SWITCH,
        new_basis=loader.PROFIT_BASIS_VERSION,
    )
    assert "SUM(IF(basis_class = 'memo', usd, 0)), NULL) AS memo_usd" in ddl
    assert 'gcp_one_time' not in ddl and 'gcp_dev' not in ddl  # flags decide, so no view change


@pytest.mark.parametrize(
    'day,cash,end,expected',
    [
        # The covering invoice (next month's Pinecone cash) once it has posted.
        ('2026-10-15', {'2026-10-02': 924.68, '2026-11-02': 2409.63}, '2026-11-26', 2409.63 / 31),
        # Until then, the latest invoice over the days of the month it covered.
        ('2026-11-20', {'2026-10-02': 924.68, '2026-11-02': 2409.63}, '2026-11-26', 2409.63 / 31),
        ('2026-09-30', {'2026-10-02': 924.68}, '2026-10-20', 924.68 / 30),
        ('2026-09-30', {}, '2026-10-20', None),
        # A later invoice (covering a later month) is never an earlier month's interim.
        ('2026-09-15', {'2026-09-02': 1023.91, '2026-11-02': 2409.63}, '2026-11-26', 1023.91 / 31),
    ],
)
def test_pinecone_is_the_invoice_over_the_days_it_covers(modules, day, cash, end, expected):
    priced = modules.assemble.pinecone_day(day, cash, end)
    if expected is None:
        assert priced is None
    else:
        assert priced[0] == pytest.approx(expected)
        assert ('interim' in priced[1]) == (day >= '2026-11-01' or day == '2026-09-15')


def test_missing_inputs_never_become_zero_and_unsettled_dates_never_publish(modules, tmp_path):
    raw = tmp_path / 'raw'
    raw.mkdir()
    artifact = modules.assemble.assemble(raw, tmp_path / 'out', DAY, '2026-11-05', DAY)
    assert artifact['rows'] == []  # no configured dollars without a source
    assert artifact['scopes']['rate_card'] == [DAY]  # the retired rate card is still replaced
    write(raw / 'anthropic_cost_daily.json', {'data': []})
    artifact = modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)
    assert next(r['usd'] for r in artifact['rows'] if r['line'] == 'llm_anthropic_api') == 0
    write(raw / 'anthropic_cost_daily.json', {'status': 'skipped'})
    artifact = modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)
    assert not any(r['line'] == 'llm_anthropic_api' for r in artifact['rows'])


def test_modelled_modulate_is_memo_and_no_tooling_cap(modules, tmp_path):
    raw = tmp_path / 'raw'
    shutil.copytree(FIXTURE, raw)
    modulate = load('pull_modulate_modelled')
    ts = int(dt.datetime(2026, 11, 5, tzinfo=dt.timezone.utc).timestamp())
    seconds = modulate.modulate_seconds(
        {
            'daily': {
                'd_live_stt_audio_seconds': {
                    'result': {
                        'status': 'success',
                        'data': {'result': [{'metric': {'provider': 'modulate'}, 'values': [[ts, '36000']]}]},
                    }
                }
            }
        },
        DAY,
        DAY,
    )
    price = {'price_usd_per_hour': '0.06'}
    write(
        raw / 'stt_modulate_modelled_daily.json',
        dict(status='ready', rows=modulate.modelled_rows(seconds, price, {}, modulate.rest_prices())),
    )
    cash = json.loads((raw / 'mercury_vendor_spend_daily.json').read_text())
    cash['rows'].append(dict(date=DAY, vendor='anthropic', category='saas', amount_usd='7000', transaction_count=1))
    write(raw / 'mercury_vendor_spend_daily.json', cash)
    artifact = modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)
    rows = {r['line']: r for r in artifact['rows'] if r['date'] == DAY}
    assert rows['stt_modulate_modelled']['usd'] == pytest.approx(0.6)
    assert rows['stt_modulate_modelled']['in_all_in'] is False
    assert rows['stt_modulate_modelled']['basis_class'] == 'crosscheck'
    assert rows['stt_modulate_run_rate']['usd'] == pytest.approx(300 / 30)  # unchanged by the model
    assert rows['saas_anthropic_seats']['usd'] == 7000 and rows['saas_anthropic_seats']['in_all_in'] is False
    assert 'agent_tooling_claude_code' not in rows and 'stt_modulate_cash' not in rows
    assert rows['llm_openai']['usd'] == 80.0  # OpenAI end minus one day
    assert rows['llm_anthropic_api']['date'] == DAY  # Anthropic start


@pytest.mark.parametrize('vendor', ['anthropic', 'replicate', 'xai', 'openrouter', 'pinecone'])
def test_split_cash_never_enters_saas_or_all_in_with_retained_history(modules, tmp_path, vendor):
    baseline = replay(modules, tmp_path / 'baseline')
    raw = tmp_path / 'raw'
    shutil.copytree(FIXTURE, raw)
    cash_path = raw / 'mercury_vendor_spend_daily.json'
    cash = json.loads(cash_path.read_text())
    config = modules.assemble.load_map()
    charge = dict(
        date=DAY, vendor=vendor, category=config['vendors'][vendor]['category'], amount_usd='7000', transaction_count=1
    )
    cash['rows'].append(charge)
    write(cash_path, cash)
    out = tmp_path / 'out'

    def totals(artifact):
        rows = [r for r in artifact['rows'] if r['date'] == DAY]
        return (
            sum(r['usd'] for r in rows if r['line'].startswith('saas_') and r['line'] != 'saas_anthropic_seats'),
            sum(r['usd'] for r in rows if r['in_all_in']),
        )

    # Memo vendors leave all-in untouched; OpenRouter and Pinecone enter all-in only
    # through their own usage lines (30-day run rate; invoice / days), never via SaaS.
    own = {'openrouter': ('openrouter_run_rate', 7000 / 30), 'pinecone': ('pinecone', 7000 / 31)}
    offline = modules.assemble.assemble(raw, out, DAY, DAY, DAY)
    shift = own[vendor][1] if vendor in own else 0
    assert totals(offline) == pytest.approx((totals(baseline)[0], totals(baseline)[1] + shift))
    line = own[vendor][0] if vendor in own else 'saas_anthropic_seats' if vendor == 'anthropic' else vendor
    separate = next(r for r in offline['rows'] if r['date'] == DAY and r['line'] == line)
    if vendor in own:
        assert separate['usd'] == pytest.approx(shift) and separate['in_margin_basis'] is True
    else:
        assert separate['usd'] == 7000 and separate['in_all_in'] is False

    # Exercise the real loader path too: a prior annual charge must be filtered
    # before the retained-history rates are written and used for reassembly.
    history = [dict(charge, date='2025-11-04')]
    loaded = {}
    modules.assemble.load_mercury.load(
        raw,
        'run',
        't',
        lambda _: None,
        lambda name, rows, dates: loaded.update({name: rows}) or len(rows),
        lambda *a, **kw: json.dumps(history),
        derived=out,
    )
    rates = json.loads((out / 'mercury_run_rates.json').read_text())
    assert next(r['amount_usd'] for r in rates['saas'] if r['date'] == DAY) == '200.000000000'
    modules.loader.load_spend_daily(raw, out, 'run', 't', lambda _: None, lambda *a, **kw: 0)
    assert totals(json.loads((out / 'spend_daily.json').read_text())) == pytest.approx(
        (totals(baseline)[0], totals(baseline)[1] + shift)
    )
    if vendor in {'anthropic', 'replicate', 'pinecone'}:
        assert float(next(r['amount_usd'] for r in loaded['mercury_saas_daily'] if r['date'] == DAY)) > 200.0


@pytest.mark.parametrize('kind,line', [('saas', 'saas_product_runtime'), ('infra', 'infra_non_gcp')])
def test_incomplete_mercury_rate_with_full_coverage_never_publishes(modules, tmp_path, kind, line):
    replay(modules, tmp_path)
    rates = {
        name: [
            dict(
                date=DAY,
                amount_usd='800',
                product_runtime='76',
                engineering_tooling='3',
                coding_plans='1',
                coverage_days=30,
                annual_history_complete=True,
                inputs_complete=name != kind,
            )
        ]
        for name in ('saas', 'infra')
    }
    write(tmp_path / 'mercury_run_rates.json', rates)
    written = []
    modules.loader.load_spend_daily(
        FIXTURE,
        tmp_path,
        'run',
        't',
        lambda _: None,
        lambda name, rows, dates, **kw: written.extend(rows) or len(rows),
    )
    assert not any(r.get('line') == line for r in written)
    if kind == 'saas':
        assert next(r['usd'] for r in written if r.get('line') == 'infra_non_gcp') == 800
    else:
        saas = [
            r['usd'] for r in written if r.get('line', '').startswith('saas_') and r['line'] != 'saas_anthropic_seats'
        ]
        assert sum(saas) == pytest.approx(800)


def test_source_scoped_replacement_is_idempotent_and_preserves_live_writer(modules, tmp_path):
    artifact = replay(modules, tmp_path)
    live = dict(date=DAY, source='meter_live', line='llm_openai', status='provisional', usd=9)
    state = [live.copy()]
    calls = []

    def replace(name, rows, dates, extra_delete='', after_insert='', related=None):
        if name != 'spend_daily':
            return len(rows)
        source = re.fullmatch(" AND source = '([a-z_]+)'", extra_delete).group(1)
        assert source != 'meter_live'
        if source == 'billing_export':
            assert related[0] == 'spend_daily_gcp_sku' and related[2] == dates
            assert len(related[1]) == 7
        else:
            assert related is None
        assert all(r['source'] == source for r in rows)
        assert "status = 'provisional' AND date < DATE('2026-11-04')" in after_insert
        assert 'UPDATE' not in after_insert  # no cash/model preference in basis 2026-11-28.1
        state[:] = [r for r in state if not (r['date'] in dates and r['source'] == source)] + rows
        calls.append((source, dates))
        return len(rows)

    for _ in range(2):
        result = modules.loader.load_spend_daily(
            FIXTURE, tmp_path, 'run1', '2026-11-06T12:00:00Z', lambda _: None, replace
        )
        assert result['spend_daily'] == len(artifact['rows'])
        assert len(state) == len(artifact['rows']) + 1
        assert live in state
    assert ('mercury', artifact['scopes']['mercury']) in calls
    # Only days with 30 posted days behind them in the snapshot are priced and replaced.
    assert artifact['scopes']['mercury'] == [DAY]
    # Successful missing model series still deletes an older stale model row.
    assert ('prometheus', [DAY]) in calls
    artifact['scopes']['meter_live'] = [DAY]
    write(tmp_path / 'spend_daily.json', artifact)
    with pytest.raises(ValueError, match='own spend sources'):
        modules.loader.load_spend_daily(FIXTURE, tmp_path, 'run', 't', lambda _: None, replace)


@pytest.mark.parametrize('failure', ['create', 'load', 'dml'])
@pytest.mark.parametrize('trial', [False, True])
def test_stage_cleanup_uses_real_stub_flags_and_preserves_primary_failure(
    modules, monkeypatch, tmp_path, capsys, trial, failure
):
    loader, stub = modules.loader, load('bq_stub')
    monkeypatch.setattr(loader, 'AUTH_MODE', 'cloudrun')
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', loader.PROJECT)
    deleted = []

    def delete_table(ref, *, not_found_ok):
        assert not_found_ok
        deleted.append(ref)
        raise PermissionError('denied')

    monkeypatch.setattr(stub, 'client', lambda: SimpleNamespace(delete_table=delete_table))

    def run(cmd, **kwargs):
        assert cmd[-4:-1] == ['rm', '-f', '-t'] and kwargs['check']
        with pytest.raises(PermissionError):
            stub.cmd_rm(stub.parse_args(cmd[-3:]))
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(loader.subprocess, 'run', run)
    stages = []
    expected = 1 if trial else 2

    def bq(args, stdin=None):
        if args[0] == 'query' and stdin.startswith('CREATE TABLE'):
            if failure == 'create' and len(stages) == expected - 1:
                raise RuntimeError('primary failure')
            stages.append(stdin.split('`')[1])
        elif args[0] == 'load':
            assert args[3].replace(':', '.', 1) == stages[-1]
            if failure == 'load' and len(stages) == expected:
                raise RuntimeError('primary failure')
        else:
            assert failure == 'dml'
            raise RuntimeError('primary failure')

    monkeypatch.setattr(loader, 'bq', bq)
    with pytest.raises(RuntimeError, match='primary failure'):
        if trial:
            write(tmp_path / 'trial_conversion_daily.json', dict(status='ready', rows=[dict(date=DAY)]))
            loader.update_plan_revenue_trials(tmp_path, lambda _: None, bq)
        else:
            loader.load_replace(
                'spend_daily', [dict(date=DAY)], [DAY], related=('spend_daily_gcp_sku', [dict(date=DAY)], [DAY])
            )
    assert len(stages) == expected - (failure == 'create')
    assert sorted(deleted) == sorted(stages)
    assert capsys.readouterr().err.count('WARNING: FinOps stage cleanup failed') == len(stages)


def test_stub_load_appends_only_to_the_existing_expiring_stage(modules, monkeypatch, tmp_path):
    stub = load('bq_stub')
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'example')
    bigquery = SimpleNamespace(
        LoadJobConfig=SimpleNamespace,
        SourceFormat=SimpleNamespace(NEWLINE_DELIMITED_JSON='NEWLINE_DELIMITED_JSON'),
        CreateDisposition=SimpleNamespace(CREATE_NEVER='CREATE_NEVER'),
        WriteDisposition=SimpleNamespace(WRITE_APPEND='WRITE_APPEND'),
    )
    monkeypatch.setitem(sys.modules, 'google.cloud', SimpleNamespace(bigquery=bigquery))
    jobs = []

    def load_file(fh, ref, *, job_config, job_id_prefix):
        assert json.load(fh) == {'date': DAY}
        assert ref == 'example.omi_finops._stage_spend_daily_123456789abc'
        assert job_config.create_disposition == 'CREATE_NEVER'
        assert job_config.write_disposition == 'WRITE_APPEND'
        return SimpleNamespace(result=lambda: jobs.append(ref))

    monkeypatch.setattr(stub, 'client', lambda: SimpleNamespace(load_table_from_file=load_file))
    path = tmp_path / 'rows.json'
    write(path, dict(date=DAY))
    flags = ['--source_format=NEWLINE_DELIMITED_JSON', '--noautodetect']
    stub.cmd_load(stub.parse_args([*flags, 'example:omi_finops._stage_spend_daily_123456789abc', str(path)]))
    assert len(jobs) == 1
    with pytest.raises(SystemExit):
        stub.cmd_load(stub.parse_args([*flags, 'example:omi_finops.spend_daily', str(path)]))


def test_stub_rm_refuses_permanent_table_or_different_project(modules, monkeypatch):
    stub = load('bq_stub')
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'example')
    monkeypatch.setattr(stub, 'client', lambda: pytest.fail('unexpected delete'))
    for ref in ('example:omi_finops.spend_daily', 'other:omi_finops._stage_spend_daily_123456789abc'):
        with pytest.raises(SystemExit):
            stub.cmd_rm(stub.parse_args(['-f', '-t', ref]))


def test_load_replace_sql_scopes_deletion_and_cleans_provisionals_inside_transaction(modules, monkeypatch):
    queries = []
    monkeypatch.setattr(modules.loader, 'bq', lambda args, stdin=None: queries.append((args, stdin)) or '')
    monkeypatch.setattr(modules.loader.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=0))
    for rows in ([dict(date=DAY, line='llm_openai', source='openai_admin_api', status='measured', usd=2)], []):
        modules.loader.load_replace(
            'spend_daily',
            rows,
            [DAY],
            extra_delete=" AND source = 'openai_admin_api'",
            after_insert="DELETE FROM `based-hardware.omi_finops.spend_daily` WHERE status='provisional' AND date < DATE('2026-11-04');",
        )
        sql = queries[-1][1]
        assert sql.startswith('BEGIN TRANSACTION;') and sql.endswith('COMMIT TRANSACTION;')
        assert "WHERE date IN (DATE('2026-11-04')) AND source = 'openai_admin_api'" in sql
        assert sql.index("status='provisional'") < sql.index('COMMIT')
        assert 'meter_live' not in sql


def test_loader_uses_exact_mercury_rates_with_retained_annual_history(modules, tmp_path):
    replay(modules, tmp_path)
    rates = {
        'saas': [
            dict(
                date=DAY,
                amount_usd='800',
                product_runtime='76',
                engineering_tooling='3',
                coding_plans='1',
                coverage_days=30,
                annual_history_complete=True,
                inputs_complete=True,
            )
        ],
        'infra': [dict(date=DAY, amount_usd='4', coverage_days=30, annual_history_complete=True, inputs_complete=True)],
    }
    write(tmp_path / 'mercury_run_rates.json', rates)
    written = []
    modules.loader.load_spend_daily(
        FIXTURE, tmp_path, 'run', 't', lambda _: None, lambda name, rows, dates, **kw: written.extend(rows) or len(rows)
    )
    saas = [r['usd'] for r in written if r.get('line', '').startswith('saas_') and r['line'] != 'saas_anthropic_seats']
    assert sum(saas) == pytest.approx(800)
    assert next(r['usd'] for r in written if r.get('line') == 'saas_product_runtime') == 76
    assert next(r['usd'] for r in written if r.get('line') == 'infra_non_gcp') == 4


def test_backfill_bounds_and_warnings(modules, monkeypatch, capsys):
    entry = load('cloudrun_entry')
    today = dt.date(2026, 11, 8)
    dates = entry.dates_for_run(today, None, '', '2026-10-01')
    assert dates == [(dt.date(2026, 10, 1) + dt.timedelta(days=i)).isoformat() for i in range(37)]
    with pytest.raises(SystemExit, match='mutually exclusive'):
        entry.dates_for_run(today, None, DAY, '2026-10-01')
    with pytest.raises(SystemExit, match='exceeds'):
        entry.dates_for_run(today, None, '', '2026-09-01')
    with pytest.raises(SystemExit, match='not settled'):
        entry.dates_for_run(today, None, '', '2026-11-07')
    import subprocess

    monkeypatch.setattr(
        subprocess,
        'run',
        lambda *a, **k: SimpleNamespace(
            returncode=0,
            stdout='ok',
            stderr='WARNING: Modulate skipped\nWARNING: Stripe skipped\nWARNING: deepgram skipped\n',
        ),
    )
    assert entry.subprocess_run(DAY) == 0
    assert capsys.readouterr().err.count('WARNING:') == 3


@pytest.mark.parametrize('present', [set(), None, {'2026-09-30'}])
def test_backfill_lease_contention_is_incomplete_until_owner_finishes(modules, monkeypatch, capsys, present):
    entry = load('cloudrun_entry')
    monkeypatch.setattr(
        entry,
        'dt',
        SimpleNamespace(
            datetime=SimpleNamespace(now=lambda tz: dt.datetime(2026, 11, 8, tzinfo=tz)),
            date=dt.date,
            timedelta=dt.timedelta,
            timezone=dt.timezone,
        ),
    )
    # Outside the normal 14-day gap-fill window: a false success strands a hole.
    day = '2026-10-01'
    monkeypatch.setenv('FINOPS_BACKFILL_FROM', day)
    monkeypatch.delenv('FINOPS_DATE', raising=False)
    monkeypatch.setenv('FINOPS_AUTH', 'cloudrun')
    monkeypatch.setenv('FINOPS_RUN_ROOT', '/unused-test-root')
    monkeypatch.setattr(entry.cloudrun, 'assert_runtime_identity', lambda: 'test-writer')
    monkeypatch.setattr(entry, 'acquire_lease', lambda date: False)
    monkeypatch.setattr(entry, 'takeover_if_stale', lambda date: False)
    reads, runs, releases = [], [], []

    def discover(start, end):
        reads.append((start, end))
        return present

    monkeypatch.setattr(entry, 'load_present_days', discover)
    monkeypatch.setattr(entry, 'subprocess_run', lambda date: runs.append(date) or 0)
    monkeypatch.setattr(entry, 'release_lease', releases.append)
    assert entry.main() != 0
    assert reads == [(day, day)]
    assert not runs and not releases  # never execute or release another owner's lease
    assert 'retry required' in capsys.readouterr().err

    monkeypatch.setattr(entry, 'load_present_days', lambda start, end: {day})
    assert entry.run_one(day) == 0
    assert 'already completed' in capsys.readouterr().err
    assert not runs and not releases

    # Alternatively the owner fails/releases: the retry must really run the date.
    monkeypatch.setattr(entry, 'acquire_lease', lambda date: True)
    assert entry.run_one(day) == 0
    assert runs == [day]


def test_openai_429_retries_only_once_and_honours_retry_after(modules, monkeypatch):
    provider = load('pull_providers')
    sleeps, calls = [], []
    monkeypatch.setattr(provider.time, 'sleep', sleeps.append)

    def pull(cmd, env=None):
        calls.append(cmd)
        if len(calls) == 1:
            raise provider.ProviderPullError('rate limited', 429, '3')
        return {'data': [], 'has_more': False}

    monkeypatch.setattr(provider, 'run_json', pull)
    provider.openai_costs(DAY, '2026-11-05')
    assert len(calls) == 2 and sleeps == [3]
    assert provider.retry_delay('unparseable') == 20
    assert provider.retry_delay('NaN') == 20
    assert provider.retry_delay('Fri, 06 Nov 2026 00:00:00 GMT') >= 0
    calls.clear()

    def fail(cmd, env=None):
        calls.append(cmd)
        raise provider.ProviderPullError('rate limited', 429, None)

    monkeypatch.setattr(provider, 'run_json', fail)
    with pytest.raises(provider.ProviderPullError):
        provider.openai_costs(DAY, '2026-11-05')
    assert len(calls) == 2 and sleeps[-1] == 20
    calls.clear()
    monkeypatch.setattr(
        provider, 'run_json', lambda *a, **k: (_ for _ in ()).throw(provider.ProviderPullError('denied', 403))
    )
    with pytest.raises(provider.ProviderPullError):
        provider.openai_costs(DAY, '2026-11-05')


def test_publication_order_keeps_failed_spend_visible_to_gap_fill(modules, monkeypatch, tmp_path):
    loader = modules.loader
    order = []
    monkeypatch.setattr(loader, 'assert_writer_identity', lambda: 'test-writer')
    monkeypatch.setattr(loader, 'ensure_dataset', lambda: None)
    monkeypatch.setattr(loader, 'ensure_table', lambda _: None)
    names = ('unit_cost_daily', 'unit_cost_reconciliation', 'plan_revenue_daily', 'unit_cost_user_day')
    monkeypatch.setattr(loader, 'build_rows', lambda *a: ({name: [] for name in names}, [DAY]))
    monkeypatch.setattr(loader.load_mercury, 'load', lambda *a, **kw: {})
    for name in ('load_stripe_fees', 'load_vendor_balance', 'load_modulate_modelled'):
        monkeypatch.setattr(loader, name, lambda *a, **kw: {})
    monkeypatch.setattr(loader, 'load_spend_daily', lambda *a, **kw: order.append('spend') or {})
    monkeypatch.setattr(loader, 'load_replace', lambda name, *a, **kw: order.append(name) or 0)
    import sys

    monkeypatch.setattr(
        sys, 'argv', ['load_bigquery.py', '--raw', str(tmp_path), '--derived', str(tmp_path), '--run-id', 'r']
    )
    loader.main()
    assert order[0] == 'spend' and order[-1] == 'unit_cost_daily'


def test_book_only_load_writes_only_that_dates_plan_book(modules, monkeypatch, tmp_path):
    loader = modules.loader
    loaded = []
    monkeypatch.setattr(loader, 'assert_writer_identity', lambda: 'test-writer')
    monkeypatch.setattr(loader, 'ensure_dataset', lambda: None)
    monkeypatch.setattr(loader, 'ensure_table', lambda _: None)
    monkeypatch.setattr(loader, 'build_rows', lambda *a: pytest.fail('book-only must not build unit-cost rows'))
    monkeypatch.setattr(loader, 'load_spend_daily', lambda *a, **kw: pytest.fail('book-only wrote spend'))
    monkeypatch.setattr(
        loader, 'load_plan_revenue', lambda rows, dates, snap, *a: loaded.append((rows, dates, snap)) or len(rows)
    )
    book = {'plan': 'unlimited_v2', 'paying_subs': 3, 'trialing_subs': 1, 'mrr_usd': 90.0, 'arpu_usd': 30.0}
    write(
        tmp_path / 'stripe_plan_mrr.json',
        {'by_plan': [book, dict(book, plan='unmapped:price_x')], 'snapshot_date': '2026-12-18'},
    )
    import sys

    argv = ['load_bigquery.py', '--raw', str(tmp_path), '--run-id', 'book-only_r', '--book-only', DAY]
    monkeypatch.setattr(sys, 'argv', argv)
    loader.main()
    [(rows, dates, snap)] = loaded
    assert dates == [DAY]
    assert [(r['date'], r['plan'], r['mrr_usd'], r['run_id']) for r in rows] == [
        ('2026-12-18', 'unlimited_v2', 90.0, 'book-only_r')
    ]
    assert rows[0]['snapshot_date'] == '2026-12-18'


def test_spend_only_load_writes_no_unit_cost_drivers_or_mrr_rows(modules, monkeypatch, tmp_path):
    loader = modules.loader
    order = []
    monkeypatch.setattr(loader, 'assert_writer_identity', lambda: 'test-writer')
    monkeypatch.setattr(loader, 'ensure_dataset', lambda: None)
    monkeypatch.setattr(loader, 'ensure_table', lambda _: None)
    monkeypatch.setattr(loader, 'build_rows', lambda *a: pytest.fail('spend-only must not build unit-cost rows'))
    monkeypatch.setattr(loader.load_mercury, 'load', lambda *a, **kw: order.append('mercury') or {})
    monkeypatch.setattr(loader, 'load_vendor_balance', lambda *a, **kw: pytest.fail('no vendor balance'))
    for name in ('load_stripe_fees', 'load_modulate_modelled'):
        monkeypatch.setattr(loader, name, lambda *a, n=name, **kw: order.append(n) or {})
    monkeypatch.setattr(loader, 'load_spend_daily', lambda *a, **kw: order.append('spend') or {})
    monkeypatch.setattr(
        loader, 'refresh_settled_plan_allocations', lambda *a, **kw: order.append('plan_allocations') or {}
    )
    monkeypatch.setattr(loader, 'load_replace', lambda name, *a, **kw: pytest.fail('wrote %s' % name))
    write(tmp_path / 'spend_daily.json', {'modelled_window': [DAY], 'rows': []})
    import sys

    argv = ['load_bigquery.py', '--raw', str(tmp_path), '--derived', str(tmp_path), '--run-id', 'r', '--spend-only']
    monkeypatch.setattr(sys, 'argv', argv)
    loader.main()
    assert order == ['mercury', 'load_stripe_fees', 'load_modulate_modelled', 'spend', 'plan_allocations']


def _replacing_spend(order, dates):
    def load(*a, replaced=None, **kw):
        order.append('spend')
        replaced.update(dates)
        return {}

    return load


def test_daily_run_repins_plan_allocations_for_restated_spend_dates(modules, monkeypatch, tmp_path):
    loader = modules.loader
    order, refreshed = [], []
    monkeypatch.setattr(loader, 'assert_writer_identity', lambda: 'test-writer')
    monkeypatch.setattr(loader, 'ensure_dataset', lambda: None)
    monkeypatch.setattr(loader, 'ensure_table', lambda _: None)
    names = ('unit_cost_daily', 'unit_cost_reconciliation', 'plan_revenue_daily', 'unit_cost_user_day')
    monkeypatch.setattr(loader, 'build_rows', lambda *a: ({name: [] for name in names}, [DAY]))
    monkeypatch.setattr(loader.load_mercury, 'load', lambda *a, **kw: {})
    for name in ('load_stripe_fees', 'load_vendor_balance', 'load_modulate_modelled'):
        monkeypatch.setattr(loader, name, lambda *a, **kw: {})
    monkeypatch.setattr(loader, 'load_spend_daily', _replacing_spend(order, ['2026-10-20', DAY]))
    monkeypatch.setattr(loader, 'preserve_existing_plan_trials', lambda rows, *a: rows)
    monkeypatch.setattr(
        loader,
        'refresh_settled_plan_allocations',
        lambda dates, *a: order.append('plan_allocations') or refreshed.append(dates) or {},
    )
    monkeypatch.setattr(loader, 'load_replace', lambda name, *a, **kw: order.append(name) or 0)
    import sys

    monkeypatch.setattr(
        sys, 'argv', ['load_bigquery.py', '--raw', str(tmp_path), '--derived', str(tmp_path), '--run-id', 'r']
    )
    loader.main()
    # The run allocates its own date; the restated Mercury-window date is re-pinned after it.
    assert refreshed == [['2026-10-20']]
    assert order[-2:] == ['unit_cost_daily', 'plan_allocations']


def test_spend_only_repins_every_replaced_spend_date(modules, monkeypatch, tmp_path):
    loader = modules.loader
    order, refreshed = [], []
    monkeypatch.setattr(loader, 'assert_writer_identity', lambda: 'test-writer')
    monkeypatch.setattr(loader, 'ensure_dataset', lambda: None)
    monkeypatch.setattr(loader, 'ensure_table', lambda _: None)
    monkeypatch.setattr(loader.load_mercury, 'load', lambda *a, **kw: {})
    for name in ('load_stripe_fees', 'load_modulate_modelled', 'update_plan_revenue_trials'):
        monkeypatch.setattr(loader, name, lambda *a, **kw: {})
    monkeypatch.setattr(loader, 'load_spend_daily', _replacing_spend(order, ['2026-10-20']))
    monkeypatch.setattr(loader, 'refresh_settled_plan_allocations', lambda dates, *a: refreshed.append(dates) or {})
    write(tmp_path / 'spend_daily.json', {'modelled_window': [DAY], 'rows': []})
    import sys

    argv = ['load_bigquery.py', '--raw', str(tmp_path), '--derived', str(tmp_path), '--run-id', 'r', '--spend-only']
    monkeypatch.setattr(sys, 'argv', argv)
    loader.main()
    assert refreshed == [['2026-10-20', DAY]]


def test_load_spend_daily_reports_each_replaced_date(modules, tmp_path):
    replay(modules, tmp_path)
    replaced = set()
    modules.loader.load_spend_daily(
        FIXTURE, tmp_path, 'run', 't', lambda _: None, lambda *a, **kw: 0, replaced=replaced
    )
    artifact = json.loads((tmp_path / 'spend_daily.json').read_text())
    assert replaced and replaced == {day for dates in artifact['scopes'].values() for day in dates}


def test_margin_daily_gaps_dates_holding_pre_option_a_saas_cost_rows(modules):
    loader = modules.loader
    ddl = loader.MARGIN_DAILY_VIEW.format(
        p=loader.PROJECT,
        ds=loader.DATASET,
        v=loader.MARGIN_BASIS_VERSION,
        dpm=loader.MARGIN_DAYS_PER_MONTH,
        switch=loader.PROFIT_BASIS_SWITCH,
        new_basis=loader.PROFIT_BASIS_VERSION,
    )
    guard = (
        "COUNTIF(STARTS_WITH(line, 'saas_')"
        " AND line NOT IN ('saas_product_runtime', 'saas_posthog')"
        " AND (in_all_in OR in_margin_basis)) = 0"
    )
    # current_basis and every summed total, including real prod COGS, carry the guard,
    # so usable, the settled plan allocations and the TV wall all gap such a date.
    # Redis and PostHog are exempt: they are real prod COGS on both flag generations.
    assert ddl.count(guard) == 6
    assert ("%s) AS current_basis" % guard) in ddl
    assert "{cur}" not in ddl


def test_margin_daily_view_is_replaced_after_every_spend_load(modules, monkeypatch, tmp_path):
    loader = modules.loader
    queries = []
    monkeypatch.setattr(loader, '_view_query', lambda ref: None)
    monkeypatch.setattr(loader, 'bq', lambda args, stdin=None: queries.append(stdin) or '')
    loader.ensure_table('margin_daily')
    sql = queries[0]
    assert sql.lstrip().startswith('CREATE OR REPLACE VIEW `based-hardware.omi_finops.margin_daily`')
    assert "basis_version = '2026-11-28.1'" in sql and '/ 30.44' in sql
    assert "SUM(IF(basis_class = 'memo', usd, 0)), NULL) AS memo_usd" in sql  # a cross-check is never cost
    assert 'SUM(IF(in_margin_basis, usd, 0)), NULL) AS variable_usd' in sql
    assert 'PARTITION BY date, source ORDER BY computed_at DESC, run_id DESC' in sql
    assert 'IF(usable_7d = 7' in sql
    replay(modules, tmp_path)
    ensured = []
    modules.loader.load_spend_daily(FIXTURE, tmp_path, 'run', 't', ensured.append, lambda *a, **kw: 0)
    assert ensured[-1] == 'margin_daily'


def test_margin_daily_view_is_kept_when_its_definition_is_unchanged(modules, monkeypatch):
    loader = modules.loader
    ddl = loader.MARGIN_DAILY_VIEW.format(
        p=loader.PROJECT,
        ds=loader.DATASET,
        v=loader.MARGIN_BASIS_VERSION,
        dpm=loader.MARGIN_DAYS_PER_MONTH,
        switch=loader.PROFIT_BASIS_SWITCH,
        new_basis=loader.PROFIT_BASIS_VERSION,
    )
    stored = ddl.split('\nAS\n', 1)[1].strip()  # BigQuery stores the body without the DDL wrapper
    queries = []
    monkeypatch.setattr(loader, 'bq', lambda args, stdin=None: queries.append(stdin) or '')
    seen = []
    monkeypatch.setattr(loader, '_view_query', lambda ref: seen.append(ref) or stored)
    loader.ensure_table('margin_daily')
    assert seen == ['based-hardware:omi_finops.margin_daily'] and queries == []  # grants on the view survive
    monkeypatch.setattr(loader, '_view_query', lambda ref: stored.replace('2026-11-28.1', '2026-11-06.1'))
    loader.ensure_table('margin_daily')
    assert len(queries) == 1 and queries[0].lstrip().startswith('CREATE OR REPLACE VIEW')


def test_view_query_reads_the_stored_sql_and_tolerates_absence(modules, monkeypatch):
    loader = modules.loader
    import subprocess

    def run(cmd, **kw):
        assert cmd[-3:] == ['show', '--format=json', 'p:d.v']
        return subprocess.CompletedProcess(cmd, 0, stdout='{"view": {"query": "SELECT 1"}}', stderr='')

    monkeypatch.setattr(loader.subprocess, 'run', run)
    assert loader._view_query('p:d.v') == 'SELECT 1'
    monkeypatch.setattr(
        loader.subprocess, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 2, stdout='', stderr='Not found')
    )
    assert loader._view_query('p:d.v') is None


def test_spend_backfill_window_and_cli(modules, monkeypatch):
    entry = load('cloudrun_entry')
    today = dt.date(2026, 11, 28)
    assert entry.spend_window(today, '2026-10-01') == ('2026-10-01', '2026-11-26')
    with pytest.raises(SystemExit, match='not settled'):
        entry.spend_window(today, '2026-11-27')
    import subprocess

    seen = []
    monkeypatch.setattr(
        subprocess, 'run', lambda argv, **k: seen.append(argv) or SimpleNamespace(returncode=0, stdout='', stderr='')
    )
    assert entry.subprocess_run('2026-11-26', backfill_from='2026-10-01', spend_only=True) == 0
    assert seen[0][2:] == ['--date', '2026-11-26', '--load', '--backfill-from', '2026-10-01', '--spend-only']
    runner = load('run_unit_cost')
    # No Firestore: `stt` (pull_hourly_usage.py, a collection-group scan) is skipped too.
    assert {'ledger', 'users', 'stt', 'balance', 'posthog'} == runner.SPEND_ONLY_SKIP
    with pytest.raises(SystemExit, match='exceeds 60'):
        entry.spend_window(today, '2026-09-27')


def test_gap_fill_trusts_only_same_run_or_spend_only_billing(modules, monkeypatch):
    entry = load('cloudrun_entry')
    import inspect

    sql = inspect.getsource(entry.load_present_days)
    assert "spend.run_id = unit.run_id OR STARTS_WITH(spend.run_id, 'spend-only_')" in sql
    assert 'computed_at >=' not in sql  # a partial repair must never read as complete


def test_spend_backfill_releases_its_lease_even_when_the_run_raises(modules, monkeypatch):
    entry = load('cloudrun_entry')
    released = []
    monkeypatch.setattr(entry, 'acquire_lease', lambda key: 123)
    monkeypatch.setattr(entry, 'release_lease', lambda key, generation: released.append((key, generation)))

    def boom(*a, **k):
        raise TimeoutError('child timeout')

    monkeypatch.setattr(entry, 'subprocess_run', boom)
    with pytest.raises(TimeoutError):
        entry.run_spend_backfill('2026-10-01', '2026-11-26')
    assert released == [(entry.SPEND_BACKFILL_LEASE, 123)]


def test_retry_after_survives_provider_subprocess_boundary(modules, monkeypatch):
    provider = load('pull_providers')
    sleeps = []
    results = [
        SimpleNamespace(returncode=1, stdout='', stderr=json.dumps({'status': 429, 'retry_after': '7'})),
        SimpleNamespace(returncode=0, stdout=json.dumps({'data': [], 'has_more': False}), stderr=''),
    ]
    monkeypatch.setattr(provider.subprocess, 'run', lambda *a, **kw: results.pop(0))
    monkeypatch.setattr(provider.time, 'sleep', sleeps.append)
    provider.openai_costs(DAY, '2026-11-05')
    assert sleeps == [7] and not results


def test_new_spend_table_has_partition_cluster_and_informational_key(modules, monkeypatch):
    loader = modules.loader
    queries = []
    monkeypatch.setattr(loader.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=1))
    monkeypatch.setattr(loader, 'bq', lambda args, stdin=None: queries.append(stdin))
    loader.ensure_table('spend_daily')
    sql = queries[0]
    assert 'date DATE NOT NULL' in sql and 'source STRING NOT NULL' in sql
    assert 'PRIMARY KEY (date, line, source, status) NOT ENFORCED' in sql
    assert 'PARTITION BY date CLUSTER BY line, source' in sql


def test_optional_warning_survives_pull_log_layer(modules, monkeypatch, tmp_path, capsys):
    runner = load('run_unit_cost')

    def child(*a, **kw):
        kw['stdout'].write('WARNING: Modulate modelled STT line skipped: prometheus_series_missing\n')
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(runner.subprocess, 'run', child)
    assert runner.sh(['synthetic_optional.py'], tmp_path / 'pull.log', 'modulate', required=False)
    assert 'WARNING: Modulate' in capsys.readouterr().err


def test_billing_and_sku_detail_commit_in_the_same_transaction(modules, monkeypatch):
    loader = modules.loader
    calls = []
    monkeypatch.setattr(loader, 'bq', lambda args, stdin=None: calls.append((args, stdin)) or '')
    monkeypatch.setattr(loader.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=0))
    ledger = [dict(date=DAY, line='gcp:compute_engine', source='billing_export', status='billed', usd=5)]
    detail = [dict(date=DAY, project_class='prod', service='Compute Engine', sku='CPU', usd_net=5)]
    loader.load_replace(
        'spend_daily',
        ledger,
        [DAY],
        extra_delete=" AND source = 'billing_export'",
        related=('spend_daily_gcp_sku', detail, [DAY]),
    )
    assert [call[0][0] for call in calls] == ['query', 'load', 'query', 'load', 'query']
    for create, load_call in (calls[:2], calls[2:4]):
        args = load_call[0]
        assert args[1:3] == ['--source_format=NEWLINE_DELIMITED_JSON', '--noautodetect']
        stage = args[3].replace(':', '.', 1)
        assert stage.startswith('based-hardware.omi_finops._stage_spend_daily_')
        assert create[1].startswith(f'CREATE TABLE `{stage}` (`date` DATE, ')
        assert 'expiration_timestamp = TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR)' in create[1]
        assert f'FROM `{stage}`' in calls[-1][1]
    sql = calls[-1][1]
    assert sql.count('BEGIN TRANSACTION') == sql.count('COMMIT TRANSACTION') == 1
    assert 'INSERT INTO `based-hardware.omi_finops.spend_daily`' in sql
    assert 'INSERT INTO `based-hardware.omi_finops.spend_daily_gcp_sku`' in sql


@pytest.mark.parametrize('unknown', [None, 'artifact', 'row'])
def test_modulate_loader_accepts_breakdown_and_rejects_unknown_keys(modules, tmp_path, unknown):
    modulate = load('pull_modulate_modelled')
    prices = modulate.rest_prices()
    live_price = modulate.price_from_card(json.loads(modulate.RATE_CARD.read_text()))
    from decimal import Decimal

    artifact = dict(
        status='ready',
        method='modelled',
        **live_price,
        **prices,
        rows=modulate.modelled_rows({}, live_price, {DAY: {'stt': Decimal(7200), 'lid': Decimal(3600)}}, prices),
    )
    if unknown == 'artifact':
        artifact['unexpected'] = 1
    elif unknown == 'row':
        artifact['rows'][0]['unexpected'] = 1
    write(tmp_path / modulate.ARTIFACT, artifact)
    ensured, writes = [], []

    def replace(name, rows, dates):
        writes.append((name, rows, dates))
        return len(rows)

    if unknown:
        with pytest.raises(SystemExit, match='invalid Modulate modelled'):
            modules.loader.load_modulate_modelled(tmp_path, 'run', 't', ensured.append, replace)
        assert not ensured and not writes
        return
    assert modules.loader.load_modulate_modelled(tmp_path, 'run', 't', ensured.append, replace) == {
        'stt_modulate_modelled_daily': 1,
    }
    assert ensured == ['stt_modulate_modelled_daily']
    name, rows, dates = writes[0]
    assert dates == [DAY]
    assert rows[0]['live_seconds'] == '0.000000000'
    assert rows[0]['rest_stt_seconds'] == '7200.000000000'
    assert rows[0]['lid_seconds'] == '3600.000000000'
    assert rows[0]['rest_price_usd_per_hour'] == '0.030000000'
    assert rows[0]['lid_price_usd_per_hour'] == '0.010000000'
    assert rows[0]['usd'] == '0.070000000'
    schema = dict(modules.loader.SCHEMAS[name])
    assert all(schema[key] == 'FLOAT64' for key in ('live_seconds', 'rest_stt_seconds', 'lid_seconds'))
    assert all(schema[key] == 'NUMERIC' for key in ('rest_price_usd_per_hour', 'lid_price_usd_per_hour'))


def test_spend_only_gcp_pull_skips_allocation_scans_and_scales_its_byte_cap(modules, monkeypatch):
    gcp = load('pull_gcp')
    monkeypatch.setattr(gcp, 'SPEND_ONLY', True)
    monkeypatch.setattr(gcp.subprocess, 'run', lambda *a, **k: pytest.fail('allocation scan ran'))
    for label in ('components', 'resource_top', 'recon'):
        assert gcp.bq('SELECT 1', pathlib.Path('/unused'), label) == {'skipped': True}
    monkeypatch.setattr(gcp, 'WINDOW_DAYS', 1)
    assert gcp.max_bytes() == gcp.MAX_BYTES
    monkeypatch.setattr(gcp, 'WINDOW_DAYS', 57)
    assert gcp.max_bytes() == 62 * 64 * 1024 * 1024 > gcp.MAX_BYTES


def test_mercury_head_days_are_neither_written_nor_replaced(modules, tmp_path):
    raw = tmp_path / 'raw'
    shutil.copytree(FIXTURE, raw)
    cash = json.loads((raw / 'mercury_vendor_spend_daily.json').read_text())
    # A Pinecone invoice on the window's first day still prices the covered month.
    cash['rows'].append(
        dict(date='2026-10-06', vendor='pinecone', category='saas', amount_usd='930', transaction_count=1)
    )
    write(raw / 'mercury_vendor_spend_daily.json', cash)
    artifact = modules.assemble.assemble(raw, tmp_path / 'out', '2026-10-06', DAY, DAY)
    mercury = [r for r in artifact['rows'] if r['source'] == 'mercury']
    assert {r['date'] for r in mercury} == {DAY} == set(artifact['scopes']['mercury'])
    pinecone = next(r for r in artifact['rows'] if r['line'] == 'pinecone')
    assert pinecone['source'] == 'pinecone' and pinecone['date'] == DAY
    assert pinecone['usd'] == pytest.approx(930 / 30) and 'interim' in pinecone['note']


def test_rate_card_is_retired_on_every_mercury_priced_date(modules, tmp_path):
    artifact = replay(modules, tmp_path)
    assert set(artifact['scopes']['mercury']) <= set(artifact['scopes']['rate_card'])


def test_posthog_is_added_once_and_never_shifts_other_vendors(modules, tmp_path):
    raw = tmp_path / 'raw'
    shutil.copytree(FIXTURE, raw)
    baseline = {r['line']: r['usd'] for r in replay(modules, tmp_path / 'b')['rows'] if r['date'] == DAY}
    cash = json.loads((raw / 'mercury_vendor_spend_daily.json').read_text())
    cash['rows'].append(
        dict(date='2026-10-20', vendor='posthog', category='saas', amount_usd='1200', transaction_count=1)
    )
    write(raw / 'mercury_vendor_spend_daily.json', cash)
    rows = {
        r['line']: r['usd']
        for r in modules.assemble.assemble(raw, tmp_path / 'o', DAY, DAY, DAY)['rows']
        if r['date'] == DAY
    }
    assert rows['saas_posthog'] == pytest.approx(1200 / 30.4375)
    for line in ('saas_product_runtime', 'saas_engineering_tooling', 'saas_company_overhead'):
        assert rows[line] == pytest.approx(baseline[line])


def test_saas_split_is_unavailable_when_the_one_time_list_exceeds_the_run_rate(modules):
    basis = json.loads(modules.assemble.basis_path().read_text())
    rate = dict(date=DAY, amount_usd=0, product_runtime=0, engineering_tooling=0, coding_plans=0)
    assert (
        modules.assemble.saas_split(basis['adjustments']['saas_classes'], rate, 5.0, modules.assemble.load_map())
        is None
    )


def test_margin_daily_never_sums_a_mixed_basis_day_and_needs_the_stripe_split(modules, monkeypatch):
    queries = []
    monkeypatch.setattr(modules.loader, '_view_query', lambda ref: None)
    monkeypatch.setattr(modules.loader, 'bq', lambda args, stdin=None: queries.append(stdin) or '')
    modules.loader.ensure_table('margin_daily')
    sql = queries[0]
    current = (
        "(LOGICAL_AND(basis_version = '2026-11-28.1')"
        " AND COUNTIF(STARTS_WITH(line, 'saas_')"
        " AND line NOT IN ('saas_product_runtime', 'saas_posthog')"
        " AND (in_all_in OR in_margin_basis)) = 0)"
    )
    assert "IF(%s, SUM(IF(in_margin_basis, usd, 0)), NULL)" % current in sql
    assert "cost.complete AND (cost.date < DATE '2026-12-01' OR revenue.mrr_usd IS NOT NULL) AS complete" in sql
    # Bare names in HAVING would nest the MAX aliases inside COUNTIF in BigQuery.
    assert (
        "HAVING date < DATE '2026-12-01' OR COUNTIF(plans.trial_credit_usd_day IS NULL "
        "OR plans.trial_credit_organic_delta_usd_day IS NULL OR plans.prepaid_revenue_usd_day IS NULL) = 0"
    ) in " ".join(sql.split())
    assert "COUNTIF(source = 'mercury') > 0" in sql
    assert "COUNTIF(line = 'stripe_fees_subscription') > 0 AS complete" in sql
    assert "SUM(IF(in_all_in, usd, 0))" in sql
    assert "SUM(IF(in_all_in AND NOT in_margin_basis AND NOT STARTS_WITH(line, 'saas_'), usd, 0))" in sql
    assert "AS fixed_cloud_usd" in sql
    assert "AS fixed_cloud_usd_7d" in sql
    assert "AS trial_adjusted_variable_margin_pct" in sql
    assert "AS trial_adjusted_variable_margin_pct_7d" in sql
    assert (
        "SUM(IF(in_all_in OR line IN ('saas_product_runtime', 'saas_posthog'), usd, 0)), NULL) AS real_prod_cogs_usd"
        in sql
    )


def test_spend_only_summary_prints_the_loaded_rows_and_keeps_crosschecks_out_of_memo(
    modules, monkeypatch, tmp_path, capsys
):
    runner = load('run_unit_cost')
    import subprocess
    import sys
    import types

    def row(line, usd, cls, all_in, variable):
        return dict(date='2026-11-26', line=line, usd=usd, basis_class=cls, in_all_in=all_in, in_margin_basis=variable)

    first = [
        row('saas_product_runtime', 40.0, 'fixed', True, False),
        row('stt_modulate_modelled', 35.0, 'crosscheck', False, False),
    ]
    repriced = [
        row('saas_product_runtime', 30.0, 'fixed', True, False),
        row('saas_one_time', 5.0, 'memo', False, False),
    ]
    calls = []

    def assemble(raw, derived, start, end, frontier, mercury_rates=None):
        calls.append(mercury_rates)
        rows = repriced if mercury_rates else first
        return {'rows': rows, 'modelled_window': ['2026-11-26'], 'frontier': '2026-11-26'}

    fake = types.ModuleType('assemble_spend_daily')
    fake.assemble = assemble
    fake.read = lambda derived, name: {'saas': 1} if name == 'mercury_run_rates.json' else None
    monkeypatch.setitem(sys.modules, 'assemble_spend_daily', fake)
    monkeypatch.setattr(
        runner.subprocess,
        'run',
        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout='{"spend_daily": 2}', stderr=''),
    )
    a = SimpleNamespace(load=True)
    runner.spend_only(a, tmp_path, tmp_path, tmp_path, 'spend-only_x', '2026-11-26', '2026-11-26', '2026-11-26', 0.0)
    out = capsys.readouterr().out
    assert calls == [None, {'saas': 1}]  # the summary is re-priced exactly as the loader re-prices
    assert 'all-in $30.00' in out and 'memo $5.00' in out


def test_spend_only_cli_refuses_a_window_its_pulls_cannot_price(modules, monkeypatch, tmp_path):
    runner = load('run_unit_cost')
    import sys

    argv = ['run_unit_cost.py', '--spend-only', '--backfill-from', '2026-08-01', '--date', '2026-11-26']
    argv += ['--run-dir', str(tmp_path), '--allow-unsettled']
    monkeypatch.setattr(sys, 'argv', argv)
    monkeypatch.setattr(runner, 'sh', lambda *a, **k: pytest.fail('pulled before the window check'))
    with pytest.raises(SystemExit, match='at most 60 days'):
        runner.main()
    entry = load('cloudrun_entry')
    assert entry.SPEND_BACKFILL_CAP == runner.SPEND_ONLY_MAX_DAYS


@pytest.mark.parametrize('spend_only', [False, True])
def test_only_spend_only_stripe_pull_credits_trials_the_book_counts_as_paying(
    modules, monkeypatch, tmp_path, spend_only
):
    """Astra FinOps audit F1/F2: a spend-only backfill never rewrites mrr_usd, so its trial rebuild
    must not drop subscriptions that converted after the day; a full run must, or it double-counts."""
    runner = load('run_unit_cost')
    import sys

    argv = ['run_unit_cost.py', '--date', '2026-11-26', '--run-dir', str(tmp_path), '--allow-unsettled']
    argv += ['--skip', 'gcp,ledger,users,stt,prom,modulate,providers,mercury']
    if spend_only:
        argv.append('--spend-only')
    monkeypatch.setattr(sys, 'argv', argv)
    stripe = []

    class Stop(Exception):
        pass

    def sh(cmd, log, label, required=True):
        if label == 'stripe':
            stripe.append(cmd)
            raise Stop

    monkeypatch.setattr(runner, 'sh', sh)
    with pytest.raises(Stop):
        runner.main()
    assert ('--no-exclude-paying-book' in stripe[0]) is spend_only


def test_settled_plan_allocation_uses_drivers_and_signed_cents():
    allocator = load('settled_plan_costs')
    components = set(allocator.DRIVERS.values()) - {'revenue'} | {'variable_total'}
    rows = [
        dict(segment=plan, component=component, users=2, usd=(5 if component == 'llm_openai_measured' else 0))
        for plan in ('basic', 'plus')
        for component in components
    ]
    pools = [
        dict(line='llm_openai', usd='0.05', in_margin_basis=True, in_all_in=True),
        dict(line='stripe_fees_subscription', usd='-0.03', in_margin_basis=True, in_all_in=True),
        dict(line='stt_soniox', usd='3.00', in_margin_basis=True, in_all_in=True),
        dict(line='saas_product_runtime', usd='2.00', in_margin_basis=False, in_all_in=True),
    ]
    settlement = dict(
        day=DAY,
        basis_version='2026-11-28.1',
        revision='first',
        variable_cents=302,
        all_in_cents=502,
        pools=pools,
        book=[dict(plan='basic', mrr_usd='0'), dict(plan='plus', mrr_usd='1000')],
    )
    result = allocator.allocate(rows, settlement, 'run', 'now')
    amounts = {(r['segment'], r['component']): r['usd'] for r in result}
    assert amounts == {
        ('basic', allocator.VARIABLE_COMPONENT): 0.03,
        ('basic', allocator.ALL_IN_COMPONENT): 1.03,
        ('plus', allocator.VARIABLE_COMPONENT): -0.01,
        ('plus', allocator.ALL_IN_COMPONENT): 0.99,
        ('unattributed', allocator.VARIABLE_COMPONENT): 3.00,
        ('unattributed', allocator.ALL_IN_COMPONENT): 3.00,
    }
    assert {r['settlement_revision'] for r in result} == {'first'}
    with pytest.raises(ValueError, match='incomplete settled plan driver'):
        allocator.allocate(rows[1:], settlement, 'run', 'now')
    revised = allocator.allocate(rows, {**settlement, 'revision': 'second'}, 'run', 'now')
    assert {r['settlement_revision'] for r in revised} == {'second'}
    assert {(r['segment'], r['component']): r['usd'] for r in revised} == amounts


def test_settled_plan_allocation_keeps_headcount_lines_off_the_system_segment():
    allocator = load('settled_plan_costs')
    components = set(allocator.DRIVERS.values()) - {'revenue'} | {'variable_total'}
    rows = [
        dict(segment=plan, component=component, users=users, usd=(5 if component == 'llm_openai_measured' else 0))
        for plan, users in (('basic', 3), ('plus', 1), (allocator.SYSTEM, 1))
        for component in components
    ]
    pools = [
        dict(line='llm_openai', usd='0.15', in_margin_basis=True, in_all_in=True),
        dict(line='gcp:firestore', usd='4.00', in_margin_basis=True, in_all_in=True),
    ]
    settlement = dict(
        day=DAY,
        basis_version='2026-11-28.1',
        revision='first',
        variable_cents=415,
        all_in_cents=415,
        pools=pools,
        book=[dict(plan='basic', mrr_usd='0'), dict(plan='plus', mrr_usd='1000')],
    )
    amounts = {
        r['segment']: r['usd']
        for r in allocator.allocate(rows, settlement, 'run', 'now')
        if r['component'] == allocator.VARIABLE_COMPONENT
    }
    assert amounts[allocator.SYSTEM] == 0.05  # its measured LLM share only, no headcount line
    assert amounts['basic'] == 3.05 and amounts['plus'] == 1.05
    assert sum(amounts.values()) == pytest.approx(4.15)


def test_settlement_query_rejects_out_of_bounds_dates():
    allocator = load('settled_plan_costs')
    with pytest.raises(ValueError, match='one to seven'):
        allocator.settlement_query('example', 'dataset', [f'2026-11-0{day}' for day in range(1, 9)])


def test_coding_and_one_time_memos_are_disjoint_from_named_runtime(modules):
    rule = json.loads(modules.assemble.basis_path().read_text())['adjustments']['saas_classes']
    rule['one_time']['charges'] = [dict(merchant='Cursor', posted=DAY, usd=30.4375, ledger='monthly')]
    rate = dict(date=DAY, amount_usd=50, product_runtime=20, engineering_tooling=5, coding_plans=11)
    split = modules.assemble.saas_split(rule, rate, 2.0, modules.assemble.load_map())
    assert split == dict(
        saas_product_runtime=20,
        saas_coding_plans=10,
        saas_one_time=1,
        saas_engineering_tooling=5,
        saas_company_overhead=14,
        saas_posthog=2,
    )


def test_named_runtime_uses_retained_history_and_ignores_unrelated_spend(modules, tmp_path):
    raw = tmp_path / 'raw'
    shutil.copytree(FIXTURE, raw)
    filename = raw / 'mercury_vendor_spend_daily.json'
    cash = json.loads(filename.read_text())

    def charge(day, vendor, usd):
        return dict(date=day, vendor=vendor, category='saas', amount_usd=str(usd), transaction_count=1)

    cash['rows'] += [
        charge(DAY, 'sample_saas_a', 304.375),
        charge('2026-10-15', 'sample_saas_a', 304.375),
        charge(DAY, 'sample_saas_c', 365.25),
        charge(DAY, 'mercury_category', 36525),
    ]
    write(filename, cash)
    out = tmp_path / 'derived'

    def lines(**kwargs):
        artifact = modules.assemble.assemble(raw, out, DAY, DAY, DAY, **kwargs)
        return {r['line']: r['usd'] for r in artifact['rows'] if r['date'] == DAY}

    assert lines()['saas_product_runtime'] == pytest.approx(20)
    history = [charge('2026-02-01', 'sample_saas_b', 3652.50)]
    modules.assemble.load_mercury.load(
        raw, 'run', 't', lambda _: None, lambda *args: 0, lambda *args, **kw: json.dumps(history), derived=out
    )
    rows = lines(mercury_rates=json.loads((out / 'mercury_run_rates.json').read_text()))
    assert rows['saas_product_runtime'] == pytest.approx(30)
    assert rows['saas_engineering_tooling'] == pytest.approx(1)
    assert rows['saas_company_overhead'] == pytest.approx(290)
    assert 'saas_unknown' not in rows


@pytest.mark.parametrize('members', [[], ['posthog'], ['cursor'], ['sample_saas_c'], ['unmapped'], ['missing']])
def test_named_runtime_refuses_empty_overlapping_or_unmapped_members(modules, tmp_path, members):
    basis = json.loads(modules.assemble.basis_path().read_text())
    basis['adjustments']['saas_classes']['product_runtime_vendors'] = members
    with pytest.raises((ValueError, modules.assemble.load_mercury.MercuryError), match='vendor'):
        modules.assemble.assemble(FIXTURE, tmp_path, DAY, DAY, DAY, basis=basis)


def test_plan_settlement_fingerprint_uses_the_same_accounting_payload_as_tv():
    query = load("settled_plan_costs").settlement_query("example", "finops", [DAY])
    tv = (FINOPS.parents[2] / "web/admin/lib/services/finops-ledger.ts").read_text()

    def revisions(sql):
        return sql.split("), revisions AS (", 1)[1].split("  GROUP BY date", 1)[0]

    assert revisions(query) == revisions(tv)
    assert "run_id" not in revisions(query)
    assert "computed_at" not in revisions(query)
    assert "plan," in revisions(query)
    assert "CAST(usd AS STRING)" in revisions(query)


def test_firestore_backup_restore_drill_matches_as_a_dated_app_engine_sku(tmp_path):
    """SCA-7081 is a one-day prod SKU match. The public repo has no production
    one_time_events.json (private FINOPS_CONFIG_DIR); this locks the predicate
    the private bundle has to carry. The billed net, not this file, is the $1,585.52."""
    pull_gcp = load('pull_gcp')
    events = tmp_path / 'one_time_events.json'
    write(
        events,
        {
            'events': [
                {
                    'component': 'one_time_firestore_backup_restore_drill',
                    'date_from': '2026-12-08',
                    'date_to': '2026-12-08',
                    'service': 'App Engine',
                    'sku_like': 'Cloud Firestore Backup Restore Operation (named databases) Iowa',
                    'reason': 'SCA-7081 disaster-recovery restore rehearsal',
                }
            ]
        },
    )
    predicate = pull_gcp.one_time_predicate(events)
    assert "DATE(usage_start_time) BETWEEN '2026-12-08' AND '2026-12-08'" in predicate
    assert "service.description = 'App Engine'" in predicate
    assert "sku.description LIKE 'Cloud Firestore Backup Restore Operation (named databases) Iowa'" in predicate


def _prom_read_units(
    day: str,
    gmp_units: str,
    *,
    local_units: str | None = None,
    gmp_status: str = 'success',
    local_status: str = 'success',
) -> dict:
    bucket = int((dt.datetime.fromisoformat(day).replace(tzinfo=dt.timezone.utc) + dt.timedelta(days=1)).timestamp())
    daily = {
        'd_gmp_pinecone_read_units': {
            'query': 'sum(increase(omi_pinecone_read_units_total{project_id="based-hardware",cluster="__run__"}[1d]))',
            'datasource': 'gmp-cloud-run',
            'result': {
                'status': gmp_status,
                'data': {'result': [{'metric': {}, 'values': [[bucket, gmp_units]]}]},
            },
        }
    }
    if local_units is not None:
        daily['d_pinecone_read_units'] = {
            'query': 'sum(increase(omi_pinecone_read_units_total{cluster!="__run__"}[1d]))',
            'datasource': 'prometheus',
            'result': {
                'status': local_status,
                'data': {'result': [{'metric': {}, 'values': [[bucket, local_units]]}]},
            },
        }
    return {'daily': daily}


def test_pinecone_read_units_ignore_failures_and_non_positive_samples(modules):
    parsed = modules.assemble.pinecone_read_units_by_day(
        {
            'daily': {
                'd_gmp_pinecone_read_units': {
                    'result': {
                        'status': 'success',
                        'data': {
                            'result': [
                                {
                                    'values': [
                                        ['not-a-stamp', '10'],
                                        [0, 'nan'],
                                        [0, '-5'],
                                        [0, '0'],
                                        [86400, '1500000'],
                                        [86400, '500000'],
                                    ]
                                }
                            ]
                        },
                    }
                },
                'd_pinecone_read_units': {
                    'result': {
                        'status': 'success',
                        'data': {'result': [{'values': [[86400, '250000']]}]},
                    }
                },
            }
        }
    )
    # Bucket 86400 is 1970-01-02T00:00:00Z, usage day 1970-01-01. 2.25M RU (2.0M GMP + 0.25M local) x $16/M = $36.
    assert parsed == {'1970-01-01': 2_250_000}
    assert modules.assemble.pinecone_usage_price(2_250_000)[0] == pytest.approx(36)
    assert modules.assemble.pinecone_read_units_by_day(None) == {}
    assert modules.assemble.pinecone_read_units_by_day(_prom_read_units(DAY, '100', gmp_status='error')) == {}
    # Partial local-only series with GMP failed/missing fails closed to {} so carry is kept (F3).
    assert (
        modules.assemble.pinecone_read_units_by_day(_prom_read_units(DAY, '0', local_units='50000', gmp_status='error'))
        == {}
    )
    # GKE-only usage day: GMP succeeded with 0 units, local GKE has positive units -> keep local units (F1).
    assert modules.assemble.pinecone_read_units_by_day(
        _prom_read_units(DAY, '0', local_units='500000', gmp_status='success')
    ) == {DAY: 500_000}


def test_pinecone_prices_positive_read_units_and_falls_back_to_the_invoice(modules, tmp_path):
    raw = tmp_path / 'raw'
    shutil.copytree(FIXTURE, raw)
    cash = json.loads((raw / 'mercury_vendor_spend_daily.json').read_text())
    cash['rows'].append(
        dict(date='2026-10-06', vendor='pinecone', category='saas', amount_usd='930', transaction_count=1)
    )
    write(raw / 'mercury_vendor_spend_daily.json', cash)
    write(raw / 'prom_stt_7d.json', _prom_read_units(DAY, '1600000', local_units='400000'))
    artifact = modules.assemble.assemble(raw, tmp_path / 'out', DAY, DAY, DAY)
    rows = [r for r in artifact['rows'] if r['date'] == DAY and r['line'] == 'pinecone']
    assert len(rows) == 1
    assert rows[0]['source'] == 'pinecone' and rows[0]['status'] == 'measured'
    assert rows[0]['usd'] == pytest.approx(2_000_000 * 16 / 1_000_000)
    assert rows[0]['in_margin_basis'] is True and rows[0]['in_all_in'] is True
    assert DAY in artifact['scopes']['pinecone']
    assert not any(r['line'] == 'pinecone' and r['source'] in ('mercury', 'prometheus') for r in artifact['rows'])

    write(raw / 'prom_stt_7d.json', _prom_read_units(DAY, '0'))
    fallback = modules.assemble.assemble(raw, tmp_path / 'fallback', DAY, DAY, DAY)
    invoice = [r for r in fallback['rows'] if r['date'] == DAY and r['line'] == 'pinecone']
    assert len(invoice) == 1
    assert invoice[0]['source'] == 'pinecone' and invoice[0]['status'] == 'estimate'
    assert invoice[0]['usd'] == pytest.approx(930 / 30)
    assert not any(r['line'] == 'pinecone' and r['source'] in ('mercury', 'prometheus') for r in fallback['rows'])

    # GKE-only usage day (GMP succeeded with 0 units, local GKE positive) still prices measured RU (F1).
    write(raw / 'prom_stt_7d.json', _prom_read_units(DAY, '0', local_units='500000'))
    gke_only = modules.assemble.assemble(raw, tmp_path / 'gke_only', DAY, DAY, DAY)
    gke_rows = [r for r in gke_only['rows'] if r['date'] == DAY and r['line'] == 'pinecone']
    assert len(gke_rows) == 1
    assert gke_rows[0]['source'] == 'pinecone' and gke_rows[0]['status'] == 'measured'
    assert gke_rows[0]['usd'] == pytest.approx(500_000 * 16 / 1_000_000)

    # Next day run (F2): every open-month day in `window` keeps coverage — earlier open-month days
    # with GMP RU telemetry keep measured RU pricing, and days without GMP telemetry fall back to
    # the interim invoice carry instead of being silently dropped.
    next_day = '2026-11-05'
    cash2 = json.loads((raw / 'mercury_vendor_spend_daily.json').read_text())
    cash2['end'] = next_day
    cash2['rows'].append(
        dict(date=next_day, vendor='unmapped', category='unmapped', amount_usd='0', transaction_count=0)
    )
    write(raw / 'mercury_vendor_spend_daily.json', cash2)
    b_day = int((dt.datetime.fromisoformat(DAY).replace(tzinfo=dt.timezone.utc) + dt.timedelta(days=1)).timestamp())
    b_next = int(
        (dt.datetime.fromisoformat(next_day).replace(tzinfo=dt.timezone.utc) + dt.timedelta(days=1)).timestamp()
    )
    write(
        raw / 'prom_stt_7d.json',
        {
            'daily': {
                'd_gmp_pinecone_read_units': {
                    'datasource': 'gmp-cloud-run',
                    'result': {
                        'status': 'success',
                        'data': {'result': [{'metric': {}, 'values': [[b_day, '1500000'], [b_next, '2000000']]}]},
                    },
                }
            }
        },
    )
    nxt = modules.assemble.assemble(raw, tmp_path / 'next', next_day, next_day, next_day)
    by_day = {r['date']: r for r in nxt['rows'] if r['line'] == 'pinecone'}
    assert set(by_day) == {DAY, next_day}
    assert by_day[DAY]['status'] == 'measured' and by_day[DAY]['usd'] == pytest.approx(1_500_000 * 16 / 1_000_000)
    assert by_day[next_day]['status'] == 'measured' and by_day[next_day]['usd'] == pytest.approx(
        2_000_000 * 16 / 1_000_000
    )

    # Without GMP data for earlier open-month DAY, DAY still gets the interim invoice carry (never dropped).
    write(raw / 'prom_stt_7d.json', _prom_read_units(next_day, '2000000'))
    nxt_carry = modules.assemble.assemble(raw, tmp_path / 'next_carry', next_day, next_day, next_day)
    by_day_carry = {r['date']: r for r in nxt_carry['rows'] if r['line'] == 'pinecone'}
    assert set(by_day_carry) == {DAY, next_day}
    assert by_day_carry[DAY]['status'] == 'estimate' and by_day_carry[DAY]['usd'] == pytest.approx(930 / 30)
    assert by_day_carry[next_day]['status'] == 'measured' and by_day_carry[next_day]['usd'] == pytest.approx(
        2_000_000 * 16 / 1_000_000
    )


def test_monthly_software_profit_view_keeps_prior_columns_and_medians_seven_days(modules):
    loader = modules.loader
    ddl = loader.MARGIN_DAILY_VIEW.format(
        p=loader.PROJECT,
        ds=loader.DATASET,
        v=loader.MARGIN_BASIS_VERSION,
        dpm=loader.MARGIN_DAYS_PER_MONTH,
        switch=loader.PROFIT_BASIS_SWITCH,
        new_basis=loader.PROFIT_BASIS_VERSION,
    )
    head = ddl.split('SELECT date, basis_version, current_basis, complete, variable_usd, all_in_usd,', 1)[1]
    for column in (
        'AS variable_usd',
        'AS all_in_usd',
        'AS fixed_cloud_usd',
        'AS memo_usd',
        'AS variable_margin_pct_7d',
        'AS trial_adjusted_variable_margin_pct_7d',
        'AS real_prod_cogs_usd',
        'AS real_prod_cogs_usd_7d',
        'AS trial_adjusted_revenue_day_usd',
        'AS trial_adjusted_revenue_day_usd_7d',
        'AS monthly_software_profit_usd',
        'AS monthly_software_profit_usd_7d',
        'AS trial_adjusted_gross_margin_pct',
        'AS trial_adjusted_gross_margin_pct_7d',
        'AS monthly_software_profit_median_usd_7d',
        'AS trial_adjusted_gross_margin_median_pct_7d',
    ):
        assert column in ddl
    # Existing totals stay flag-based. The new COGS sum is the only place the two lines are named.
    assert head.index('AS trial_adjusted_variable_margin_pct_7d') < head.index('AS real_prod_cogs_usd')
    assert 'PERCENTILE_CONT(' not in ddl  # the comment names the function; the view does not call it
    assert ddl.count('OFFSET(3)') == 2
    assert 'ARRAY_AGG(profit IGNORE NULLS ORDER BY profit)' in ddl
    assert 'ARRAY_AGG(margin IGNORE NULLS ORDER BY margin)' in ddl
    assert 'IF(usable_7d = 7, real_prod_cogs_usable_sum_7d / 7, NULL) AS real_prod_cogs_usd_7d' in ddl
    assert (
        'IF(trial_usable_7d = 7, ((revenue_sum_7d + trial_credit_sum_7d - real_prod_cogs_sum_7d) / 7) * 30.44, NULL)'
        in ddl
    )
    # Seven values: the middle is index 3, so the spiked day does not become the headline.
    profits = [(12 - cogs) * loader.MARGIN_DAYS_PER_MONTH for cogs in (4, 4, 4, 4, 4, 4, 9)]
    assert sorted(profits)[3] == pytest.approx(8 * loader.MARGIN_DAYS_PER_MONTH)
    assert sum(profits) / 7 != pytest.approx(sorted(profits)[3])


def test_subscription_fee_line_takes_the_recognized_figure_when_present(modules, tmp_path):
    """David 2026-12-04: the ledger books subscription fees over the billing period each
    charge paid for; the other-fees memo stays cash (all fees minus cash subscription fees)."""
    fixture = tmp_path / 'raw'
    shutil.copytree(FIXTURE, fixture)
    fees = json.loads((fixture / 'stripe_fee_daily.json').read_text())
    for row in fees['rows']:
        row['subscription_fee_recognized_usd'] = 61.25
    write(fixture / 'stripe_fee_daily.json', fees)
    out = tmp_path / 'out'
    out.mkdir()
    artifact = modules.assemble.assemble(fixture, out, DAY, DAY, DAY)
    rows = {r['line']: r for r in artifact['rows'] if r['date'] == DAY}
    assert rows['stripe_fees_subscription']['usd'] == pytest.approx(61.25)
    assert 'billing period' in rows['stripe_fees_subscription']['note']
    assert rows['stripe_fees_other']['usd'] == pytest.approx(10.0)


def test_invoice_follows_daily_read_units_or_preserves_existing_days(modules):
    units = {f'2026-12-{i:02d}': 1 for i in range(1, 32)}
    units['2026-12-01'] = 280
    share = modules.assemble.pinecone_invoice_share
    assert share('2026-12-23', 10, units) == pytest.approx(1)
    assert sum(share(d, 10, units) for d in units) == pytest.approx(310)
    del units['2026-12-01']
    assert share('2026-12-23', 10, units) is None
