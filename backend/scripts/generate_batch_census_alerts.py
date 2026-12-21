#!/usr/bin/env python3
"""Generate the queue flow recording groups and scoped Grafana alerts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

from config.batch_census import ENTRIES, CensusEntry
from config.queue_flow import HOLDS
from paging.queue_routes import QUEUE_SILENT_UIDS
from scripts.census_age_retirement import reviewed
from scripts.redis_pager_route import TELEGRAM_RECEIVER
from scripts.queue_flow_rules import PROJECT, flow_alerts, recording_rules, _stock

MONITORING = ROOT / 'backend' / 'charts' / 'monitoring'
SPLIT_PATH = MONITORING / 'alerts' / 'batch-census.json'
AGE_PATH = MONITORING / 'alerts' / 'batch-census-age.json'
DASHBOARD_PATH = MONITORING / 'dashboards/general/batch-stuck-census.json'
AGE_GAPS_PANEL = 231
COMBINED_PATH = MONITORING / 'alert-rules.json'
FOLDER_UID = 'betdycdziadc0e'
RULE_GROUP = 'Batch stuck-state census'
RUNBOOK = 'backend/docs/runbooks/batch-stuck-census.md'
DASHBOARD_UID = 'omi-batch-stuck-census'
DASHBOARD_URL = f'https://monitor.omi.me/d/{DASHBOARD_UID}'
# An age reading is only useful while its own observation is fresh. The
# scheduler runs every ten minutes; thirty minutes leaves two missed runs.
CENSUS = (
    '{project_id="based-hardware",location="us-central1",cluster="__run__",'
    'job="omi-cloud-run-application-metrics",namespace="backend-sync"}'
)
FRESH_SECONDS = 1800
SNAPSHOT_FRESH_SECONDS = 15 * 60
BLIND_UID = 'omi-census-stocks-blind'
SNAPSHOT_BLIND_UID = 'omi-census-snapshot-blind'
QUEUE_SILENT_REVIEW_BY = '2026-12-23'


# Grafana rejects a UID longer than 40 characters at create time.
MACHINE_TAGS = {
    'batch': 'b',
    'batch_projection': 'p',
    'batch_recovery': 'r',
    'provider_outbox': 'po',
    'memory_outbox': 'mo',
    'enrichment_outbox': 'eo',
    'speaker_outbox': 'so',
    'cap_hold': 'ch',
    'pipeline_ledger': 'pl',
}

# One sentence per family explains the human consequence of a stuck stock.
IMPACT = {
    'batch': 'A recorded unit is not progressing through the batch pipeline, so its conversation may never appear.',
    'batch_projection': 'A committed transcript has not been projected, so the user cannot see that conversation yet.',
    'batch_recovery': 'A recovery attempt is stalled, leaving a unit neither recovered nor terminated.',
    'provider_outbox': 'A provider-STT obligation is not being delivered, so its audio waits without a result.',
    'memory_outbox': 'A memory write is waiting, so a fact the user recorded is not searchable or applied.',
    'enrichment_outbox': 'A conversation enrichment obligation is waiting, so its summary or notepad result is late.',
    'speaker_outbox': 'The speaker final pass is waiting, so a conversation may keep unlabeled speakers.',
    'cap_hold': 'Held audio is not advancing, so that recording is not being transcribed.',
    'pipeline_ledger': 'A capture is stuck in the live ledger between admission and its terminal projection.',
}


def _age_rule(entry: CensusEntry) -> dict:
    threshold = int(entry.age_alarm_seconds or 0)
    uid = f'omi-census-age-{MACHINE_TAGS[entry.machine]}-{entry.state}'
    selector = CENSUS[:-1] + f',machine="{entry.machine}",state="{entry.state}"}}'
    # Age and freshness must come from the same source, and only from the
    # newest snapshot. `A and B` matches on the full label set, so a stale
    # replica's retained age can never borrow a newer replica's observation
    # (the failure the batch-timeliness rules already guard against).
    age_expr = (
        f'max((omi_batch_pipeline_census_state_oldest_age_seconds{selector} >= 0) and '
        f'(omi_batch_pipeline_census_state_observed_at_seconds{selector} == scalar(max('
        f'omi_batch_pipeline_census_state_observed_at_seconds{selector}))) and '
        f'(time() - omi_batch_pipeline_census_state_observed_at_seconds{selector} < {FRESH_SECONDS}))'
    )
    severity = entry.age_alarm_severity or 'warning'
    tier = 'page' if severity == 'critical' else 'agent'
    return {
        'uid': uid,
        'orgID': 1,
        'folderUID': FOLDER_UID,
        'ruleGroup': RULE_GROUP,
        'title': f'Batch {entry.machine} {entry.state}: oldest row older than {threshold}s',
        'condition': 'C',
        'data': [
            _query('A', age_expr),
            _math('B', f'$A > {threshold}'),
            _reduce('C', 'B'),
        ],
        'updated': '2026-11-14T00:00:00Z',
        'noDataState': 'KeepLast',
        'execErrState': 'KeepLast',
        'for': '10m',
        'keep_firing_for': '0s',
        'annotations': {
            'summary': f'The oldest {entry.machine} {entry.state} row is older than {threshold}s with a fresh census sample.',
            'user_impact': IMPACT[entry.machine],
            'scope': (
                'Exact count and one oldest-clock projection over the registered stock; no document content, '
                'transcript, audio reference, uid or email is read. Age is measured from '
                f'{entry.clock or "no clock"}{"" if entry.clock_verified else " (unverified clock)"}.'
            ),
            'verification': (
                f'Open {DASHBOARD_URL} and read the {entry.machine}:{entry.state} count and oldest age; '
                'confirm omi_batch_pipeline_census_state_observed_at_seconds for that state is newer than '
                f'{FRESH_SECONDS}s. Check Age data gaps. Missing, stale or -1 ages leave the prior decision in effect.'
            ),
            'safe_next_action': (
                'Follow backend/docs/runbooks/batch-stuck-census.md for this state; never delete staged audio, '
                'held content or a lease by hand. Silence only a broken sample, never a real breach.'
            ),
            'dashboard_url': DASHBOARD_URL,
            'runbook': RUNBOOK,
            'threshold': f'oldest age > {threshold}s from the newest, fresh (<{FRESH_SECONDS}s) census source, for 10m',
        },
        'labels': {
            'alert_identity': uid,
            'component': 'batch-census',
            'impact': 'product',
            'severity': severity,
            'tier': tier,
            'audience': 'human' if tier == 'page' else 'agent',
            'instatus_component': 'speech-processing',
            'owner': 'batch-pipeline',
        },
        'isPaused': False,
        'notification_settings': {
            'receiver': 'Omi - Services Alerting (Telegram)',
            'group_by': ['alertname'],
            'group_wait': '30s' if severity == 'critical' else '5m',
            'group_interval': '5m' if severity == 'critical' else '1h',
            'repeat_interval': '4h' if severity == 'critical' else '24h',
            'mute_time_intervals': [] if tier == 'page' else ['omi-tier-silent'],
        },
        'record': None,
    }


def _query(ref_id: str, expr: str) -> dict:
    return {
        'refId': ref_id,
        'queryType': '',
        'relativeTimeRange': {'from': 900, 'to': 0},
        'datasourceUid': 'gmp-cloud-run',
        'model': {
            'datasource': {'type': 'prometheus', 'uid': 'gmp-cloud-run'},
            'expr': expr,
            'instant': True,
            'intervalMs': 1000,
            'maxDataPoints': 43200,
            'refId': ref_id,
        },
    }


def _math(ref_id: str, expression: str) -> dict:
    return {
        'refId': ref_id,
        'queryType': '',
        'relativeTimeRange': {'from': 0, 'to': 0},
        'datasourceUid': '__expr__',
        'model': {
            'datasource': {'type': '__expr__', 'uid': '__expr__'},
            'expression': expression,
            'intervalMs': 1000,
            'maxDataPoints': 43200,
            'refId': ref_id,
            'type': 'math',
        },
    }


def _reduce(ref_id: str, expression: str) -> dict:
    return {
        'refId': ref_id,
        'queryType': '',
        'relativeTimeRange': {'from': 0, 'to': 0},
        'datasourceUid': '__expr__',
        'model': {
            'conditions': [
                {
                    'evaluator': {'params': [], 'type': 'gt'},
                    'operator': {'type': 'and'},
                    'query': {'params': [ref_id], 'type': 'query'},
                    'reducer': {'params': [], 'type': 'last'},
                    'type': 'query',
                }
            ],
            'datasource': {'type': '__expr__', 'uid': '__expr__'},
            'expression': expression,
            'intervalMs': 1000,
            'maxDataPoints': 43200,
            'reducer': 'last',
            'refId': ref_id,
            'type': 'reduce',
        },
    }


def _blind_rule(uid: str, title: str, expr: str, summary: str, *, threshold: int = 0, pending: str = '15m') -> dict:
    return {
        'uid': uid,
        'orgID': 1,
        'folderUID': FOLDER_UID,
        'ruleGroup': RULE_GROUP,
        'title': title,
        'condition': 'C',
        'data': [_query('A', expr), _math('B', f'$A > {threshold}'), _reduce('C', 'B')],
        'updated': '2026-11-14T00:00:00Z',
        'noDataState': 'Alerting',
        'execErrState': 'KeepLast',
        'for': pending,
        'keep_firing_for': '0s',
        'annotations': {
            'summary': summary,
            'user_impact': 'A stuck stock is unmeasurable, so nobody can tell whether users are waiting on it.',
            'scope': (
                'Completeness of the census itself, not of the pipeline. Every registered stock must report a '
                'fresh observation; an unregistered or failing stock must not read as a healthy zero.'
            ),
            'verification': (
                f'Open {DASHBOARD_URL}; compare omi_batch_pipeline_census_registered_stocks with the number of '
                'states reporting a fresh observation. Check the scheduled batch-stock-census run and its logs.'
            ),
            'safe_next_action': (
                'Fix the census sample (scheduler invocation, Firestore index, query error) before routing the '
                'missing stock through a manual count. Never widen the alarm instead of restoring the sample.'
            ),
            'dashboard_url': DASHBOARD_URL,
            'runbook': RUNBOOK,
        },
        'labels': {
            'alert_identity': uid,
            'component': 'batch-census',
            'impact': 'product',
            'severity': 'critical',
            'tier': 'page',
            'audience': 'human',
            'instatus_component': 'speech-processing',
            'owner': 'batch-pipeline',
        },
        'isPaused': False,
        'notification_settings': {
            'receiver': 'Omi - Services Alerting (Telegram)',
            'group_by': ['alertname'],
            'group_wait': '30s',
            'group_interval': '5m',
            'repeat_interval': '4h',
            'mute_time_intervals': [],
        },
        'record': None,
    }


def _flow_rule(uid, title, expr, summary, *, owner='goal-pipeline', critical=False):
    rule = _blind_rule(uid, title, expr, summary)
    rule['ruleGroup'] = 'Durable queue flow'
    rule['for'] = '1m'
    rule['noDataState'] = 'OK'
    rule['annotations'].update(
        scope='Production durable queue transitions, aggregated by logical queue.',
        user_impact='A queue or release decision needs its owner before more work accumulates.',
        verification='Compare admissions, completions, parked rows and fresh depth over the indicated window.',
        safe_next_action='Inspect the named queue and its consumer. Review holds with the owner before releasing work.',
    )
    rule['labels'].update(
        component='queue-flow',
        owner=owner,
        tier='page' if critical else 'agent',
        audience='human' if critical else 'agent',
        severity='critical' if critical else 'warning',
    )
    if critical:
        if uid in QUEUE_SILENT_UIDS:
            rule['labels'].update(tier='agent', audience='agent', severity='warning', owner='goal-pipeline')
            rule['labels'].pop('paging_target', None)
            rule['annotations'].update(
                owner='Pipeline',
                review_by=QUEUE_SILENT_REVIEW_BY,
                safe_next_action=(
                    rule['annotations']['safe_next_action']
                    + f' Keep this alert on the silent route until Pipeline reviews it by {QUEUE_SILENT_REVIEW_BY}.'
                ),
            )
            rule['notification_settings'].update(
                receiver=TELEGRAM_RECEIVER,
                group_wait='5m',
                group_interval='1h',
                repeat_interval='24h',
                mute_time_intervals=['omi-tier-silent'],
            )
        else:
            rule['labels']['paging_target'] = 'prod-queue-flow'
            rule['notification_settings']['receiver'] = 'Omi - Queue flow phone wake'
    else:
        rule['notification_settings']['receiver'] = TELEGRAM_RECEIVER
        rule['notification_settings'].update(
            group_wait='5m', group_interval='1h', repeat_interval='24h', mute_time_intervals=['omi-tier-silent']
        )
    return rule


def age_entries() -> list[CensusEntry]:
    # Account deletion has its own queue deadline.
    return [e for e in ENTRIES if e.age_alarm_seconds and e.key != 'privacy_late_erasure:account_deleted']


def age_gap_query() -> str:
    """Name every unreadable age even if the entire publisher disappears."""
    expected = ' or '.join(f'label_replace(vector(1), "stock", "{e.key}", "", "")' for e in age_entries())
    observed = f'omi_batch_pipeline_census_state_observed_at_seconds{CENSUS}'
    # Same full-label join as the individual alerts, grouped across stocks
    # for one dashboard request. The status bit is never an input to a page.
    valid = (
        f'(omi_batch_pipeline_census_state_oldest_age_seconds{CENSUS} >= 0) and '
        f'({observed} == on(machine, state) group_left() max by (machine, state) ({observed})) and '
        f'(time() - {observed} < {FRESH_SECONDS})'
    )
    return (
        f'(({expected}) unless on(stock) label_join({valid}, "stock", ":", "machine", "state")) '
        'or on() label_replace(vector(0), "stock", "All monitored stocks", "", "")'
    )


def age_rules() -> list[dict]:
    """Full migration only. The released census scope excludes these readers."""
    rendered = [_age_rule(entry) for entry in age_entries()]
    if {rule['uid'] for rule in rendered} != reviewed().keys():
        raise ValueError('census age readers differ from the reviewed live set')
    return rendered


def rules() -> list[dict]:
    descriptions = {
        'no-drain': 'Rows arrived but no row finished within the drain window.',
        'growth': 'Runnable net admissions in 24 hours exceed the absolute and relative floors.',
        'waste': 'Over half the visits made no progress in 6 hours, across at least 20 visits.',
        'silence': 'No input or fresh depth sample in twice the drain window.',
    }
    rendered = []
    for kind, threshold, owner, critical, names, expr in flow_alerts():
        suffix = '-page' if critical else ''
        uid = f'omi-flow-{kind}-{threshold}{suffix}'
        rendered.append(
            _flow_rule(
                uid,
                f'Queue {kind} ({threshold}{suffix})',
                expr,
                descriptions[kind],
                owner=owner,
                critical=critical,
            )
        )
    for hold in HOLDS:
        if hold.review_by is None:
            continue
        expr = f'time() - max(omi_queue_hold_review_by_seconds{{{PROJECT},cluster="__run__",namespace="backend-sync",hold="{hold.name}"}})'
        rendered.append(
            _flow_rule(
                f'omi-hold-{hold.name}',
                f'Review {hold.name} hold',
                expr,
                f'{hold.owner} should review the hold. Release path: {hold.release_path}',
                owner=hold.owner,
            )
        )
    account_age = _stock(
        'privacy_late_erasure',
        'privacy_late_erasure:account_deleted',
        'omi_batch_pipeline_census_state_oldest_age_seconds',
    )
    rendered.append(
        _flow_rule(
            'omi-erasure-account-deadline',
            'Account erasure older than 24 hours',
            f'({account_age}) > 86400',
            'An account deletion still owes late erasure.',
            critical=True,
        )
    )
    staged = _stock('batch_result_ready', 'batch:result_ready', 'omi_batch_pipeline_census_state_oldest_age_seconds')
    rendered.append(
        _flow_rule(
            'omi-staged-transcript-deadline',
            'Staged transcript approaching the 60-day lifecycle',
            f'({staged}) > 51 * 86400',
            'The oldest unpublished provider result is over 51 days old.',
            critical=True,
        )
    )
    rendered.append(
        _flow_rule(
            'omi-flow-allowance-refusals',
            'Over ten thousand new allowance holds per hour',
            'sum(omi_queue_window_rows{queue="batch_allowance",event="parked",window="1h"}) > 10000',
            'Over ten thousand rows entered an allowance hold in one hour.',
        )
    )
    rendered.append(
        _flow_rule(
            'omi-flow-enrichment-parked',
            'Enrichment holds growing above 20k per day',
            '(sum(omi_queue_window_rows{queue="enrichment_outbox",event="parked",window="24h"}) - (sum(omi_queue_window_rows{queue="enrichment_outbox",event="released",window="24h"}) or vector(0))) > 20000',
            'The enrichment owner has more than 20,000 additional held rows.',
        )
    )
    rendered.append(
        _flow_rule(
            'omi-flow-dead-letters',
            'Finalization dead letters above ten per hour',
            'sum(omi_queue_window_rows{queue="finalization_dead_letters",event="parked",window="1h"}) > 10',
            'More than ten actionable finalization jobs dead-lettered in the last hour.',
        )
    )
    rendered.append(
        _flow_rule(
            'omi-flow-enrichment-dispatch',
            'Enrichment dispatch at capacity for one hour',
            'sum(sum_over_time(cloudtasks_googleapis_com:queue_task_attempt_count{project_id="based-hardware",queue_id="enrichment"}[1h] offset 10m)) / 3600 > 22.5',
            'Average dispatch over one hour exceeded 90% of the 25/s limit.',
        )
    )
    rendered.append(
        _flow_rule(
            'omi-flow-cap-snapshot-stale',
            'Held-content snapshot older than 15 minutes',
            '(time() - max(omi_held_content_fleet_snapshot_timestamp_seconds{project_id="based-hardware",namespace="backend-sync"}) > 900) or absent(omi_held_content_fleet_snapshot_timestamp_seconds{project_id="based-hardware",namespace="backend-sync"})',
            'The paid redrive owner cannot verify held content.',
        )
    )
    # The fleet oldest age includes parked and free stock, so a paid hold can age
    # there without meaning anything. This rule reads the age the sweep actually
    # measured for an eligible paid owner. The sample rotates across owners, so it
    # is read with max_over_time; the observed-at clock stops a replica that
    # stopped sweeping from paging for a hold it has since drained.
    paid_age = 'omi_held_content_paid_oldest_age_seconds{project_id="based-hardware",cluster="__run__",namespace="backend-sync"}'
    paid_clock = 'omi_held_content_paid_observed_at_seconds{project_id="based-hardware",cluster="__run__",namespace="backend-sync"}'
    paid_hold_age = _flow_rule(
        'omi-flow-cap-paid-hold-age',
        'Actionable paid hold older than 24 hours',
        f'max(max_over_time({paid_age}[2h]) and (time() - max_over_time({paid_clock}[2h]) < 1800)) > 86400',
        'A paid owner has actionable held audio more than 24 hours old.',
        critical=True,
    )
    paid_hold_age['labels']['queue'] = 'cap_hold'
    paid_hold_age['annotations'].update(
        user_impact='A paid owner has waited over a day for processing.',
        scope='Fresh paid redrive samples only. Free and parked stock are excluded.',
        verification='Compare the paid sample age and observation clock with cap hold redrive outcomes.',
        safe_next_action='Check the paid redrive and release eligibility. Preserve consent and allowance gates.',
    )
    paid_hold_age['for'] = '10m'
    rendered.append(paid_hold_age)
    snapshot_blind = _blind_rule(
        SNAPSHOT_BLIND_UID,
        'Batch stuck-state census has not completed',
        f'(time() - max(omi_batch_pipeline_census_snapshot_timestamp_seconds{CENSUS})) or vector(1e9)',
        'No completed census pass in the last 15 minutes; the scheduled exporter is not running or failing.',
        threshold=SNAPSHOT_FRESH_SECONDS,
        pending='0s',
    )
    snapshot_blind['labels'].update(tier='agent', audience='agent', severity='warning', owner='goal-pipeline')
    snapshot_blind['annotations'].update(owner='Pipeline')
    snapshot_blind['notification_settings'].update(
        receiver=TELEGRAM_RECEIVER,
        group_wait='30s',
        group_interval='1h',
        repeat_interval='24h',
        mute_time_intervals=['omi-tier-silent'],
    )
    rendered.append(snapshot_blind)
    # Join both operands to the same completed pass, then use max to drop
    # replica labels before subtracting the unlabeled count. A missing
    # registry must reach Grafana's Alerting state, never a zero fallback.
    newest = f'topk(1, omi_batch_pipeline_census_snapshot_timestamp_seconds{CENSUS})'
    # A partial export can have a current clock without a usable stock.
    # publish() retains a failed stock's previous readings on the same
    # replica. Require its observation clock to equal the winning pass.
    # The producer uses -1 for a nonempty stock with no ageable clock.
    complete = (
        f'(omi_batch_pipeline_census_state_observed_at_seconds{CENSUS} > (time() - {FRESH_SECONDS})) '
        f'== ignoring(machine, state) group_left() {newest} '
        f'and (omi_batch_pipeline_census_state_units{CENSUS} >= 0) '
        f'and (omi_batch_pipeline_census_state_oldest_age_seconds{CENSUS} >= -1)'
    )
    rendered.append(
        _blind_rule(
            BLIND_UID,
            'Batch stuck-state census is missing stocks',
            f'max((omi_batch_pipeline_census_registered_stocks{CENSUS} > 0) and {newest}) '
            f'- count(count by (machine, state) ({complete}))',
            'One or more registered stocks has no fresh observation; its count and age are unmeasured.',
        )
    )
    return rendered


def render() -> str:
    return json.dumps(rules(), indent=2, ensure_ascii=False) + '\n'


def check() -> int:
    expected = {rule['uid']: rule for rule in rules() + age_rules()}
    combined = {rule['uid']: rule for rule in json.loads(COMBINED_PATH.read_text())}
    problems = []
    dashboard = json.loads(DASHBOARD_PATH.read_text())
    panel = next(p for p in dashboard['panels'] if p['id'] == AGE_GAPS_PANEL)
    if panel['targets'][0]['expr'] != age_gap_query():
        problems.append('census dashboard age gaps differ from monitored stocks')
    if json.loads(RECORDING_PATH.read_text()) != recording_rules():
        problems.append('queue-flow recording rules differ')
    for path, generated in ((SPLIT_PATH, rules()), (AGE_PATH, age_rules())):
        if json.loads(path.read_text()) != generated:
            problems.append(f'{path.relative_to(ROOT)} does not match the registry')
    missing = [uid for uid in expected if uid not in combined]
    different = [uid for uid in expected if uid in combined and combined[uid] != expected[uid]]
    if missing:
        problems.append(f'{COMBINED_PATH.relative_to(ROOT)} is missing {missing}')
    if different:
        problems.append(f'{COMBINED_PATH.relative_to(ROOT)} differs for {different}')
    if problems:
        print('ERROR: ' + '; '.join(problems))
        print('Run: python3 backend/scripts/generate_batch_census_alerts.py --write')
        return 1
    print(f'{len(expected)} census alert rules match the registry')
    return 0


RECORDING_PATH = MONITORING / 'queue-flow/recording-rules.json'


def write() -> int:
    dashboard = json.loads(DASHBOARD_PATH.read_text())
    panel = next(p for p in dashboard['panels'] if p['id'] == AGE_GAPS_PANEL)
    panel['targets'][0]['expr'] = age_gap_query()
    DASHBOARD_PATH.write_text(json.dumps(dashboard, indent=2) + '\n')
    RECORDING_PATH.write_text(json.dumps(recording_rules(), indent=2) + '\n')
    SPLIT_PATH.write_text(render())
    AGE_PATH.write_text(json.dumps(age_rules(), indent=2, ensure_ascii=False) + '\n')
    from scripts.provision_monitoring_alerts import regenerate_export

    regenerate_export(COMBINED_PATH)
    print(f'Regenerated {len(rules())} scoped and {len(age_rules())} age census alert rules and the combined export')
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='rewrite the split and combined alert exports')
    arguments = parser.parse_args()
    raise SystemExit(write() if arguments.write else check())
