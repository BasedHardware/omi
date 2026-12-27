#!/usr/bin/env python3
"""Generate the queue flow recording groups and scoped Grafana alerts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

from config.queue_flow import HOLDS
from paging.queue_routes import QUEUE_SILENT_UIDS
from scripts.redis_pager_route import TELEGRAM_RECEIVER
from scripts.queue_flow_rules import PROJECT, flow_alerts, recording_rules, _stock

MONITORING = ROOT / 'backend' / 'charts' / 'monitoring'
SPLIT_PATH = MONITORING / 'alerts' / 'batch-census.json'
COMBINED_PATH = MONITORING / 'alert-rules.json'
FOLDER_UID = 'betdycdziadc0e'
RULE_GROUP = 'Batch stuck-state census'
RUNBOOK = 'backend/docs/runbooks/batch-stuck-census.md'
DASHBOARD_UID = 'omi-batch-stuck-census'
DASHBOARD_URL = f'https://monitor.omi.me/d/{DASHBOARD_UID}'
# An age reading is only useful while its own observation is fresh. The
# scheduler runs every ten minutes; thirty minutes leaves two missed runs.
FRESH_SECONDS = 1800
SNAPSHOT_FRESH_SECONDS = 15 * 60
BLIND_UID = 'omi-census-stocks-blind'
SNAPSHOT_BLIND_UID = 'omi-census-snapshot-blind'
QUEUE_SILENT_REVIEW_BY = '2026-12-23'


def _query(ref_id: str, expr: str) -> dict:
    return {
        'refId': ref_id,
        'queryType': '',
        'relativeTimeRange': {'from': 900, 'to': 0},
        'datasourceUid': 'prometheus',
        'model': {
            'datasource': {'type': 'prometheus', 'uid': 'prometheus'},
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
    rule['data'][0]['datasourceUid'] = 'gmp-cloud-run'
    rule['data'][0]['model']['datasource']['uid'] = 'gmp-cloud-run'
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
    link_age = paid_age.replace('paid_oldest', 'link_oldest')
    link_clock = paid_clock.replace('paid_observed', 'link_observed')
    link_review = _blind_rule(
        'omi-cap-link-review',
        'Held source link needs review after seven days',
        f'max({link_age} and (time() - {link_clock} < 1800))',
        'The retained source rotation has an unresolved conversation link at least seven days old.',
        threshold=7 * 86400,
        pending='1m',
    )
    link_review['noDataState'] = 'OK'
    link_review['data'][0]['datasourceUid'] = 'gmp-cloud-run'
    link_review['data'][0]['model']['datasource']['uid'] = 'gmp-cloud-run'
    link_review['labels'].update(queue='cap_hold', severity='warning')
    link_review['notification_settings'].update(group_wait='5m', group_interval='1h', repeat_interval='24h')
    link_review['annotations'].update(
        scope='Unresolved upload links in current and last complete retained-source rotations.',
        user_impact='A pending link can defer application of an earlier owner request.',
        verification='Check the last complete rotation, oldest unresolved age and daily lookup attempts.',
        safe_next_action='Request a manual review. Never treat age or incomplete linkage as authority to erase.',
    )
    rendered.append(link_review)
    rotation_age = paid_age.replace('paid_oldest', 'retained_rotation')
    rotation_clock = paid_clock.replace('paid_observed', 'retained_rotation_observed')
    rotation = _blind_rule(
        'omi-cap-rotation-age',
        'Held source rotation older than one day',
        f'max({rotation_age} and (time() - {rotation_clock} < 1800))',
        'The retained source cursor has not finished its open rotation within one day.',
        threshold=86400,
        pending='5m',
    )
    rotation['noDataState'] = 'OK'
    rotation['data'][0]['datasourceUid'] = 'gmp-cloud-run'
    rotation['data'][0]['model']['datasource']['uid'] = 'gmp-cloud-run'
    rotation['labels'].update(queue='cap_hold', severity='warning')
    rotation['notification_settings'].update(group_wait='5m', group_interval='1h', repeat_interval='24h')
    rotation['annotations'].update(
        scope='Dated retained sources with a recently observed cursor.',
        user_impact='A slow rotation can delay owner requests and link verification.',
        verification='Check index readiness, visits, deferred checks and sweep duration.',
        safe_next_action='Check the read budget before changing capacity. Preserve the cursor and hold checks.',
    )
    rendered.append(rotation)
    snapshot_blind = _blind_rule(
        SNAPSHOT_BLIND_UID,
        'Batch stuck-state census has not completed',
        '(time() - max(omi_batch_pipeline_census_snapshot_timestamp_seconds)) or vector(1e9)',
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
    rendered.append(
        _blind_rule(
            BLIND_UID,
            'Batch stuck-state census is missing stocks',
            '(max(omi_batch_pipeline_census_registered_stocks) or vector(0)) '
            '- count(count by (machine, state) (omi_batch_pipeline_census_state_observed_at_seconds '
            f'> (time() - {FRESH_SECONDS})))',
            'One or more registered stocks has no fresh observation; its count and age are unmeasured.',
        )
    )
    return rendered


def render() -> str:
    return json.dumps(rules(), indent=2, ensure_ascii=False) + '\n'


def check() -> int:
    expected = {rule['uid']: rule for rule in rules()}
    split = {rule['uid']: rule for rule in json.loads(SPLIT_PATH.read_text())}
    combined = {rule['uid']: rule for rule in json.loads(COMBINED_PATH.read_text())}
    problems = []
    if json.loads(RECORDING_PATH.read_text()) != recording_rules():
        problems.append('queue-flow recording rules differ')
    if any(uid.startswith('omi-census-age-') for uid in combined):
        problems.append('combined export still contains an old census age alarm')
    if split != expected:
        problems.append(f'{SPLIT_PATH.relative_to(ROOT)} does not match the registry')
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
    RECORDING_PATH.write_text(json.dumps(recording_rules(), indent=2) + '\n')
    SPLIT_PATH.write_text(render())
    from scripts.provision_monitoring_alerts import regenerate_export

    regenerate_export(COMBINED_PATH)
    print(f'Regenerated {len(rules())} census alert rules and the combined export')
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='rewrite the split and combined alert exports')
    arguments = parser.parse_args()
    raise SystemExit(write() if arguments.write else check())
