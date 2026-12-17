#!/usr/bin/env python3
"""Assemble settled company spend from the daily job's aggregate artifacts. No network."""

from __future__ import annotations

import argparse
from collections import defaultdict
import datetime as dt
import json
import math
import pathlib
import re
import sys

from mercury_costs import (
    CODING_PLAN_VENDORS,
    classify,
    coding_plan_rows,
    days,
    infra_rows,
    load_map,
    spend_saas_rows,
)
import finops_config
import load_mercury

HERE = pathlib.Path(__file__).resolve().parent
BASIS: pathlib.Path | None = None


def basis_path() -> pathlib.Path:
    return BASIS if BASIS is not None else finops_config.resolve('spend_basis.json')


def read(raw: pathlib.Path, filename: str, default=None):
    path = raw / filename
    return json.loads(path.read_text()) if path.exists() else default


def amount(value) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('non-finite spend')
    return result


# Dated one-off prod GCP charges (one_time_events.json) are a memo, outside both margins:
# the same rows the unit-cost classifier keeps out of every pool and every run rate.
ONE_TIME_LINE = 'gcp_one_time'
# Used only while a spend_basis.json projected before this line existed is still deployed;
# a basis that names the line decides its flags.
ONE_TIME_RULE = dict(in_all_in=False, in_margin_basis=False, basis_class='memo', class_rule=None)


def is_one_time(row: dict) -> bool:
    """bq --format=json writes BOOL as 'true'/'false'; artifacts pulled before the flag lack it."""
    return str(row.get('is_one_time', False)).lower() == 'true'


def line_rule(basis: dict, line: str) -> dict:
    if line == ONE_TIME_LINE and line not in basis['lines']:
        return ONE_TIME_RULE
    return basis['lines'][rule_key(basis, line)]


def rule_key(basis: dict, line: str) -> str:
    """Exact line rule, else the GCP usage or fixed-remainder pattern."""
    if line in basis['lines']:
        return line
    if line.startswith('gcp:'):
        return 'gcp:*:usage' if line.endswith(':usage') else 'gcp:*'
    raise KeyError('spend line %r has no basis rule' % line)


def slug(service: str) -> str:
    return 'gcp:' + re.sub(r'[^a-z0-9]+', '_', service.lower()).strip('_')


def month_days(month: str) -> int:
    first = dt.date.fromisoformat(month + '-01')
    nxt = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return (nxt - first).days


def next_month(month: str) -> str:
    first = dt.date.fromisoformat(month + '-01')
    return (first.replace(day=28) + dt.timedelta(days=4)).strftime('%Y-%m')


# Pinecone usage-export unit price, GCP us-central1 (evidence 2026-11-02-pinecone-cost.md:
# "$16 per million RU and $4 per million WU ... storage $0.000452 per GB-hour").
# Writes and storage have no Prometheus series in this repo, so they stay on the
# invoice fallback whenever read-unit telemetry is absent or not positive.
PINECONE_USD_PER_MILLION_RU = 16
PINECONE_GMP_READ_UNITS_SERIES = 'd_gmp_pinecone_read_units'
PINECONE_LOCAL_READ_UNITS_SERIES = 'd_pinecone_read_units'


def _parse_daily_units_entry(entry: dict | None) -> tuple[bool, dict[str, float]]:
    """Parse one `pull_prometheus.py` daily entry into (ok, {usage_day: positive_units})."""
    result = entry.get('result') if isinstance(entry, dict) else None
    if not isinstance(result, dict) or result.get('status') != 'success':
        return False, {}
    data = result.get('data')
    series = data.get('result') if isinstance(data, dict) else None
    if not isinstance(series, list):
        return False, {}
    totals: dict[str, float] = {}
    for item in series:
        values = item.get('values') if isinstance(item, dict) else None
        if not isinstance(values, list):
            continue
        for sample in values:
            if not isinstance(sample, (list, tuple)) or len(sample) < 2:
                continue
            try:
                units = float(sample[1])
                stamp = int(float(sample[0]))
                day = (dt.datetime.fromtimestamp(stamp, dt.timezone.utc) - dt.timedelta(days=1)).date().isoformat()
            except (TypeError, ValueError, OSError, OverflowError):
                continue
            if not math.isfinite(units) or units <= 0:
                continue
            totals[day] = totals.get(day, 0.0) + units
    return True, {day: units for day, units in totals.items() if units > 0 and math.isfinite(units)}


def pinecone_read_units_by_day(prom: dict | None) -> dict[str, float]:
    """Positive daily read units combining disjoint Cloud Run (GMP) and GKE (local) series.

    Cloud Run holds the primary Pinecone query volume and exports only to GMP
    (`d_gmp_pinecone_read_units`, cluster="__run__"). Fail closed to {} whenever the GMP
    Cloud Run query is missing or errored so a partial local-only series never replaces
    the invoice carry with a fraction of real usage. When GMP succeeds (`status="success"`),
    sum both GMP Cloud Run units and any disjoint local GKE units (`cluster!="__run__"`),
    including GKE-only days where GMP legitimately reported zero units.
    """
    if not isinstance(prom, dict):
        return {}
    daily = prom.get('daily')
    if not isinstance(daily, dict):
        return {}
    gmp_ok, gmp_totals = _parse_daily_units_entry(daily.get(PINECONE_GMP_READ_UNITS_SERIES))
    if not gmp_ok:
        return {}
    local_ok, local_totals = _parse_daily_units_entry(daily.get(PINECONE_LOCAL_READ_UNITS_SERIES))
    combined = dict(gmp_totals)
    if local_ok:
        for day, units in local_totals.items():
            combined[day] = combined.get(day, 0.0) + units
    return combined


def pinecone_usage_price(units: float) -> tuple[float, str]:
    """Read units x the usage-export contract rate. `units` must be finite and positive."""
    usd = units * PINECONE_USD_PER_MILLION_RU / 1_000_000
    return usd, 'prometheus omi_pinecone_read_units_total x $16/million RU'


def pinecone_day(day: str, cash: dict[str, float], end: str) -> tuple[float, str] | None:
    """Pinecone usage for `day`: the invoice that covers its month ÷ that month's days.

    Pinecone bills monthly usage in arrears (the card charge lands early the next
    month). The covering invoice is the Pinecone cash in the following calendar
    month; until it posts, the latest earlier invoice ÷ the days of the month it
    covers is the interim (ruling (i), 2026-11-28; reconciled when the invoice lands).
    """
    month = day[:7]
    by_month = defaultdict(float)
    for d, usd in cash.items():
        by_month[d[:7]] += usd
    covering = next_month(month)
    # The covering invoice counts only once its month is in the cash window.
    if covering <= end[:7] and by_month.get(covering, 0) > 0:
        return by_month[covering] / month_days(month), 'invoice %s / %d days of %s' % (
            covering,
            month_days(month),
            month,
        )
    # Only an invoice posted by the day's own month (so covering an earlier month) can be the
    # interim; a later invoice covers a later month.
    paid = sorted(m for m, usd in by_month.items() if usd > 0 and m <= min(end[:7], month))
    if not paid:
        return None
    latest = paid[-1]
    usage_month = (dt.date.fromisoformat(latest + '-01') - dt.timedelta(days=1)).strftime('%Y-%m')
    return (
        by_month[latest] / month_days(usage_month),
        'interim: invoice %s / %d days of %s until the %s invoice posts'
        % (latest, month_days(usage_month), usage_month, covering),
    )


SAAS_CLASSES = ('product_runtime', 'engineering_tooling', 'unknown', 'company_overhead')
RUN_RATE_DAYS = 30.4375  # mercury_costs.DAYS_PER_MONTH: the run-rate divisor of saas_tooling


def one_time_day(rule: dict, day: str) -> float:
    """Run rate the SaaS ledger carries on `day` for the listed one-time charges (ruling 18).

    annual = cash / 12 / 30.4375 for 12 months from posting; monthly = cash / 30.4375 for the
    30 posted days. Same rule as the margin producer's method.one_time_day.
    """
    d = dt.date.fromisoformat(day)
    total = 0.0
    for ch in rule.get('charges') or []:
        posted, usd = dt.date.fromisoformat(ch['posted']), amount(ch['usd'])
        if d < posted:
            continue
        if ch['ledger'] == 'annual':
            try:
                anniversary = posted.replace(year=posted.year + 1)
            except ValueError:
                anniversary = posted.replace(year=posted.year + 1, day=28)
            total += usd / 12 / RUN_RATE_DAYS if d < anniversary else 0.0
        elif ch['ledger'] == 'monthly':
            total += usd / RUN_RATE_DAYS if (d - posted).days <= 29 else 0.0
        else:
            raise ValueError('one-time charge ledger must be annual or monthly')
    return total


def saas_split(rule: dict, day: str, saas_total: float, posthog_bank: float) -> dict | None:
    """Split the Mercury SaaS run rate into the ruled classes (ruling 18, R4, 2026-11-22 shares).

    PostHog is its own product-runtime line at its bank run rate; the listed one-time charges
    leave all-in as a memo; the recurring remainder splits by the dated class shares, with
    company overhead a memo. Pinecone is already outside saas_tooling (ruling i).
    """
    shares = {k: float(rule['shares'][k]) for k in SAAS_CLASSES}
    if abs(sum(shares.values()) - 1) > 1e-6:
        raise ValueError('SaaS class shares must sum to 1')
    # PostHog is outside saas_total (spend_saas_rows filters it before cadence detection), so
    # its bank rate is added once and never subtracted from other vendors' run rate.
    one_time = one_time_day(rule['one_time'], day) if rule['one_time'].get('exclude') else 0.0
    if one_time > saas_total + 0.01:
        return None  # the list and the aggregate disagree: unavailable, never a shifted split
    recurring = max(saas_total - one_time, 0.0)
    out = {'saas_' + k: recurring * shares[k] for k in SAAS_CLASSES}
    out['saas_posthog'] = posthog_bank
    out['saas_one_time'] = one_time
    return out


def split_coding_plans(split: dict, day: str, daily: float, coding_one_time: dict) -> None:
    """Move only the named recurring amount; listed one-time coding charges already sit in memo."""
    recurring = round(max(0.0, daily - one_time_day(coding_one_time, day)), 2)
    engineering = split["saas_engineering_tooling"]
    if recurring > engineering:
        sys.stderr.write(f"WARNING: SaaS coding-plan classification unavailable for {day}: exceeds engineering split\n")
        return
    split["saas_engineering_tooling"] = engineering - recurring
    split["saas_coding_plans"] = recurring


def assemble(
    raw: pathlib.Path,
    out: pathlib.Path,
    start: str,
    end: str,
    settled_through: str,
    basis: dict | None = None,
    mercury_rates: dict | None = None,
) -> dict:
    basis = basis or json.loads(basis_path().read_text())
    dates = [day for day in days(start, end) if day <= settled_through]
    rows, detail = [], []
    scopes = defaultdict(set)

    def add(day, line, source, status, usd, note='', **flags):
        if day > settled_through:
            return
        rule = line_rule(basis, line)
        rows.append(
            dict(
                date=day,
                line=line,
                source=source,
                status=status,
                usd=amount(usd),
                **{k: rule[k] for k in ('in_all_in', 'in_margin_basis', 'basis_class')},
                basis_version=basis['version'],
                note=note,
                inputs_settled=True,
            )
        )
        rows[-1].update(flags)
        scopes[source].add(day)

    # Full service/SKU export, never the truncated top-resource extract.
    gcp = read(raw, 'gcp_day_service_sku.json')
    if gcp is not None:
        usage = read(raw, 'gcp_day_margin_class.json')
        if usage is None:
            raise ValueError('GCP usage split (gcp_day_margin_class.json) is required with the billing export')
        scopes['billing_export'].update(dates)
        totals = defaultdict(float)
        sku_totals = defaultdict(float)
        prod_total = defaultdict(float)
        one_time_sku = defaultdict(float)
        for r in gcp:
            day = r['usage_day']
            if day not in dates:
                continue
            dev = r['project_id'] != 'based-hardware'
            service, sku = r['service'], r['sku']
            if dev:
                line = 'gcp_dev'  # already a memo; a one-time match never moves it twice
            elif is_one_time(r):
                line = ONE_TIME_LINE
                one_time_sku[day] += amount(r['net'])
            elif service == 'Vertex AI':
                line = (
                    'gcp_vertex_provisioned_throughput'
                    if sku.startswith('Vertex AI: Provisioned Throughput')
                    else 'gcp_vertex_ai'
                )
            elif service == 'Gemini API':
                line = 'gcp_gemini_api'
            else:
                line = slug(service)
            totals[day, line] += amount(r['net'])
            if not dev:
                prod_total[day] += amount(r['net'])
            sku_totals[day, 'dev' if dev else 'prod', service, sku] += amount(r['net'])
        # Move each prod service's usage SKUs into its variable `gcp:<group>:usage` line;
        # the service line keeps the fixed remainder. Both artifacts come from the same
        # export window, so their prod totals must agree. One-time rows already sit in
        # gcp_one_time (above) and stay out of both the usage and the fixed remainder.
        class_total = defaultdict(float)
        one_time_class = defaultdict(float)
        for r in usage:
            day = r['usage_day']
            if day not in dates or r['project_class'] != 'prod':
                continue
            usd = amount(r['net'])
            class_total[day] += usd
            if is_one_time(r):
                one_time_class[day] += usd
                continue
            if str(r['usage_variable']).lower() != 'true':
                continue
            if r['service'] in ('Vertex AI', 'Gemini API'):
                raise ValueError('Vertex/Gemini cost is never a GCP usage-split row')
            totals[day, 'gcp:%s:usage' % r['margin_group']] += usd
            totals[day, slug(r['service'])] -= usd
        for day in set(prod_total) | set(class_total):
            if abs(prod_total[day] - class_total[day]) > 0.05:
                raise ValueError(
                    'GCP usage split %s: %.2f != service total %.2f' % (day, class_total[day], prod_total[day])
                )
        # Both artifacts must flag the same one-time rows, or the fixed remainder absorbs
        # the difference (e.g. one artifact pulled before is_one_time existed).
        for day in set(one_time_sku) | set(one_time_class):
            if abs(one_time_sku[day] - one_time_class[day]) > 0.05:
                raise ValueError(
                    'GCP one-time split %s: usage split %.2f != service/SKU %.2f'
                    % (day, one_time_class[day], one_time_sku[day])
                )
        for (day, line), usd in sorted(totals.items()):
            if line.endswith(':usage'):
                note = 'usage SKUs (billing export); rule in pull_gcp.MARGIN_CLASS_SQL'
            elif line.startswith('gcp:'):
                note = 'fixed remainder of the service after its usage SKUs'
            elif line.endswith('throughput'):
                note = 'prepaid 1-yr Provisioned Throughput fee; memo, outside both margins (ruling a)'
            elif line == 'gcp_dev':
                note = 'development project; memo'
            elif line == ONE_TIME_LINE:
                note = 'dated one-off prod charges matched by one_time_events.json; memo, outside both margins'
            else:
                note = ''
            add(day, line, 'billing_export', 'billed', usd, note)
        detail = [
            dict(date=d, project_class=p, service=s, sku=k, usd_net=v) for (d, p, s, k), v in sorted(sku_totals.items())
        ]

    for filename, line, source, label in (
        ('openai_cost_daily.json', 'llm_openai', 'openai_admin_api', 'end_time_iso'),
        ('anthropic_cost_daily.json', 'llm_anthropic_api', 'anthropic_admin_api', 'starting_at'),
    ):
        invoice = read(raw, filename)
        if invoice is None or invoice.get('status') == 'skipped':
            continue
        totals = defaultdict(float)
        if label == 'starting_at':
            totals.update({day: 0.0 for day in dates})  # successful zero cost_report
        for bucket in invoice['data']:
            day = bucket[label][:10]
            if label == 'end_time_iso':
                day = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
            if day in dates:
                totals[day] += sum(
                    amount(x['amount']['value'] if label == 'end_time_iso' else x['amount_usd'])
                    for x in bucket['results']
                )
        for day, usd in sorted(totals.items()):
            add(day, line, source, 'measured', usd)

    stt = read(raw, 'stt_vendor_cost_daily.json', {})
    for vendor, source in (('soniox', 'soniox_usage_api'), ('deepgram', 'deepgram_billing_api')):
        for day, usd in stt.get('providers', {}).get(vendor, {}).items():
            if day in dates:
                add(day, 'stt_' + vendor, source, 'measured', usd)

    modelled = read(raw, 'stt_modulate_modelled_daily.json', {})
    # A successful modelled artifact may have holes. Replace the run window,
    # including holes, so a vanished series never leaves a stale estimate behind.
    # The model is a labelled cross-check (memo) since ruling (f); spend is the run rate.
    scopes['prometheus'].update(dates)
    if modelled.get('status') == 'ready':
        for r in modelled['rows']:
            if r['date'] in dates:
                add(
                    r['date'],
                    'stt_modulate_modelled',
                    'prometheus',
                    'estimate',
                    r['usd'],
                    'measured volume x contract price; cross-check only',
                )

    # The rate_card source (the old configured Pinecone $/day) is retired: own its
    # window so earlier runs' rows are replaced by nothing.
    scopes['rate_card'].update(dates)  # and every Mercury-priced date, below

    config = load_map()
    cash = load_mercury.ready_snapshot(raw, config)
    if cash is not None:
        # Every Mercury-derived line needs the full 30 posted days before it (SaaS and
        # infra run rates, PostHog, the prepaid run rates). Days at the head of the cash
        # window cannot be priced from this snapshot, so this run neither writes nor
        # replaces them: their rows stay from the run whose window last covered them.
        window = [
            d
            for d in days(cash['start'], cash['end'])
            if d <= settled_through and (dt.date.fromisoformat(d) - dt.timedelta(days=29)).isoformat() >= cash['start']
        ]
        scopes['mercury'].update(window)
        # The retired rate-card Pinecone row must never sit beside the Mercury Pinecone line.
        scopes['rate_card'].update(window)
        by_vendor = defaultdict(float)
        for r in cash['rows']:
            by_vendor[r['date'], r['vendor']] += amount(r['amount_usd'])
        # The loader supplies the exact rates it just computed with retained annual
        # history. Offline assembly derives the same rates from the raw window alone.
        rates = mercury_rates or {
            'saas': spend_saas_rows(cash['rows'], window, config),
            'coding_plans': coding_plan_rows(cash['rows'], window, config),
            'infra': infra_rows(cash['rows'], window, config),
        }
        saas_rule = basis['adjustments']['saas_classes']
        one_time = saas_rule['one_time']
        coding_one_time = {
            **one_time,
            'charges': [
                charge
                for charge in one_time['charges']
                if one_time.get('exclude')
                and classify({'kind': 'cardPayment', 'counterpartyName': charge['merchant']}, config)[0]
                in CODING_PLAN_VENDORS
            ],
        }
        coding_rates = {
            r['date']: amount(r['amount_usd'])
            for r in rates.get('coding_plans', [])
            if r['coverage_days'] == 30 and r['inputs_complete']
        }
        for kind in ('saas', 'infra'):
            for r in rates[kind]:
                if r['date'] not in window or r['coverage_days'] < 30 or not r['inputs_complete']:
                    continue  # no partial-window zero or undercount dressed as measured
                note = 'Mercury run rate; annual_history_complete=%s; inputs_complete=%s' % (
                    r['annual_history_complete'],
                    r['inputs_complete'],
                )
                if kind == 'infra':
                    add(r['date'], 'infra_non_gcp', 'mercury', 'measured', r['amount_usd'], note)
                    continue
                day = r['date']
                trailing = days((dt.date.fromisoformat(day) - dt.timedelta(days=29)).isoformat(), day)
                posthog = sum(by_vendor[d, 'posthog'] for d in trailing) / RUN_RATE_DAYS
                split = saas_split(saas_rule, day, amount(r['amount_usd']), posthog)
                if split is None:
                    sys.stderr.write('WARNING: SaaS class split unavailable for %s (one-time list > run rate)\n' % day)
                    continue
                if day in coding_rates:
                    split_coding_plans(split, day, coding_rates[day], coding_one_time)
                for line, usd in split.items():
                    add(
                        day,
                        line,
                        'mercury',
                        'measured' if line == 'saas_posthog' else 'estimate',
                        usd,
                        note + '; class split %s (shares as of %s)' % (line, saas_rule['shares']['as_of']),
                    )
        prepaid = basis['adjustments']['prepaid_run_rate']
        run_days = int(prepaid['days'])
        pinecone_cash = {d: by_vendor[d, 'pinecone'] for d in days(cash['start'], cash['end'])}
        # Pinecone uses one canonical source ('pinecone') so GMP+GKE RU pricing and
        # monthly invoice reconciliation can never double-count the same day under two
        # sources or disturb `source='prometheus'` Modulate rows. Closed months take the
        # posted covering invoice; every open-month day in `window` takes measured RU
        # ($16/M, pulled across the full open month by pull_prometheus.py) when positive,
        # falling back to interim invoice carry whenever RU telemetry is absent.
        pinecone_units = pinecone_read_units_by_day(read(raw, 'prom_stt_7d.json'))
        for day in window:
            # Memo cash: tooling and seats, outside both margins (rulings b, c).
            for vendor, line in (('anthropic', 'saas_anthropic_seats'), ('xai', 'xai'), ('replicate', 'replicate')):
                add(day, line, 'mercury', 'measured', by_vendor[day, vendor], 'cash; memo')
            # Prepaid vendors without a usage feed: trailing cash run rate, never
            # the payment day's cash (ruling f).
            trailing = days((dt.date.fromisoformat(day) - dt.timedelta(days=run_days - 1)).isoformat(), day)
            if trailing[0] >= cash['start']:  # run_days <= 30: always true inside the window
                for vendor, line in prepaid['vendors'].items():
                    add(
                        day,
                        line,
                        'mercury',
                        'estimate',
                        sum(by_vendor[d, vendor] for d in trailing) / run_days,
                        '%d-day Mercury cash run rate (prepaid, no usage feed)' % run_days,
                    )
            priced = pinecone_day(day, pinecone_cash, cash['end'])
            is_settled_invoice = priced is not None and not priced[1].startswith('interim:')
            if is_settled_invoice:
                add(day, 'pinecone', 'pinecone', 'measured', priced[0], priced[1])
            else:
                units = pinecone_units.get(day, 0.0)
                if units > 0:
                    ru_priced = pinecone_usage_price(units)
                    add(day, 'pinecone', 'pinecone', 'measured', ru_priced[0], ru_priced[1])
                elif priced is not None:
                    add(day, 'pinecone', 'pinecone', 'estimate', priced[0], priced[1])

    fees = read(raw, 'stripe_fee_daily.json', {})
    if fees.get('status') == 'ready':
        # Own the whole window: the retired all-fees and rate x MRR rows are replaced.
        scopes['stripe_api'].update(dates)
        by_day = {r['date']: r for r in fees['rows']}
        for day in dates:
            r = by_day.get(day)
            if r is None or 'subscription_fee_usd' not in r:
                continue  # no charge-type split for the day: unavailable, never a guess
            recognized = r.get('subscription_fee_recognized_usd')
            add(
                day,
                'stripe_fees_subscription',
                'stripe_api',
                'measured',
                r['subscription_fee_usd'] if recognized is None else recognized,
                'fees on subscription-invoice charges plus Stripe Billing fees (ruling g), '
                + (
                    'on the charge day (invoice periods unavailable)'
                    if recognized is None
                    else 'spread over the billing period each charge paid for, the MRR basis (David 2026-12-04)'
                ),
            )
            add(
                day,
                'stripe_fees_other',
                'stripe_api',
                'measured',
                amount(r['fee_usd']) - amount(r['subscription_fee_usd']),
                'fees on non-subscription charges and other Stripe fees; non-software memo',
            )

    keys = [(r['date'], r['line'], r['source'], r['status']) for r in rows]
    if len(keys) != len(set(keys)):
        raise ValueError('duplicate spend key')
    artifact = dict(
        rows=sorted(rows, key=lambda r: (r['date'], r['source'], r['line'], r['status'])),
        scopes={s: sorted(ds) for s, ds in sorted(scopes.items()) if ds},
        frontier=settled_through,
        modelled_window=dates,
    )
    out.mkdir(parents=True, exist_ok=True)
    (out / 'spend_daily.json').write_text(json.dumps(artifact, indent=1) + '\n')
    (out / 'spend_daily_gcp_sku.json').write_text(json.dumps(detail, indent=1) + '\n')
    return artifact


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('raw', type=pathlib.Path)
    parser.add_argument('out', type=pathlib.Path)
    parser.add_argument('start')
    parser.add_argument('end')
    parser.add_argument('--settled-through', required=True)
    args = parser.parse_args()
    assemble(args.raw, args.out, args.start, args.end, args.settled_through)


if __name__ == '__main__':
    main()
