"""PromQL for queue alerts. Apply counter resets before dropping instance labels."""

from collections import defaultdict

from config.queue_flow import HOLD_ONLY, QUEUES, TASK_QUEUES

PROJECT = 'project_id="based-hardware"'
TASK_SCOPE = f'{PROJECT},monitored_resource="cloud_tasks_queue",queue_id=~"{"|".join(TASK_QUEUES)}"'
LOG_SUM = 'logging_googleapis_com:user_omi_queue_rows_sum'
GKE = f'omi_queue_rows_total{{{PROJECT},namespace=~"prod-.*"}}'
WINDOW_ROWS = 'omi_queue_window_rows'
SIGNAL = 'omi_queue_input_observed'
DEPTH = 'omi_queue_runnable_depth'
MIN_VISITS = 20
PRIVACY_LABELS = f'{{{PROJECT},phase=~"artifact_proof|artifact_execution"}}'
PRIVACY_CLOCK = 'omi_batch_pipeline_privacy_post_window_pending_observed_at_seconds' + PRIVACY_LABELS
LOG_RESOURCES = ('cloud_run_revision', 'cloud_run_job', 'k8s_container')
# These producers use blind upserts or a time-based due boundary. Only compare
# equivalent stock snapshots when a change in depth is evidence of admission.
DEPTH_ADMISSIONS = frozenset(
    {
        'frame_deletion_outbox',
        'record_projection_rebuild',
        'vector_repair_outbox',
        'dream_due',
        'conversation_batch_purge',
        'conversation_finalization',
    }
)


def _logs(func, window, event=''):
    return [
        f'{func}({LOG_SUM}{{{PROJECT},monitored_resource="{resource}"{event}}}[{window}] offset 10m)'
        for resource in LOG_RESOURCES
    ]


def _sample(queue, expr):
    return f'label_replace(({expr}), "queue", "{queue}", "", "")'


def _tasks(expr):
    return f'label_replace({expr}, "queue", "tasks-$1", "queue_id", "(.+)")'


def _task_delta(window, metric, filters, event):
    raw = f'cloudtasks_googleapis_com:{metric}{{{TASK_SCOPE},{filters}}}'
    delta = _tasks(f'sum by (queue_id) (sum_over_time({raw}[{window}] offset 10m))')
    return f'label_replace({delta}, "event", "{event}", "", "")'


def _stock(queue, stock, family, *, fresh=True):
    machine, state = stock.split(':')
    labels = f'{{{PROJECT},cluster="__run__",namespace="backend-sync",machine="{machine}",state="{state}"}}'
    observed = 'omi_batch_pipeline_census_state_observed_at_seconds' + labels
    value = family + labels
    if fresh:
        value += f' and ({observed} == scalar(max({observed}))) and ({observed} > time() - 1800)'
    return f'label_replace(max({value}), "queue", "{queue}", "", "")'


def recording_rules():
    rules = []
    for hours in sorted({6, 24, *(q.window_hours for q in QUEUES.values())}):
        window = f'{hours}h'
        # Aggregate the union of distinct monitored-resource series. Native
        # Cloud Tasks metrics are per-minute DELTAs, app counters cumulative.
        inputs = [
            f'increase({GKE}[{window}] offset 10m)',
            *_logs('increase', window),
            _task_delta(window, 'api_request_count', 'api_method="CreateTask",response_code="ok"', 'in'),
            _task_delta(window, 'queue_task_attempt_count', 'response_code="ok"', 'done'),
            _task_delta(window, 'queue_task_attempt_count', 'response_code!="ok"', 'noop'),
        ]
        rules.append(
            dict(
                record=WINDOW_ROWS,
                labels={'window': window},
                expr='sum by (queue, event) (' + ' or '.join(inputs) + ')',
            )
        )

    depths = [_tasks(f'max by (queue_id) (cloudtasks_googleapis_com:queue_depth{{{TASK_SCOPE}}} offset 5m)')]
    depths.extend(
        _stock(name, q.stock, 'omi_batch_pipeline_census_state_units') for name, q in QUEUES.items() if q.stock
    )
    wal_clock = f'omi_record_wal_handoff_sampled_at_seconds{{{PROJECT}}}'
    wal = f'omi_record_wal_handoff_pending_files{{{PROJECT}}}'
    depths.append(
        _sample(
            'record_wal_handoff',
            f'max({wal} and ({wal_clock} == scalar(max({wal_clock}))) and ({wal_clock} > time()-1800))',
        )
    )
    final_clock = f'listen_finalization_summary_last_success_timestamp_seconds{{{PROJECT},namespace=~"prod-.*"}}'
    fresh_final = f'({final_clock} == scalar(max({final_clock}))) and ({final_clock} > time()-1800)'
    final_status = f'listen_finalization_jobs{{{PROJECT},namespace=~"prod-.*",status=~"queued|leased"}}'
    depths.append(
        _sample(
            'conversation_finalization',
            f'sum(max by(status) ({final_status} and ignoring(job,status) ({fresh_final})))',
        )
    )
    rules.append(dict(record=DEPTH, expr='max by (queue) (' + ' or '.join(depths) + ')'))

    # Count observations, including real zeros. Never manufacture a sample
    # from the inventory. Failed census samples retain their last observation
    # clock; the freshness predicate above expires those cached gauge values.
    signals = [
        f'count_over_time(omi_queue_rows_total{{{PROJECT},namespace=~"prod-.*",event="in"}}[10m])',
        *_logs('count_over_time', '10m', ',event="in"'),
        DEPTH,
        _sample('privacy_late_erasure', f'max({PRIVACY_CLOCK} > time()-1800)'),
        _sample('finalization_dead_letters', f'max({fresh_final})'),
        _sample('summary_debt', f'max(omi_summary_debt_sample_timestamp_seconds{{{PROJECT}}} > time()-1800)'),
        _sample(
            'processing_backlog',
            f'max(omi_held_content_fleet_snapshot_timestamp_seconds{{{PROJECT},namespace="backend-sync"}} > time()-1800)',
        ),
        _stock('provider_stt_outbox', 'provider_outbox:open', 'omi_batch_pipeline_census_state_units'),
        _stock('batch_backlog_release', 'batch:result_ready', 'omi_batch_pipeline_census_state_units'),
        _stock('batch_result_ready', 'batch:result_ready', 'omi_batch_pipeline_census_state_units'),
        _stock('cap_hold', 'cap_hold:held', 'omi_batch_pipeline_census_state_units'),
        _stock('batch_allowance', 'batch:allowance_held', 'omi_batch_pipeline_census_state_units'),
    ]
    rules.append(dict(record=SIGNAL, expr='count by (queue) (' + ' or '.join(signals) + ')'))
    # Native GKE and batched log distributions measure disjoint producer sets.
    # Set the Prometheus le label before combining weighted bucket increments.
    age_rates = [f'rate(omi_queue_drain_age_seconds_bucket{{{PROJECT},namespace=~"prod-.*"}}[1h] offset 10m)']
    for resource in LOG_RESOURCES:
        raw = f'logging_googleapis_com:user_omi_queue_drain_age_bucket_rows_sum{{{PROJECT},monitored_resource="{resource}"}}'
        age_rates.append(f'label_replace(rate({raw}[1h] offset 10m), "le", "$1", "upper", "(.+)")')
    rules.append(
        dict(
            record='omi_queue_drain_age_bucket_rate_1h',
            expr='sum by(queue, disposition, le) (' + ' or '.join(age_rates) + ')',
        )
    )
    return {
        'apiVersion': 'monitoring.googleapis.com/v1',
        'kind': 'GlobalRules',
        'metadata': {'name': 'omi-queue-flow'},
        'spec': {'groups': [{'name': 'omi.queue.flow', 'interval': '5m', 'rules': rules}]},
    }


def _rows(event, hours, queues):
    return f'{WINDOW_ROWS}{{window="{hours}h",event="{event}",queue=~"{queues}"}}'


def _zero(rows, base):
    return f'((sum by (queue) ({rows})) or on(queue) (0 * {base}))'


def flow_alerts():
    """Group identical rules. Each returned vector keeps one instance per queue."""
    groups = defaultdict(list)
    for name, q in QUEUES.items():
        for kind in ('no-drain', 'growth', 'waste', 'silence'):
            critical = kind == 'no-drain' and name in {
                'privacy_late_erasure',
                'batch_backlog_release',
                'tasks-account-deletion',
            }
            threshold = q.growth_floor if kind == 'growth' else q.window_hours if kind in ('no-drain', 'silence') else 6
            groups[kind, threshold, q.owner, critical].append(name)
    for (kind, threshold, owner, critical), names in sorted(groups.items()):
        selector = '|'.join(names)
        hours = threshold if kind == 'no-drain' else 24 if kind == 'growth' else 6
        inflow = f'sum by (queue) ({_rows("in", hours, selector)})'
        done = _zero(_rows('done', hours, selector), inflow)
        if kind == 'no-drain':
            if threshold == 6 and not critical and owner == 'goal-pipeline':
                # New emitters inherit the default as soon as their inflow exists.
                overrides = '|'.join(sorted(set(QUEUES) - set(names)))
                inflow = inflow.replace(f'queue=~"{selector}"', f'queue!~"{overrides}"')
                done = done.replace(f'queue=~"{selector}"', f'queue!~"{overrides}"')
            expr = f'({inflow} > 0) and on(queue) ({done} == 0)'
            observed = '|'.join(n for n in names if n in DEPTH_ADMISSIONS)
            if observed:
                depth = f'{DEPTH}{{queue=~"{observed}"}}'
                # A positive change in two independent, fresh depth samples
                # proves admission even if an upsert cannot tell create from replace.
                arrivals = f'({depth} - {depth} offset {hours}h > 0)'
                expr += f' or ({arrivals} unless on(queue) (sum by(queue) ({_rows("done", hours, observed)}) > 0))'
            if 'privacy_late_erasure' in names:
                counts = 'omi_batch_pipeline_privacy_post_window_pending' + PRIVACY_LABELS
                latest = f'({PRIVACY_CLOCK} == on(phase) group_left() max by(phase) ({PRIVACY_CLOCK}))'
                pending = f'{counts} and ignoring(job) {latest} and ignoring(job) ({PRIVACY_CLOCK} > time()-1800)'
                expr += f' or ({_sample("privacy_late_erasure", f"max({pending}) > 0")} unless on(queue) (sum by(queue) ({_rows("done", hours, "privacy_late_erasure")}) > 0))'
            if 'batch_backlog_release' in names:
                refused = f'omi_batch_pipeline_backlog_refused_total{{{PROJECT},reason=~"missing|closed|stale"}}'
                expr += f' or {_sample("batch_backlog_release", f"sum(increase({refused}[1h])) > 0")}'
        elif kind == 'silence':
            expr = ' or '.join(f'absent_over_time({SIGNAL}{{queue="{name}"}}[{threshold * 2}h])' for name in names)
        elif kind == 'growth':
            # Any event supplies a zero baseline even when a window contains
            # only releases. Hold-only queues never gain runnable units on release.
            base = f'(0 * sum by (queue) ({WINDOW_ROWS}{{window="24h",queue=~"{selector}"}}))'
            active = '|'.join(n for n in names if n not in HOLD_ONLY)
            expr = f'{_zero(_rows("in", 24, selector), base)} - {_zero(_rows("done", 24, selector), base)}'
            if active:
                expr += f' + {_zero(_rows("released", 24, active), base)} - {_zero(_rows("parked", 24, active), base)}'
            floor = f'clamp_min((0.05 * {DEPTH}{{queue=~"{selector}"}} or on(queue) {base}), {threshold})'
            expr = f'({expr}) > on(queue) {floor}'
            stocks = '|'.join(n for n in names if n in DEPTH_ADMISSIONS)
            if stocks:
                depth = f'{DEPTH}{{queue=~"{stocks}"}}'
                expr += f' or (({depth} - {depth} offset 24h) > clamp_min(0.05 * {depth}, {threshold}))'
        else:
            noop = f'sum by (queue) ({_rows("noop", 6, selector)})'
            visits = f'({noop} + {_zero(_rows("done", 6, selector), noop)})'
            expr = f'({noop} / {visits} > 0.5) and on(queue) ({visits} >= {MIN_VISITS})'
        yield kind, threshold, owner, critical, names, expr
