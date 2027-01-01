"""Unit tests for Option A Stripe trial-conversion reconstruction and BigQuery updates."""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import pathlib
import sys
import urllib.error

import pytest

FINOPS_DIR = pathlib.Path(__file__).resolve().parents[2] / 'scripts' / 'finops'


def load(name: str):
    if str(FINOPS_DIR) not in sys.path:
        sys.path.insert(0, str(FINOPS_DIR))
    spec = importlib.util.spec_from_file_location(f'test_trial_{name}', FINOPS_DIR / f'{name}.py')
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def utc_ts(day: str, hour: int = 12) -> int:
    d = dt.date.fromisoformat(day)
    return int(dt.datetime(d.year, d.month, d.day, hour, 0, 0, tzinfo=dt.timezone.utc).timestamp())


def make_sub(
    sub_id: str,
    *,
    created: str,
    trial_start: str,
    trial_end: str,
    interval: str = 'month',
    unit_amount: int = 1999,
    currency: str = 'usd',
    status: str = 'trialing',
    canceled_at: str | None = None,
    ended_at: str | None = None,
    app_id: str | None = None,
    percent_off: float | None = None,
) -> dict:
    sub = {
        'id': sub_id,
        'status': status,
        'created': utc_ts(created),
        'trial_start': utc_ts(trial_start),
        'trial_end': utc_ts(trial_end),
        'canceled_at': utc_ts(canceled_at) if canceled_at else None,
        'ended_at': utc_ts(ended_at) if ended_at else None,
        'metadata': {'app_id': app_id} if app_id else {},
        'items': {
            'has_more': False,
            'data': [
                {
                    'quantity': 1,
                    'price': {
                        'currency': currency,
                        'unit_amount': unit_amount,
                        'recurring': {'interval': interval, 'interval_count': 1},
                    },
                }
            ],
        },
    }
    if percent_off is not None:
        sub['discount'] = {'coupon': {'percent_off': percent_off}}
    return sub


def make_invoice(sub_id: str, paid_day: str, amount_paid: int = 1999, status: str = 'paid') -> dict:
    ts = utc_ts(paid_day, hour=15)
    return {
        'id': f'in_{sub_id}_{paid_day}',
        'subscription': sub_id,
        'status': status,
        'amount_paid': amount_paid,
        'created': ts,
        'status_transitions': {'paid_at': ts},
    }


def test_compute_trial_conversion_daily_filters_long_canceled_and_marketplace():
    ps = load('pull_stripe')
    subs = [
        # Cohort (trial ended 2026-10-20, 14d standard trial): 1 of 2 monthly converts -> 50%
        make_sub(
            'c_m1',
            created='2026-10-06',
            trial_start='2026-10-06',
            trial_end='2026-10-20',
            interval='month',
            status='active',
        ),
        make_sub(
            'c_m2',
            created='2026-10-06',
            trial_start='2026-10-06',
            trial_end='2026-10-20',
            interval='month',
            status='canceled',
        ),
        # Cohort annual (trial ended 2026-10-25, 14d standard trial): 1 of 4 annual converts -> 25%
        make_sub(
            'c_y1',
            created='2026-10-11',
            trial_start='2026-10-11',
            trial_end='2026-10-25',
            interval='year',
            unit_amount=19999,
            status='active',
        ),
        make_sub(
            'c_y2',
            created='2026-10-11',
            trial_start='2026-10-11',
            trial_end='2026-10-25',
            interval='year',
            unit_amount=19999,
            status='canceled',
        ),
        make_sub(
            'c_y3',
            created='2026-10-11',
            trial_start='2026-10-11',
            trial_end='2026-10-25',
            interval='year',
            unit_amount=19999,
            status='canceled',
        ),
        make_sub(
            'c_y4',
            created='2026-10-11',
            trial_start='2026-10-11',
            trial_end='2026-10-25',
            interval='year',
            unit_amount=19999,
            status='canceled',
        ),
        # Active standard trials on 2026-11-10: 1 monthly ($20/mo) + 1 annual ($120/yr = $10/mo, 50% off -> $5/mo)
        make_sub(
            'a_m1',
            created='2026-11-05',
            trial_start='2026-11-05',
            trial_end='2026-11-19',
            interval='month',
            unit_amount=2000,
        ),
        make_sub(
            'a_y1',
            created='2026-11-05',
            trial_start='2026-11-05',
            trial_end='2026-11-19',
            interval='year',
            unit_amount=12000,
            percent_off=50,
        ),
        # Long promo trial (>31d): counted in long_trialing_subs, NOT credited
        make_sub(
            'a_long',
            created='2026-10-01',
            trial_start='2026-10-01',
            trial_end='2026-12-15',
            interval='month',
            unit_amount=2000,
        ),
        # Canceled before 2026-11-10: NOT active on 2026-11-10
        make_sub(
            'a_canc',
            created='2026-11-01',
            trial_start='2026-11-01',
            trial_end='2026-11-15',
            canceled_at='2026-11-09',
            status='canceled',
        ),
        # Marketplace app subscription: excluded completely
        make_sub('a_app', created='2026-11-05', trial_start='2026-11-05', trial_end='2026-11-19', app_id='app_123'),
    ]
    invoices = [
        make_invoice('c_m1', '2026-10-21'),  # within 7d after trial_end -> converts
        make_invoice('c_m2', '2026-11-05'),  # >7d after trial_end -> does NOT convert
        make_invoice('c_y1', '2026-10-26'),  # within 7d -> converts
        make_invoice('c_y2', '2026-10-26', amount_paid=0),  # $0 invoice -> does NOT convert
    ]

    # Clamps pre-2026-11-08 start to 2026-11-08
    rows = ps.compute_trial_conversion_daily(subs, invoices, '2026-11-01', '2026-11-10')
    assert [r['date'] for r in rows] == ['2026-11-08', '2026-11-09', '2026-11-10']
    r10 = rows[-1]
    assert r10['standard_trialing_subs'] == 2
    assert r10['long_trialing_subs'] == 1
    assert r10['total_trialing_subs'] == 3
    assert r10['credited_trial_share'] == pytest.approx(2 / 3, abs=1e-5)
    assert r10['conversion_rate_month'] == pytest.approx(0.5)
    assert r10['conversion_rate_year'] == pytest.approx(0.25)
    assert r10['conversion_rate_month_organic'] == pytest.approx(0.5)
    assert r10['conversion_rate_year_organic'] == pytest.approx(0.25)
    assert r10['trial_conversion_rate'] == pytest.approx(0.375)
    # Expected MRR = $20 * 0.5 + $5 * 0.25 = $11.25/mo -> / 30.44 = $0.369579/d
    assert r10['trial_credit_usd_day'] == pytest.approx(11.25 / 30.44, abs=1e-4)
    assert r10['cohort_trials'] == 6
    assert r10['cohort_converted'] == 2


def test_pull_trial_conversion_skips_cleanly_on_403(tmp_path):
    ps = load('pull_stripe')

    def get(path, **params):
        raise urllib.error.HTTPError('https://api.stripe.com/v1/invoices', 403, 'Forbidden', {}, None)

    ps.pull_trial_conversion(get, tmp_path, [], '2026-11-08', '2026-11-10')
    art = json.loads((tmp_path / ps.TRIAL_FILE).read_text())
    assert art == {'status': 'skipped', 'reason': 'permission_unavailable'}


def test_update_plan_revenue_trials_loads_stage_and_updates(tmp_path, monkeypatch):
    loader = load('load_bigquery')
    (tmp_path / 'trial_conversion_daily.json').write_text(
        json.dumps(
            {
                'status': 'ready',
                'rows': [
                    {
                        'date': '2026-11-08',
                        'standard_trialing_subs': 600,
                        'long_trialing_subs': 90,
                        'trial_conversion_rate': 0.52,
                        'trial_credit_usd_day': 250.5,
                    }
                ],
            }
        )
    )
    ensured = []
    bq_calls = []
    removed = []
    monkeypatch.setattr(loader.subprocess, 'run', lambda cmd, **kw: removed.append(cmd))

    res = loader.update_plan_revenue_trials(
        tmp_path,
        lambda name: ensured.append(name),
        lambda args, stdin=None: bq_calls.append((args, stdin)) or '',
    )
    assert ensured == ['plan_revenue_daily']
    assert res == {'plan_revenue_daily_trials': 1}
    create, load_call, trials, prepaid, intervals = bq_calls
    assert load_call[0][:3] == ['load', '--source_format=NEWLINE_DELIMITED_JSON', '--noautodetect']
    ref = load_call[0][3]
    stage = ref.replace(':', '.', 1)
    assert stage.startswith('based-hardware.omi_finops._stage_trial_conv_')
    assert create[1].startswith(f'CREATE TABLE `{stage}` (`date` DATE, ')
    assert 'expiration_timestamp = TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR)' in create[1]
    assert all(f'FROM `{stage}` AS s' in call[1] for call in (trials, prepaid, intervals))
    assert 'UPDATE `based-hardware.omi_finops.plan_revenue_daily` AS t' in trials[1]
    assert 'SET standard_trialing_subs = s.standard_trialing_subs' in trials[1]
    # Fill-only: a settled day keeps the credit written beside its own mrr_usd (audit F1).
    assert 'WHERE t.date = s.date AND t.trial_credit_usd_day IS NULL;' in trials[1]
    # Profit basis 2026-12-18.1 columns fill on their own NULL test and never touch the credit.
    assert 'SET prepaid_revenue_usd_day = s.prepaid_revenue_usd_day' in prepaid[1]
    assert 't.trial_credit_organic_delta_usd_day IS NULL' in prepaid[1]
    assert 'trial_credit_usd_day =' not in prepaid[1]
    # Organic interval rates fill independently without touching trial_credit_usd_day or MRR.
    assert 'COALESCE(t.conversion_rate_month_organic, s.conversion_rate_month_organic)' in intervals[1]
    assert 'COALESCE(t.conversion_rate_year_organic, s.conversion_rate_year_organic)' in intervals[1]
    assert 't.conversion_rate_month_organic IS NULL AND s.conversion_rate_month_organic IS NOT NULL' in intervals[1]
    assert 'trial_credit_usd_day =' not in intervals[1]
    assert 'mrr_usd' not in intervals[1]
    assert [cmd[-4:] for cmd in removed] == [['rm', '-f', '-t', ref]]


def test_preserve_existing_plan_trials_keeps_prior_values_on_skipped_pull():
    loader = load('load_bigquery')
    plan_rows = [
        {
            'date': '2026-11-10',
            'plan': 'unlimited_v2',
            'mrr_usd': 50000.0,
            'standard_trialing_subs': None,
            'long_trialing_subs': None,
            'trial_conversion_rate': None,
            'trial_credit_usd_day': None,
        }
    ]
    prior = json.dumps(
        [
            {
                'date': '2026-11-10',
                'standard_trialing_subs': '610',
                'long_trialing_subs': '85',
                'trial_conversion_rate': '0.53',
                'trial_credit_usd_day': '275.25',
            }
        ]
    )
    merged = loader.preserve_existing_plan_trials(plan_rows, ['2026-11-10'], lambda args, stdin=None: prior)
    assert merged[0]['standard_trialing_subs'] == 610
    assert merged[0]['long_trialing_subs'] == 85
    assert merged[0]['trial_conversion_rate'] == pytest.approx(0.53)
    assert merged[0]['trial_credit_usd_day'] == pytest.approx(275.25)
    assert merged[0]['mrr_usd'] == 50000.0


def test_book_only_owns_capture_day_and_fills_earlier_trial_nulls():
    loader = load('load_bigquery')
    row = {'date': '2026-12-18', 'snapshot_date': '2026-12-18', 'trial_credit_usd_day': 1}
    calls = []

    def replace(name, rows, dates):
        calls.append(dates)
        return len(rows)

    assert (
        loader.load_plan_revenue(
            [row], ['2026-12-16'], '2026-12-18', lambda *a, **kw: '[]', replace, lambda: calls.append('fill')
        )
        == 1
    )
    assert calls == [['2026-12-18'], 'fill']
    with pytest.raises(ValueError):
        loader.load_plan_revenue([dict(row, date='2026-12-16')], [], '2026-12-18', None, replace)
    assert loader.load_plan_revenue([], [], '2026-12-18', None, replace) == 0


def test_coupon_and_day_end_eligibility():
    stripe = load('pull_stripe')
    sub = make_sub(
        'trial',
        created='2026-12-10',
        trial_start='2026-12-10',
        trial_end='2026-12-25',
        interval='year',
        unit_amount=12000,
        canceled_at='2026-12-19',
    )
    sub['discount'] = {'coupon': {'amount_off': 2400, 'currency': 'usd'}}
    assert stripe.subscription_usd_monthly(sub) == pytest.approx(96 / 12)
    mature = make_sub('old', created='2026-11-12', trial_start='2026-11-12', trial_end='2026-11-19')
    args = ([sub, mature], [make_invoice('old', '2026-11-20')], '2026-12-17', '2026-12-17')

    def credit(at):
        return stripe.compute_trial_conversion_daily(*args, pulled_at=at)[0]['trial_credit_usd_day']

    assert credit(utc_ts('2026-12-19') - 1) > 0
    assert credit(utc_ts('2026-12-19')) > 0
    sub['canceled_at'] = utc_ts('2026-12-17')
    assert credit(utc_ts('2026-12-19')) == 0
    sub['status'] = 'active'
    sub['canceled_at'] = None
    # A conversion after D is absent from the D cash book. Retain D's credit.
    assert credit(utc_ts('2026-12-26')) > 0


def test_preserve_existing_plan_trials_fails_closed_on_query_error():
    loader = load('load_bigquery')
    plan_rows = [
        {
            'date': '2026-11-10',
            'plan': 'unlimited_v2',
            'mrr_usd': 50000.0,
            'standard_trialing_subs': None,
            'long_trialing_subs': None,
            'trial_conversion_rate': None,
            'trial_credit_usd_day': None,
        }
    ]

    def boom(args, stdin=None):
        raise SystemExit('bq query failed')

    with pytest.raises(SystemExit, match='bq query failed'):
        loader.preserve_existing_plan_trials(plan_rows, ['2026-11-10'], boom)


def test_pull_trial_conversion_emits_fallback_telemetry_on_skip(tmp_path, monkeypatch):
    ps = load('pull_stripe')
    events = []
    monkeypatch.setattr(ps, '_record_trial_fallback', lambda reason: events.append(reason))

    def err_403(path, **params):
        raise urllib.error.HTTPError('https://api.stripe.com/v1/invoices', 403, 'Forbidden', {}, None)

    def err_500(path, **params):
        raise urllib.error.HTTPError('https://api.stripe.com/v1/invoices', 500, 'Server Error', {}, None)

    def err_page(path, **params):
        raise ps.FeeUnavailable('pagination failed')

    ps.pull_trial_conversion(err_403, tmp_path, [], '2026-11-08', '2026-11-10')
    ps.pull_trial_conversion(err_500, tmp_path, [], '2026-11-08', '2026-11-10')
    ps.pull_trial_conversion(err_page, tmp_path, [], '2026-11-08', '2026-11-10')
    assert events == ['permission_unavailable', 'http_error', 'error']


def test_trial_fallback_logs_when_the_shared_emitter_is_absent(monkeypatch, capsys):
    ps = load('pull_stripe')
    # The FinOps job image ships only scripts/finops: the shared emitter cannot import there.
    monkeypatch.setitem(sys.modules, 'utils.observability.fallback', None)
    ps._record_trial_fallback('permission_unavailable')
    assert 'stripe_trial_conversion -> skipped reason=permission_unavailable' in capsys.readouterr().err


def test_refresh_settled_plan_allocations_repins_ledger_rows_only():
    loader = load('load_bigquery')
    unit_rows = [
        {
            'date': '2026-12-04',
            'segment_type': 'plan',
            'segment': 'unlimited_v2',
            'component': comp,
            'usd': val,
            'users': 100,
            'run_id': 'run_dec4',
            'computed_at': '2026-12-06T16:09:09.000000Z',
            'inputs_settled': 'true',
        }
        for comp, val in (
            ('variable_total', '50.0'),
            ('llm_openai_measured', '30.0'),
            ('llm_gemini_list_memo', '10.0'),
            ('audio_pipeline_gcp', '10.0'),
            ('ledger_variable_total', '999.0'),  # stale prior allocation ignored
        )
    ]
    settlement = {
        'day': '2026-12-04',
        'basis_version': '2026-11-28.1',
        'revision': 'rev_opt_a',
        'variable_cents': 5000,
        'all_in_cents': 7000,
        'pools': [
            {'line': 'llm_openai', 'usd': '50.00', 'in_margin_basis': True, 'in_all_in': True},
            {'line': 'gcp:compute_engine', 'usd': '20.00', 'in_margin_basis': False, 'in_all_in': True},
        ],
        'book': [{'plan': 'unlimited_v2', 'mrr_usd': '200.00'}],
    }
    bq_calls = []

    def fake_bq(args, stdin=None):
        bq_calls.append(stdin)
        if len(bq_calls) == 1:
            return json.dumps(unit_rows)
        return json.dumps([{'settlement': json.dumps(settlement)}])

    replaced = []

    def fake_load_replace(name, rows, dates, extra_delete=''):
        replaced.append((name, rows, dates, extra_delete))
        return len(rows)

    res = loader.refresh_settled_plan_allocations(['2026-12-04'], fake_bq, fake_load_replace)
    assert res == {'unit_cost_daily_ledger_allocations': 4}
    assert len(replaced) == 1
    name, rows, dates, extra_delete = replaced[0]
    assert name == 'unit_cost_daily'
    assert dates == ['2026-12-04']
    assert "component IN ('ledger_variable_total', 'ledger_all_in_total')" in extra_delete
    assert all(r['run_id'] == 'run_dec4' and r['computed_at'] == '2026-12-06T16:09:09.000000Z' for r in rows)
    assert all(r['settlement_revision'] == 'rev_opt_a' for r in rows)
    by_key = {(r['segment'], r['component']): r['usd'] for r in rows}
    assert by_key[('unlimited_v2', 'ledger_variable_total')] == pytest.approx(50.0)
    assert by_key[('unlimited_v2', 'ledger_all_in_total')] == pytest.approx(70.0)


def test_trial_windows_hash_the_owner_and_keep_only_omi_plan_trials():
    stripe = load('pull_stripe')
    mapped = make_sub('sub_a', created='2026-12-01', trial_start='2026-12-01', trial_end='2026-12-08')
    mapped['metadata'] = {'uid': 'user-a'}
    ended = make_sub(
        'sub_b',
        created='2026-11-01',
        trial_start='2026-11-01',
        trial_end='2026-11-08',
        status='canceled',
        ended_at='2026-11-03',
    )
    ended['metadata'] = {'uid': ' user-b '}
    unmapped = make_sub('sub_c', created='2026-12-01', trial_start='2026-12-01', trial_end='2026-12-08')
    app = make_sub('sub_d', created='2026-12-01', trial_start='2026-12-01', trial_end='2026-12-08', app_id='app')
    app['metadata']['uid'] = 'user-d'
    incomplete = make_sub(
        'sub_e', created='2026-12-01', trial_start='2026-12-01', trial_end='2026-12-08', status='incomplete'
    )
    incomplete['metadata'] = {'uid': 'user-e'}
    no_trial = {'id': 'sub_f', 'status': 'active', 'metadata': {'uid': 'user-f'}, 'trial_start': None}

    art = stripe.trial_windows([mapped, ended, unmapped, app, incomplete, no_trial])
    assert art['status'] == 'ready'
    assert art['unmapped_trial_subs'] == 1
    by_hash = {r['uid_hash']: r for r in art['rows']}
    # User-day producers hash canonical ids; the shared hash strips surrounding whitespace, so a
    # padded Stripe uid still joins the user's canonical user-day row.
    user_a = hashlib.sha256(b'user-a').hexdigest()[:16]
    user_b = hashlib.sha256(b'user-b').hexdigest()[:16]
    assert set(by_hash) == {user_a, user_b}
    assert by_hash[user_a] == {
        'uid_hash': user_a,
        'trial_start': utc_ts('2026-12-01'),
        'trial_end': utc_ts('2026-12-08'),
        'ended_at': None,
    }
    assert by_hash[user_b]['ended_at'] == utc_ts('2026-11-03')
    text = json.dumps(art)
    assert 'user-' not in text and 'sub_' not in text  # no raw uid or subscription id on disk


def test_trial_converting_between_day_and_snapshot_is_never_in_both_mrr_and_trial_credit():
    """Astra FinOps audit 2026-12-17: day D's mrr_usd comes from the book pulled about D+2, while
    trial credit is rebuilt as-of the end of D. A trial converting between the two must land in
    exactly one of them: the book's MRR once it pays, the trial credit while it still trials."""
    ps = load('pull_stripe')
    # Cohort: one 14d monthly trial ended 2026-11-03 and paid -> 100% monthly conversion.
    cohort = make_sub('cohort', created='2026-10-20', trial_start='2026-10-20', trial_end='2026-11-03', status='active')
    invoices = [make_invoice('cohort', '2026-11-04')]
    # Trialing at the end of 2026-12-13; converts 2026-12-15, before the pull that snapshots the book.
    converted = make_sub(
        'converted', created='2026-12-01', trial_start='2026-12-01', trial_end='2026-12-15', status='active'
    )
    # Same dates, still trialing when the book is pulled.
    still_trialing = make_sub(
        'still', created='2026-12-01', trial_start='2026-12-01', trial_end='2026-12-16', status='trialing'
    )
    subs = [cohort, converted, still_trialing]
    for i, s in enumerate(subs):
        s['customer'] = f'cus_{i}'
        s['items']['data'][0]['price']['id'] = 'price_neo_month'

    day = ps.compute_trial_conversion_daily(subs, invoices, '2026-12-13', '2026-12-13')[0]
    book = ps.summarize_book(subs, {'price_neo_month': 'neo'})
    neo = next(r for r in book['by_plan'] if r['plan'] == 'neo')

    assert day['date'] == '2026-12-13'
    assert day['conversion_rate_month'] == 1.0
    # Only the subscription still trialing in the book is credited: $19.99 × 100% ÷ 30.44.
    assert day['standard_trialing_subs'] == 1
    assert day['trial_credit_usd_day'] == round(19.99 / ps.TRIAL_DAYS_PER_MONTH, 4)
    # The converted one is in the book's MRR (with the cohort payer), the still-trialing one is not.
    assert neo['mrr_usd'] == round(2 * 19.99, 2)
    assert neo['trialing_subs'] == 1
    # Together: each subscription's $19.99 counted once.
    assert neo['mrr_usd'] + day['trial_credit_usd_day'] * ps.TRIAL_DAYS_PER_MONTH == pytest.approx(3 * 19.99, abs=0.01)

    # Snapshot taken before the conversion: the same subscription is a trial, not MRR.
    converted['status'] = 'trialing'
    day = ps.compute_trial_conversion_daily(subs, invoices, '2026-12-13', '2026-12-13')[0]
    neo = next(r for r in ps.summarize_book(subs, {'price_neo_month': 'neo'})['by_plan'] if r['plan'] == 'neo')
    assert day['standard_trialing_subs'] == 2
    assert neo['mrr_usd'] == round(19.99, 2)


def test_spend_only_backfill_keeps_trial_credit_for_a_sub_that_converted_after_the_day():
    """Astra FinOps audit F1/F2: a spend-only backfill writes no mrr_usd, so excluding today's
    payers would drop a trial that converted after day D from both legs of D."""
    ps = load('pull_stripe')
    cohort = make_sub('cohort', created='2026-10-20', trial_start='2026-10-20', trial_end='2026-11-03', status='active')
    invoices = [make_invoice('cohort', '2026-11-04')]
    converted = make_sub(
        'converted', created='2026-12-01', trial_start='2026-12-01', trial_end='2026-12-15', status='active'
    )
    for i, s in enumerate((cohort, converted)):
        s['customer'] = f'cus_{i}'
        s['items']['data'][0]['price']['id'] = 'price_neo_month'
    subs = [cohort, converted]

    full = ps.compute_trial_conversion_daily(subs, invoices, '2026-12-13', '2026-12-13')[0]
    assert full['standard_trialing_subs'] == 0  # counted once, in the same run's mrr_usd

    rows = ps.compute_trial_conversion_daily(subs, invoices, '2026-12-13', '2026-12-13', exclude_paying_book=False)
    backfill = rows[0]
    assert backfill['standard_trialing_subs'] == 1
    assert backfill['trial_credit_usd_day'] == round(19.99 / ps.TRIAL_DAYS_PER_MONTH, 4)


# --- Profit basis 2026-12-18.1 (David Zhang 2026-12-18): prepaid terms and organic conversion ---

YEAR_DAY = 269.91 / 12 / 30.44
YEAR_DAY *= 0.8694053071048792


def _year_code(start: str, end: str) -> dict:
    return {
        'coupon': {'id': 'omi_shopify_pro_year_20261102', 'percent_off': 100},
        'start': utc_ts(start),
        'end': utc_ts(end),
    }


def test_prepaid_term_amortizes_list_price_and_stops_on_ended_at_not_canceled_at():
    ps = load('pull_stripe')
    sub = make_sub(
        'p1', created='2026-11-01', trial_start='2026-11-01', trial_end='2027-11-08', interval='year', unit_amount=26991
    )
    sub['metadata'] = {'prepaid_days': '365', 'prepaid_code_redemption': '1'}
    sub['canceled_at'] = utc_ts('2026-11-01')  # scheduled no-card grant: never a stop
    sub['cancel_at'] = sub['trial_end']
    term = ps.prepaid_term(sub)
    assert term['end'] - term['start'] == 365 * 86400
    assert term['usd_day'] == pytest.approx(YEAR_DAY)
    day_end = utc_ts('2026-12-15', hour=23)
    assert ps.prepaid_revenue_day([term], day_end) == pytest.approx(YEAR_DAY)
    sub['ended_at'] = utc_ts('2026-12-10')
    assert ps.prepaid_revenue_day([ps.prepaid_term(sub)], day_end) == 0.0


def test_prepaid_code_without_a_trial_runs_to_cancel_at_while_the_book_carries_zero():
    ps = load('pull_stripe')
    # prepaid_code_redemption.py: a 100%-off promotion code and cancel_at, no trial.
    sub = make_sub(
        'pc',
        created='2026-12-01',
        trial_start='2026-12-01',
        trial_end='2026-12-01',
        interval='year',
        unit_amount=26991,
        status='active',
        percent_off=100,
    )
    sub['trial_start'] = sub['trial_end'] = None
    sub['metadata'] = {'prepaid_code_redemption': '1'}
    sub['start_date'] = utc_ts('2026-12-01')
    sub['cancel_at'] = utc_ts('2027-03-01')
    term = ps.prepaid_term(sub)
    assert ps.prepaid_revenue_day([term], utc_ts('2026-12-15', hour=23)) == pytest.approx(YEAR_DAY)
    assert ps.prepaid_revenue_day([term], utc_ts('2027-03-02', hour=23)) == 0.0
    # Without the 100%-off discount the book counts it at full price: never recognized twice.
    del sub['discount']
    assert ps.prepaid_revenue_day([ps.prepaid_term(sub)], utc_ts('2026-12-15', hour=23)) == 0.0


def test_a_trial_window_the_same_snapshot_books_as_paying_is_not_recognized():
    ps = load('pull_stripe')
    sub = make_sub(
        'pp',
        created='2026-12-10',
        trial_start='2026-12-10',
        trial_end='2026-12-14',
        interval='year',
        unit_amount=26991,
        status='active',
    )
    sub['metadata'] = {'shopify_order': '1002'}
    cohort = make_sub('co', created='2026-11-01', trial_start='2026-11-01', trial_end='2026-11-08', status='canceled')
    day = '2026-12-12'
    (live,) = ps.compute_trial_conversion_daily([sub, cohort], [], day, day)
    (backfill,) = ps.compute_trial_conversion_daily([sub, cohort], [], day, day, exclude_paying_book=False)
    assert live['prepaid_revenue_usd_day'] == 0.0  # in this snapshot's mrr_usd already
    assert backfill['prepaid_revenue_usd_day'] == pytest.approx(YEAR_DAY, abs=1e-3)
    assert ps.prepaid_revenue_day([ps.prepaid_term(sub, book_paying=True)], utc_ts(day, hour=23)) == 0.0
    assert ps.prepaid_revenue_day([ps.prepaid_term(sub)], utc_ts(day, hour=23)) == pytest.approx(YEAR_DAY)


def test_year_code_the_book_already_carries_is_not_recognized_twice():
    ps = load('pull_stripe')
    sub = make_sub(
        'y1',
        created='2026-11-10',
        trial_start='2026-11-10',
        trial_end='2026-11-17',
        interval='year',
        unit_amount=26991,
        status='active',
    )
    sub['discounts'] = [_year_code('2026-11-10', '2027-11-10')]
    day_end = utc_ts('2026-12-15', hour=23)
    # No singular discount: apply_coupon books it at full price in mrr_usd, so no prepaid revenue.
    assert ps.prepaid_revenue_day([ps.prepaid_term(sub)], day_end) == 0.0
    sub['discount'] = _year_code('2026-11-10', '2027-11-10')
    assert ps.prepaid_revenue_day([ps.prepaid_term(sub)], day_end) == pytest.approx(YEAR_DAY)


def test_organic_cohort_and_credit_exclude_prepaid_and_full_coupons():
    ps = load('pull_stripe')
    subs, invoices = [], []
    for i in range(4):
        subs.append(
            make_sub(
                f'o{i}',
                created='2026-11-01',
                trial_start='2026-11-01',
                trial_end='2026-11-08',
                interval='year',
                unit_amount=26991,
                status='active' if i < 2 else 'canceled',
            )
        )
    invoices += [make_invoice('o0', '2026-11-09', 26991), make_invoice('o1', '2026-11-10', 26991)]
    for i in range(4):
        shop = make_sub(
            f's{i}',
            created='2026-11-01',
            trial_start='2026-11-01',
            trial_end='2026-11-08',
            interval='year',
            unit_amount=26991,
            status='active',
        )
        shop['discount'] = _year_code('2026-11-01', '2027-11-01')
        subs.append(shop)
    creators = make_sub(
        'cr',
        created='2026-11-01',
        trial_start='2026-11-01',
        trial_end='2026-11-08',
        interval='year',
        unit_amount=26991,
        percent_off=100,
    )
    subs.append(creators)
    # A current 7-day organic trial and a current Shopify prepaid 7-day trial.
    subs.append(
        make_sub(
            't_org',
            created='2026-12-12',
            trial_start='2026-12-12',
            trial_end='2026-12-19',
            interval='year',
            unit_amount=26991,
        )
    )
    prepaid = make_sub(
        't_pre',
        created='2026-12-12',
        trial_start='2026-12-12',
        trial_end='2026-12-19',
        interval='year',
        unit_amount=26991,
    )
    prepaid['metadata'] = {'shopify_order': '1001'}
    subs.append(prepaid)
    rows = ps.compute_trial_conversion_daily(subs, invoices, '2026-12-15', '2026-12-15', exclude_paying_book=False)
    (row,) = rows
    assert row['cohort_trials'] == 9
    assert row['trial_conversion_rate'] == pytest.approx(2 / 9)
    assert row['trial_conversion_rate_organic'] == pytest.approx(0.5)
    # Only annual organic cohort trials existed; monthly organic rate stays None (no blended fallback).
    assert row['conversion_rate_month_organic'] is None
    assert row['conversion_rate_year_organic'] == pytest.approx(0.5)
    # Published credit: both current trials at the headline rate. Organic: only t_org, at 50%.
    credit = 2 * (269.91 / 12) * (2 / 9) / 30.44
    organic = (269.91 / 12) * 0.5 / 30.44
    assert row['trial_credit_usd_day'] == pytest.approx(credit, abs=1e-4)
    assert row['trial_credit_organic_delta_usd_day'] == pytest.approx(organic - credit, abs=1e-4)
    # The prepaid trial is revenue (in trial, so the book carries $0) and never also credit.
    assert row['prepaid_revenue_usd_day'] == pytest.approx(YEAR_DAY + 4 * YEAR_DAY, abs=1e-3)


def test_margin_daily_view_adds_the_profit_basis_beside_the_headline():
    loader = load('load_bigquery')
    ddl = loader.MARGIN_DAILY_VIEW.format(
        p=loader.PROJECT,
        ds=loader.DATASET,
        v=loader.MARGIN_BASIS_VERSION,
        dpm=loader.MARGIN_DAYS_PER_MONTH,
        switch=loader.PROFIT_BASIS_SWITCH,
        new_basis=loader.PROFIT_BASIS_VERSION,
    )
    assert 'AS prepaid_basis_monthly_software_profit_usd_7d' in ddl
    assert 'AS prepaid_basis_gross_margin_pct_7d' in ddl
    # Only rows whose new-basis 7-day figures exist have a headline; the rest are NULL, never the old basis.
    assert "IF(CURRENT_DATE() >= DATE '2026-12-19' AND prepaid_basis_usable_7d = 7, '2026-12-18.1', NULL)" in ddl
    # The 2026-11-28.1 profit columns stay in the view as data.
    assert 'AS monthly_software_profit_usd_7d' in ddl
    # The cohort delta applies to the published credit and never drives it below zero.
    assert 'GREATEST(0, revenue.trial_credit_usd_day + revenue.trial_credit_organic_delta_usd_day)' in ddl
    cols = dict(loader.SCHEMAS['plan_revenue_daily'])
    for col in (*loader.PREPAID_BASIS_COLUMNS, *loader.ORGANIC_INTERVAL_COLUMNS):
        assert cols[col] == 'FLOAT64'


def test_preserve_existing_plan_trials_keeps_organic_interval_rates_on_legacy_artifact():
    loader = load('load_bigquery')
    plan_rows = [
        {
            'date': '2026-12-20',
            'plan': 'unlimited_v2',
            'mrr_usd': 50000.0,
            'standard_trialing_subs': 500,
            'long_trialing_subs': 80,
            'trial_conversion_rate': 0.44,
            'trial_credit_usd_day': 260.0,
            'conversion_rate_month_organic': None,
            'conversion_rate_year_organic': None,
        }
    ]
    prior = json.dumps(
        [
            {
                'date': '2026-12-20',
                'standard_trialing_subs': '490',
                'long_trialing_subs': '75',
                'trial_conversion_rate': '0.43',
                'trial_credit_usd_day': '255.0',
                'conversion_rate_month_organic': '0.56',
                'conversion_rate_year_organic': '0.48',
            }
        ]
    )
    merged = loader.preserve_existing_plan_trials(plan_rows, ['2026-12-20'], lambda args, stdin=None: prior)
    # Existing non-NULL trial columns stay from the new artifact; missing organic interval columns preserve prior values.
    assert merged[0]['standard_trialing_subs'] == 500
    assert merged[0]['trial_credit_usd_day'] == pytest.approx(260.0)
    assert merged[0]['conversion_rate_month_organic'] == pytest.approx(0.56)
    assert merged[0]['conversion_rate_year_organic'] == pytest.approx(0.48)


def test_bracketed_gap_is_estimated_per_plan_without_counts():
    loader = load("load_bigquery")
    previous = [dict(date='2026-12-15', plan=k, mrr_usd=v) for k, v in [('a', 30), ('b', 60)]]
    rows = [
        dict(date='2026-12-18', plan=k, mrr_usd=v, paying_subs=3, run_id='r', computed_at='t')
        for k, v in [('a', 60), ('b', 30)]
    ]
    result = loader.fill_capture_gap(rows, lambda *a, **kw: json.dumps(previous))
    assert [r['mrr_usd'] for r in result[2:]] == [40, 50, 50, 40]
    for row in result[2:]:
        assert row.get('paying_subs') is None and row['snapshot_date'] is None
        assert row['run_id'].startswith('estimate_')


def test_missing_receipt_uses_previous_measurement_only():
    loader = load("load_bigquery")
    rows = [dict(date='2026-12-06', usd=99)]
    loader.apply_receipts(rows, {'2026-12-05': 4, '2026-12-07': 8})
    assert rows[0]['usd'] == 4 and rows[0]['status'] == 'estimate'
    assert '2026-12-05' in rows[0]['note']
    with pytest.raises(ValueError):
        loader.apply_receipts(rows, {})


def test_capture_survives_plan_entry_and_exit_across_gap():
    loader = load('load_bigquery')
    prior = [dict(date='2026-12-15', plan='leaving', mrr_usd=12)]
    capture = dict(date='2026-12-17', plan='new', mrr_usd=8, run_id='r', computed_at='t')
    rows = loader.fill_capture_gap([capture], lambda *a, **kw: json.dumps(prior))
    assert rows[0] == capture
    assert {r['plan']: r['mrr_usd'] for r in rows[1:]} == {'new': 4, 'leaving': 6}
    assert all(r['date'] == '2026-12-16' and r.get('paying_subs') is None for r in rows[1:])
