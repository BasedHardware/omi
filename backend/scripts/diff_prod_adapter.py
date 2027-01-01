"""Read-only comparison of a local adapter render with captured production YAML."""

import argparse
import copy
import difflib
import json
from pathlib import Path
from typing import Any

import yaml

API_SERVICES = {'v1beta1.custom.metrics.k8s.io', 'v1beta1.external.metrics.k8s.io'}

SLOT_B_PODS = 'pod=~"prod-omi-backend-listen-slot-b-.*"'
LISTEN_REQUEST_COUNT = 'stackdriver_https_lb_rule_loadbalancing_googleapis_com_https_backend_request_count'
SLOT_B_TARGET = 'backend_target_name="custom-domains-api-omi-me-backend-listen-slot-b-49a4-be"'
SLOT_B_LISTEN_RULES: tuple[dict[str, Any], ...] = (
    {
        'name': {'as': 'backend_listen_active_ws_connections_per_pod_slot_b'},
        'seriesQuery': f'backend_listen_active_ws_connections{{{SLOT_B_PODS}}}',
        'metricsQuery': f'avg(backend_listen_active_ws_connections{{job="backend-listen-metrics",{SLOT_B_PODS}}})',
        'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    },
    {
        'name': {'as': 'backend_listen_requests_per_pod_slot_b'},
        'seriesQuery': f'{LISTEN_REQUEST_COUNT}{{{SLOT_B_TARGET}}}',
        'metricsQuery': (
            f'avg_over_time((sum({LISTEN_REQUEST_COUNT}{{{SLOT_B_TARGET},response_code="101"}})'
            '/sum(kube_deployment_status_replicas{deployment="prod-omi-backend-listen-slot-b"}))[5m:]) or vector(0)'
        ),
        'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    },
)

# Retired-Deepgram engine rules still deployed live (the last adapter upgrade
# predates the chart deletion in e2439263a). The values file must carry them
# verbatim until a reviewed cleanup removes them.
ENGINE_TO_API_POD_RATIO_RULE: dict[str, Any] = {
    'name': {'as': 'engine_to_api_pod_ratio'},
    'seriesQuery': 'kube_deployment_labels{label_app="deepgram-engine"}',
    'metricsQuery': (
        '(sum(kube_deployment_status_replicas and on(deployment) kube_deployment_labels{label_app="deepgram-engine"}))'
        ' / (sum(kube_deployment_status_replicas and on(deployment) kube_deployment_labels{label_app="deepgram-api"}))'
    ),
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}, 'pod': {'resource': 'pod'}}},
}
ENGINE_AVG_GPU_UTILIZATION_RULE: dict[str, Any] = {
    'name': {'as': 'engine_avg_gpu_utilization'},
    'seriesQuery': 'DCGM_FI_DEV_GPU_UTIL{container="deepgram-engine"}',
    'metricsQuery': 'avg(avg_over_time(DCGM_FI_DEV_GPU_UTIL{container="deepgram-engine"}[1m]))',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}, 'pod': {'resource': 'pod'}}},
}
# Reviewed CPU-seal autoscaling rule (6211e125c6), held back from the prod
# values for a Listen-only render; re-lands with the combined rollout.
RECORD_SEAL_RULE: dict[str, Any] = {
    'seriesQuery': 'omi_record_seal_backlog{namespace!="",worker_release!=""}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {'matches': '^omi_record_seal_backlog$', 'as': 'omi_record_seal_backlog'},
    'metricsQuery': 'max by (namespace, worker_release) (\n'
    '  omi_record_seal_backlog{<<.LabelMatchers>>}\n'
    '  and on (namespace, worker_release, pod)\n'
    '  (time() - omi_record_seal_refreshed_at_seconds < 60)\n)',
}
# Pin the opt-in rule independently of both renders.
CLAIMABLE_RULE_LIVE: dict[str, Any] = {
    'seriesQuery': 'omi_batch_pipeline_claimable_ready_units{namespace!="",worker_release!="",priority=~"fresh|recent|deep"}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {'matches': '^omi_batch_pipeline_claimable_ready_units$', 'as': 'omi_batch_pipeline_claimable_ready_units'},
    'metricsQuery': """max by (namespace, worker_release) (
  sum without (priority) (
    omi_batch_pipeline_claimable_ready_units{priority=~"fresh|recent|deep",<<.LabelMatchers>>}
  )
  and
  (count without (priority) (
    omi_batch_pipeline_claimable_ready_units{priority=~"fresh|recent|deep",<<.LabelMatchers>>}
  ) == 3)
  and
  (0 <= time() - omi_batch_pipeline_claimable_refreshed_at_seconds{<<.LabelMatchers>>} < 180)
  and
  (0 <= time() - omi_batch_pipeline_claimable_census_at_seconds{<<.LabelMatchers>>} < 480)
)""",
}
# Rev 30 form: capacity freshness cutoff 60 s (superseded by CLAIMABLE_RULE).
CLAIMABLE_RULE_60: dict[str, Any] = {
    'seriesQuery': 'omi_batch_pipeline_admissible_ready_units{namespace!="",worker_release!="",priority=~"fresh|recent|deep"}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {
        'matches': '^omi_batch_pipeline_admissible_ready_units$',
        'as': 'omi_batch_pipeline_claimable_ready_units',
    },
    'metricsQuery': """max by (namespace, worker_release) (
  sum without (priority) (
    omi_batch_pipeline_claimable_ready_units{priority=~"fresh|recent|deep",<<.LabelMatchers>>}
  )
  and
  (count without (priority) (
    omi_batch_pipeline_claimable_ready_units{priority=~"fresh|recent|deep",<<.LabelMatchers>>}
  ) == 3)
  and
  (0 <= time() - omi_batch_pipeline_claimable_refreshed_at_seconds{<<.LabelMatchers>>} < 180)
  and
  (0 <= time() - omi_batch_pipeline_claimable_census_at_seconds{<<.LabelMatchers>>} < 480)
  and
  (0 <= time() - omi_batch_pipeline_capacity_refreshed_at_seconds{<<.LabelMatchers>>} < 60)
)
or
sum by (namespace, worker_release) (
  max by (namespace, worker_release, priority) (
    omi_batch_pipeline_admissible_ready_units{priority=~"fresh|recent|deep",<<.LabelMatchers>>}
    and ignoring (priority)
    (0 <= time() - omi_batch_pipeline_capacity_refreshed_at_seconds{<<.LabelMatchers>>} < 60)
  )
)
and on (namespace, worker_release) (
  count by (namespace, worker_release) (
    max by (namespace, worker_release, priority) (
      omi_batch_pipeline_admissible_ready_units{priority=~"fresh|recent|deep",<<.LabelMatchers>>}
      and ignoring (priority)
      (0 <= time() - omi_batch_pipeline_capacity_refreshed_at_seconds{<<.LabelMatchers>>} < 60)
    )
  ) == 3
)""",
}
# A 45 s capacity refresh plus reads and scrape lands at 60-80 s, so a 60 s
# cutoff dropped the metric (FailedGetExternalMetric); 120 s keeps it served.
CAPACITY_GUARD_60 = 'capacity_refreshed_at_seconds{<<.LabelMatchers>>} < 60)'
CAPACITY_GUARD = 'capacity_refreshed_at_seconds{<<.LabelMatchers>>} < 120)'
CLAIMABLE_RULE: dict[str, Any] = {
    **CLAIMABLE_RULE_60,
    'metricsQuery': CLAIMABLE_RULE_60['metricsQuery'].replace(CAPACITY_GUARD_60, CAPACITY_GUARD),
}
# SCA-5987: the same rule over FRESH and RECENT only, a pinned addition. DEEP is
# idle-only work the pump already keeps out of the chain metric; the batch HPA
# reads this rule only when the chart sets autoscaling.claimableExcludesDeep.
FOREGROUND_CLAIMABLE_RULE: dict[str, Any] = {
    **CLAIMABLE_RULE,
    'name': {**CLAIMABLE_RULE['name'], 'as': 'omi_batch_pipeline_foreground_claimable_ready_units'},
    'metricsQuery': CLAIMABLE_RULE['metricsQuery']
    .replace('priority=~"fresh|recent|deep",<<', 'priority=~"fresh|recent",<<')
    .replace(') == 3', ') == 2'),
}
ADMISSIBLE_QUERY_60 = """sum by (namespace, worker_release) (
  max by (namespace, worker_release, priority) (
    omi_batch_pipeline_admissible_ready_units{<<.LabelMatchers>>}
    and on (namespace, worker_release, pod)
    (time() - omi_batch_pipeline_capacity_refreshed_at_seconds < 60)
  )
)
and on (namespace, worker_release) (
  count by (namespace, worker_release) (
    max by (namespace, worker_release, priority) (
      omi_batch_pipeline_admissible_ready_units{<<.LabelMatchers>>}
      and on (namespace, worker_release, pod)
      (time() - omi_batch_pipeline_capacity_refreshed_at_seconds < 60)
    )
  ) == 3
)"""
ADMISSIBLE_QUERY = ADMISSIBLE_QUERY_60.replace(
    'capacity_refreshed_at_seconds < 60)', 'capacity_refreshed_at_seconds < 120)'
)
# The worker heartbeat keeps non-leader pods in the GPU busy-time HPA metric.
BATCH_PIPELINE_CHAIN_RULE: dict[str, Any] = {
    'seriesQuery': 'omi_batch_pipeline_stage_seconds_sum{namespace!="",stage="worker_flight"}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {
        'matches': '^omi_batch_pipeline_stage_seconds_sum$',
        'as': 'omi_batch_pipeline_gpu_chain_busy_seconds',
    },
    'metricsQuery': (
        'sum by (namespace) (\n'
        '  max by (namespace, pod) (\n'
        '    rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}[10m])\n'
        '  )\n'
        '  and on (namespace, pod)\n'
        '  (\n'
        '    (time() - omi_batch_pipeline_sampler_observed_at_seconds{<<.LabelMatchers>>} < 60)\n'
        '    or\n'
        '    (time() - omi_batch_pipeline_metrics_refreshed_at_seconds{<<.LabelMatchers>>} < 60)\n'
        '  )\n'
        ')'
    ),
}
# The captured live rule predates the per-pod sampler heartbeat.
BATCH_PIPELINE_CHAIN_RULE_LIVE: dict[str, Any] = {
    'seriesQuery': 'omi_batch_pipeline_stage_seconds_sum{namespace!="",stage="worker_flight"}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {
        'matches': '^omi_batch_pipeline_stage_seconds_sum$',
        'as': 'omi_batch_pipeline_gpu_chain_busy_seconds',
    },
    'metricsQuery': (
        'sum by (namespace) (\n'
        '  max by (namespace, pod) (\n'
        '    rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}[10m])\n'
        '  )\n'
        '  and on (namespace, pod)\n'
        '  (time() - omi_batch_pipeline_metrics_refreshed_at_seconds{<<.LabelMatchers>>} < 60)\n'
        ')'
    ),
}
# SCA-5987 (David, 2026-12-17): GPU leaf stage time, deep-split per process, with a
# worker_flight lock backstop and a fleet fail-to-max branch. A pinned addition: the
# batch HPA reads it only when the chart sets autoscaling.useGpuStageBusy.
GPU_STAGE_LOCK_BACKSTOP = 0.66  # HPA chain target 0.56 / 0.85 queueing lock occupancy
GPU_STAGE_FAIL_TO_MAX_SHARE = 0.05  # fleet GPU share of flight time; 7d min 0.17
BATCH_PIPELINE_GPU_STAGE_RULE: dict[str, Any] = {
    'seriesQuery': 'omi_batch_pipeline_stage_seconds_sum{namespace!="",stage="worker_flight"}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {
        'matches': '^omi_batch_pipeline_stage_seconds_sum$',
        'as': 'omi_batch_pipeline_gpu_stage_busy_seconds',
    },
    'metricsQuery': """(
  sum by (namespace) (
    max by (namespace, pod) (
      (
        sum without (stage) ((rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage=~"vad|asr|diarize"}[10m]) and (time() - timestamp(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage=~"vad|asr|diarize"}) < 60)))
        * sum without (stage) ((rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}[10m]) and (time() - timestamp(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}) < 60)))
        / clamp_min(sum without (stage) ((rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage=~"worker_flight|worker_flight_deep"}[10m]) and (time() - timestamp(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage=~"worker_flight|worker_flight_deep"}) < 60))), 1e-9)
        >= 0.66 * sum without (stage) ((rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}[10m]) and (time() - timestamp(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}) < 60)))
      )
      or
      0.66 * sum without (stage) ((rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}[10m]) and (time() - timestamp(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}) < 60)))
    )
    and on (namespace, pod)
    (
      (up{<<.LabelMatchers>>,job="batch-pipeline-worker-metrics"} == 1)
      and (time() - timestamp(up{<<.LabelMatchers>>,job="batch-pipeline-worker-metrics"}) < 60)
    )
  )
  and on (namespace)
  (
    sum by (namespace) (
      (rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage=~"vad|asr|diarize"}[10m]) and (time() - timestamp(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage=~"vad|asr|diarize"}) < 60))
      and on (namespace, pod) (
        (up{<<.LabelMatchers>>,job="batch-pipeline-worker-metrics"} == 1)
        and (time() - timestamp(up{<<.LabelMatchers>>,job="batch-pipeline-worker-metrics"}) < 60)
      )
    )
    >= 0.05 * sum by (namespace) (
      (rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage=~"worker_flight|worker_flight_deep"}[10m]) and (time() - timestamp(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage=~"worker_flight|worker_flight_deep"}) < 60))
      and on (namespace, pod) (
        (up{<<.LabelMatchers>>,job="batch-pipeline-worker-metrics"} == 1)
        and (time() - timestamp(up{<<.LabelMatchers>>,job="batch-pipeline-worker-metrics"}) < 60)
      )
    )
  )
)
or
count by (namespace) (
  max by (namespace, pod) ((rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}[10m]) and (time() - timestamp(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}) < 60)))
  and on (namespace, pod)
  (
    (up{<<.LabelMatchers>>,job="batch-pipeline-worker-metrics"} == 1)
    and (time() - timestamp(up{<<.LabelMatchers>>,job="batch-pipeline-worker-metrics"}) < 60)
  )
)""",
}
# Parakeet queue-age rules (50737e86a7), held back from prod for the Listen-only
# render; dev serves them already.
PARAKEET_QUEUE_RULES: list[dict[str, Any]] = [
    {
        'seriesQuery': f'parakeet_batch_lane_oldest_pending_seconds{{namespace!="",pod!="",lane="{lane}"}}',
        'resources': {'overrides': {'namespace': {'resource': 'namespace'}, 'pod': {'resource': 'pod'}}},
        'name': {'as': f'parakeet_{lane}_queue_age_seconds'},
        'metricsQuery': 'max(parakeet_batch_lane_oldest_pending_seconds{<<.LabelMatchers>>,lane="'
        + lane
        + '"}) by (<<.GroupBy>>)',
    }
    for lane in ('live', 'backfill')
]
# Merged-but-undeployed rule names held back from the prod values so the render
# matches live except the approved Listen change (SCA-8188). Candidate HPAs may
# reference these before the combined rollout re-lands them.
HELD_BACK_RULE_NAMES = frozenset(
    {
        'omi_record_seal_backlog',
        'omi_diarization_v2_queue_depth_max',
        'parakeet_live_queue_age_seconds',
        'parakeet_backfill_queue_age_seconds',
    }
)
# The coordinator canary filter already landed live; tolerate either form so a
# stale capture cannot block the render check.
LISTEN_WS_QUERIES = {
    'seriesQuery': (
        'backend_listen_active_ws_connections',
        'backend_listen_active_ws_connections{listen_track!="canary"}',
        'backend_listen_active_ws_connections{listen_track!="canary",pod!~"prod-omi-backend-listen-slot-b-.*"}',
    ),
    'metricsQuery': (
        'avg(backend_listen_active_ws_connections{job="backend-listen-metrics"})',
        'avg(backend_listen_active_ws_connections{job="backend-listen-metrics",listen_track!="canary"})',
        'avg(backend_listen_active_ws_connections{job="backend-listen-metrics",listen_track!="canary",'
        'pod!~"prod-omi-backend-listen-slot-b-.*"})',
    ),
}
# SCA-5987 (David, 2026-12-19): a time-of-day batch GPU floor, a pinned addition. A
# zonal L4 stockout can last all day (12-19: 13 Pending runs 07:35-22:50Z) and a node
# lands about once an hour while short, so the weekday fleet is held from before the
# US day instead of bought on demand. Peak: Mon-Fri 08:00Z to Tue-Sat 04:00Z, i.e.
# 03:00-23:00 US Eastern standard time (an hour later in EDT). The batch HPA reads it
# with target 1 when the chart sets autoscaling.scheduledFloor, so the value is the
# replica floor; the HPA takes the max with the demand metrics.
SCHEDULED_FLOOR_OFF_PEAK = 6
SCHEDULED_FLOOR_PEAK = 10
SCHEDULED_FLOOR_STATIC = f"""{SCHEDULED_FLOOR_OFF_PEAK} + {SCHEDULED_FLOOR_PEAK - SCHEDULED_FLOOR_OFF_PEAK} * (
    (day_of_week() >= bool 1) * (day_of_week() <= bool 5) * (hour() >= bool 8)
    + (day_of_week() >= bool 2) * (day_of_week() <= bool 6) * (hour() < bool 4)
  )"""
SCHEDULED_FLOOR_ANCHOR = """max by (namespace, worker_release) (
  0 * omi_batch_pipeline_claimable_refreshed_at_seconds{<<.LabelMatchers>>}
)
"""
# #29349 form: the static schedule alone (superseded by SCHEDULED_FLOOR_RULE).
SCHEDULED_FLOOR_RULE_STATIC: dict[str, Any] = {
    'seriesQuery': 'omi_batch_pipeline_claimable_refreshed_at_seconds{namespace!="",worker_release!=""}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {
        'matches': '^omi_batch_pipeline_claimable_refreshed_at_seconds$',
        'as': 'omi_batch_pipeline_scheduled_floor_replicas',
    },
    'metricsQuery': f"""{SCHEDULED_FLOOR_ANCHOR}+ scalar(
  {SCHEDULED_FLOOR_STATIC}
)""",
}
# David, 2026-12-22 (event:ev-879da04e1736ae72d5ec): the measured auto-floor form
# (charts/monitoring/batch-cost/auto-floor-recording-rules.yaml). Held by SCA-5987
# until 2027-01-06T13:00Z so prod keeps the live 10 / 6 schedule while Cohere rules
# ship independently (SCA-11838).
SCHEDULED_FLOOR_RULE_CLAIMABLE: dict[str, Any] = {
    **SCHEDULED_FLOOR_RULE_STATIC,
    'metricsQuery': f"""{SCHEDULED_FLOOR_ANCHOR}+ scalar(
  max(last_over_time(omi:batch_gpu_auto_floor_replicas[15m]))
  or
  {SCHEDULED_FLOOR_STATIC}
)""",
}
SCHEDULED_FLOOR_RULE_AUTO: dict[str, Any] = {
    **SCHEDULED_FLOOR_RULE_CLAIMABLE,
    'seriesQuery': 'omi_batch_pipeline_worker_present{namespace!="",worker_release!=""}',
    'name': {**SCHEDULED_FLOOR_RULE_STATIC['name'], 'matches': '^omi_batch_pipeline_worker_present$'},
    'metricsQuery': SCHEDULED_FLOOR_RULE_CLAIMABLE['metricsQuery'].replace(
        'omi_batch_pipeline_claimable_refreshed_at_seconds', 'omi_batch_pipeline_worker_present'
    ),
}
# Active target while SCA-5987 holds the auto-floor cutover until 2027-01-06T13:00Z:
# worker_present fleet identity (SCA-7495) with the live 10 / 6 static schedule.
SCHEDULED_FLOOR_RULE_STATIC_WORKER_PRESENT: dict[str, Any] = {
    **SCHEDULED_FLOOR_RULE_STATIC,
    'seriesQuery': 'omi_batch_pipeline_worker_present{namespace!="",worker_release!=""}',
    'name': {**SCHEDULED_FLOOR_RULE_STATIC['name'], 'matches': '^omi_batch_pipeline_worker_present$'},
    'metricsQuery': SCHEDULED_FLOOR_RULE_STATIC['metricsQuery'].replace(
        'omi_batch_pipeline_claimable_refreshed_at_seconds', 'omi_batch_pipeline_worker_present'
    ),
}
SCHEDULED_FLOOR_RULE: dict[str, Any] = SCHEDULED_FLOOR_RULE_STATIC_WORKER_PRESENT
SCHEDULED_FLOOR_LIVE_FORMS: tuple[dict[str, Any], ...] = (
    SCHEDULED_FLOOR_RULE_STATIC,
    SCHEDULED_FLOOR_RULE_CLAIMABLE,
    SCHEDULED_FLOOR_RULE_STATIC_WORKER_PRESENT,
    SCHEDULED_FLOOR_RULE_AUTO,
)
# SCA-11819: inputs of the Cohere worker HPA, pinned additions no other HPA reads.
COHERE_RULES: list[dict[str, Any]] = [
    {
        'seriesQuery': 'omi_go_batch_route_oldest_runnable_age_seconds{namespace!="",route="cohere"}',
        'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
        'name': {
            'matches': '^omi_go_batch_route_oldest_runnable_age_seconds$',
            'as': 'omi_batch_cohere_queue_age_seconds',
        },
        'metricsQuery': 'max by (namespace) (omi_go_batch_route_oldest_runnable_age_seconds'
        '{<<.LabelMatchers>>,route="cohere"})',
    },
    {
        'seriesQuery': 'omi_batch_cohere_stage_seconds_sum{namespace!="",stage="worker_flight"}',
        'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
        'name': {'matches': '^omi_batch_cohere_stage_seconds_sum$', 'as': 'omi_batch_cohere_gpu_busy_seconds'},
        'metricsQuery': 'sum by (namespace) (max by (namespace, pod) (rate(omi_batch_cohere_stage_seconds_sum'
        '{<<.LabelMatchers>>,stage="worker_flight"}[5m])))',
    },
]
# Listen HPA request guard: the 101-only form (BasedHardware/omi#27963) served from
# 2026-12-13, and the SCA-8045 revert restores the all-codes form. Either may be
# live; the last entry is the reviewed target.
LISTEN_REQUESTS_ALL_CODES = 'avg_over_time((sum(stackdriver_https_lb_rule_loadbalancing_googleapis_com_https_backend_request_count{backend_target_name="custom-domains-api-omi-me-backend-listen-49a4-be"})/sum(kube_deployment_status_replicas{deployment="prod-omi-backend-listen"}))[5m:])'
LISTEN_REQUESTS_UPGRADES_ONLY = 'avg_over_time((sum(stackdriver_https_lb_rule_loadbalancing_googleapis_com_https_backend_request_count{backend_target_name="custom-domains-api-omi-me-backend-listen-49a4-be",response_code="101"})/sum(kube_deployment_status_replicas{deployment="prod-omi-backend-listen"}))[5m:]) or vector(0)'
# SCA-8856: listend took /v4/listen at the LB, so the target sums both backends, and the series
# query is the always-present replica count so a quiet LB series cannot drop the rule.
LISTEN_REQUESTS_BOTH_BACKENDS = 'avg_over_time((sum(stackdriver_https_lb_rule_loadbalancing_googleapis_com_https_backend_request_count{backend_target_name=~"custom-domains-api-omi-me-(backend-listen|listend)-49a4-be"})/sum(kube_deployment_status_replicas{deployment="prod-omi-backend-listen"}))[5m:]) or vector(0)'
LISTEN_REQUESTS_SERIES = 'kube_deployment_status_replicas{deployment="prod-omi-backend-listen"}'
LISTEN_REQUESTS_QUERIES = {
    'seriesQuery': (
        'stackdriver_https_lb_rule_loadbalancing_googleapis_com_https_backend_request_count'
        '{backend_target_name="custom-domains-api-omi-me-backend-listen-49a4-be"}',
        LISTEN_REQUESTS_SERIES,
    ),
    'metricsQuery': (LISTEN_REQUESTS_UPGRADES_ONLY, LISTEN_REQUESTS_ALL_CODES, LISTEN_REQUESTS_BOTH_BACKENDS),
}
# Only these changes to existing rules and the pinned additions above
# may differ from the captured live rules.
REVIEWED_TRANSITIONS = {
    'backend_listen_active_ws_connections_per_pod': ('listen', LISTEN_WS_QUERIES),
    'backend_listen_requests_per_pod': ('listen requests', LISTEN_REQUESTS_QUERIES),
    'omi_batch_pipeline_admissible_ready_units': (
        'batch capacity freshness',
        {'metricsQuery': (ADMISSIBLE_QUERY_60, ADMISSIBLE_QUERY)},
    ),
    'omi_batch_pipeline_gpu_chain_busy_seconds': (
        'batch worker GPU busy',
        {'metricsQuery': (BATCH_PIPELINE_CHAIN_RULE_LIVE['metricsQuery'], BATCH_PIPELINE_CHAIN_RULE['metricsQuery'])},
    ),
}


def normalized_config(config):
    """Rule order and YAML mapping order do not affect adapter behavior."""
    config = copy.deepcopy(config)
    for key in ('rules', 'externalRules'):
        if key in config:
            config[key] = sorted(config[key], key=lambda rule: rule['name']['as'])
    return config


def _apply_reviewed_transition(expected, metric, label, changes):
    rule = next((rule for rule in expected['externalRules'] if rule['name']['as'] == metric), None)
    if rule is None:
        raise ValueError(f'Unexpected live {label} rule: reconcile and review first')
    for field, queries in changes.items():
        if rule.get(field) not in queries:
            raise ValueError(f'Unexpected live {label} {field}: reconcile and review first')
        rule[field] = queries[-1]


def expected_config(live):
    """Captured live rules plus reviewed transitions and pinned additions."""
    expected = copy.deepcopy(live)
    for metric, (label, changes) in REVIEWED_TRANSITIONS.items():
        _apply_reviewed_transition(expected, metric, label, changes)
    shadow = [r for r in expected['externalRules'] if r['name']['as'] == CLAIMABLE_RULE['name']['as']]
    if not shadow:
        expected['externalRules'].append(copy.deepcopy(CLAIMABLE_RULE))
    elif shadow in ([CLAIMABLE_RULE_LIVE], [CLAIMABLE_RULE_60]):
        shadow[0].update(copy.deepcopy(CLAIMABLE_RULE))
    elif shadow != [CLAIMABLE_RULE]:
        raise ValueError('Unexpected live claimable shadow rule: reconcile and review first')
    gpu_stage = [r for r in expected['externalRules'] if r['name']['as'] == BATCH_PIPELINE_GPU_STAGE_RULE['name']['as']]
    if not gpu_stage:
        expected['externalRules'].append(copy.deepcopy(BATCH_PIPELINE_GPU_STAGE_RULE))
    elif gpu_stage != [BATCH_PIPELINE_GPU_STAGE_RULE]:
        raise ValueError('Unexpected live GPU stage busy rule: reconcile and review first')
    foreground = [r for r in expected['externalRules'] if r['name']['as'] == FOREGROUND_CLAIMABLE_RULE['name']['as']]
    if not foreground:
        expected['externalRules'].append(copy.deepcopy(FOREGROUND_CLAIMABLE_RULE))
    elif foreground != [FOREGROUND_CLAIMABLE_RULE]:
        raise ValueError('Unexpected live foreground claimable rule: reconcile and review first')
    floor = [r for r in expected['externalRules'] if r['name']['as'] == SCHEDULED_FLOOR_RULE['name']['as']]
    if not floor:
        expected['externalRules'].append(copy.deepcopy(SCHEDULED_FLOOR_RULE))
    elif len(floor) == 1 and floor[0] in SCHEDULED_FLOOR_LIVE_FORMS:
        floor[0].update(copy.deepcopy(SCHEDULED_FLOOR_RULE))
    elif floor != [SCHEDULED_FLOOR_RULE]:
        raise ValueError('Unexpected live scheduled floor rule: reconcile and review first')
    for cohere_rule in COHERE_RULES:
        found = [r for r in expected['externalRules'] if r['name']['as'] == cohere_rule['name']['as']]
        if not found:
            expected['externalRules'].append(copy.deepcopy(cohere_rule))
        elif found != [cohere_rule]:
            raise ValueError('Unexpected live Cohere rule: reconcile and review first')
    for slot_b_rule in SLOT_B_LISTEN_RULES:
        name = slot_b_rule['name']['as']
        existing = [rule for rule in expected['externalRules'] if rule['name']['as'] == name]
        if existing and existing != [slot_b_rule]:
            raise ValueError('Unexpected live Listen slot B rule: reconcile and review first')
        if not existing:
            expected['externalRules'].append(copy.deepcopy(slot_b_rule))
    return normalized_config(expected)


def api_spec(api):
    spec = copy.deepcopy(api['spec'])
    # The API server defaults an omitted service port to 443.
    spec['service'].setdefault('port', 443)
    return spec


def diff(label, before, after):
    return ''.join(
        difflib.unified_diff(
            (json.dumps(before, sort_keys=True, indent=2) + '\n').splitlines(keepends=True),
            (json.dumps(after, sort_keys=True, indent=2) + '\n').splitlines(keepends=True),
            fromfile=f'live/{label}',
            tofile=f'rendered/{label}',
        )
    )


# SCA-10327. Keep the normal rules intact. Render these aliases only for
# the temporary worker HPA, from the same pinned queries the drift check uses.
CANARY_TARGETS = (
    (FOREGROUND_CLAIMABLE_RULE, 41000),
    (BATCH_PIPELINE_GPU_STAGE_RULE, 560),
    (SCHEDULED_FLOOR_RULE, 1000),
)


def canary_rules():
    # HPA compares external AverageValue in milli-units to the current
    # replica count. Preserve the original 10% dead band too. Simply taking
    # one target off 11 workers of demand would scale a 9+1 fleet up to 11.
    replicas = 'kube_deployment_spec_replicas{namespace="prod-omi-backend",deployment="prod-omi-batch-pipeline-worker"}'
    current = f'max by (namespace) ({replicas} and (time() - timestamp({replicas}) < 60))'
    for original, unit in CANARY_TARGETS:
        rule = copy.deepcopy(original)
        rule['name']['as'] += '_minus_one'
        demand = f"floor(1000 * ({original['metricsQuery']}))"
        fleet = f'(({current} + 1) * {unit})'
        # Inside the band return current primary capacity. Outside it the
        # same absolute delta exceeds 10% of the smaller primary as well.
        # Never manufacture a sample when demand or the scale is unavailable.
        rule['metricsQuery'] = (
            f'((({current} * {unit}) and on(namespace) '
            f'(10 * abs({demand} - on(namespace) group_left() {fleet}) <= on(namespace) group_left() {fleet})) '
            f'or on(namespace) (clamp_min({demand} - {unit}, 0) and on(namespace) {current})) / 1000'
        )
        yield rule


def canary_overlay(external):
    for original, _ in CANARY_TARGETS:
        if [r for r in external if r['name']['as'] == original['name']['as']] != [original]:
            raise ValueError('Unexpected primary rule, cannot reserve a worker')
    aliases = list(canary_rules())
    if any(r['name']['as'].endswith('_minus_one') for r in external):
        raise ValueError('Reserve a worker only once')
    return external + aliases


def compare(rendered, configmap, deployment, apiservices, allow_reviewed_changes=True, phrase_boost=False):
    config = yaml.safe_load(next(obj for obj in rendered if obj['kind'] == 'ConfigMap')['data']['config.yaml'])
    live = yaml.safe_load(configmap['data']['config.yaml'])
    actual = normalized_config(config)
    reports = [diff('config.yaml', normalized_config(live), actual)]
    errors = []
    expected = expected_config(live) if allow_reviewed_changes else normalized_config(live)
    if phrase_boost:
        expected['externalRules'] = canary_overlay(expected['externalRules'])
        expected = normalized_config(expected)
    if expected != actual:
        errors.append('Rules differ from the reviewed expectation')

    rendered_deployment = next(obj for obj in rendered if obj['kind'] == 'Deployment')
    live_args = deployment['spec']['template']['spec']['containers'][0]['args']
    rendered_args = rendered_deployment['spec']['template']['spec']['containers'][0]['args']
    if live_args != rendered_args:
        reports.append(diff('Deployment.args', live_args, rendered_args))
        errors.append('Deployment arguments differ')

    actual_apis = {obj['metadata']['name']: api_spec(obj) for obj in rendered if obj['kind'] == 'APIService'}
    live_apis = {obj['metadata']['name']: api_spec(obj) for obj in apiservices['items']}
    if set(actual_apis) != API_SERVICES or set(live_apis) != API_SERVICES:
        errors.append('Both custom and external APIService specs are required; HOLD the upgrade')
    if actual_apis != live_apis:
        reports.append(diff('APIService.spec', live_apis, actual_apis))
        errors.append('APIService specs differ')
    # Rollback review checks stored specs/rules before adopting live ownership.
    for api in apiservices['items'] if allow_reviewed_changes else []:
        metadata = api['metadata']
        annotations = metadata.get('annotations', {})
        if (
            metadata.get('labels', {}).get('app.kubernetes.io/managed-by') != 'Helm'
            or annotations.get('meta.helm.sh/release-name') != 'prod-omi-prometheus-adapter'
            or annotations.get('meta.helm.sh/release-namespace') != 'prod-omi-monitoring'
        ):
            errors.append(f'APIService {metadata["name"]} lacks this release\'s Helm ownership; HOLD the upgrade')
    return reports, errors


# The only rules a rollback may drop: the additions this reviewed upgrade
# introduces (shadow and foreground claimable rules, GPU stage busy rule,
# scheduled floor rule and Listen slot B rules).
# A live HPA that consumes one still blocks dropping it (rollback_errors).
ROLLBACK_REMOVABLE_RULES = frozenset(
    {
        CLAIMABLE_RULE['name']['as'],
        BATCH_PIPELINE_GPU_STAGE_RULE['name']['as'],
        FOREGROUND_CLAIMABLE_RULE['name']['as'],
        SCHEDULED_FLOOR_RULE['name']['as'],
        *(rule['name']['as'] for rule in SLOT_B_LISTEN_RULES),
        *(rule['name']['as'] for rule in canary_rules()),
    }
)


def _rule_names(config):
    return {rule['name']['as'] for key in ('rules', 'externalRules') for rule in config.get(key, [])}


def hpa_adapter_metric_names(hpas):
    """External and Pods metric names the captured live HPAs consume.

    Both metric kinds resolve to adapter rules, so a rollback target that
    drops one strands a serving HPA regardless of ROLLBACK_REMOVABLE_RULES.
    """
    names = set()
    for hpa in hpas.get('items', []):
        for metric in hpa.get('spec', {}).get('metrics', []):
            kind = metric.get('type', '').lower()
            if kind in ('external', 'pods'):
                names.add(metric[kind]['metric']['name'])
    return names


def hpa_metric_read_paths(hpas, served_names):
    """kubectl --raw read paths for the adapter-served metrics the live HPAs consume.

    Only names in served_names produce a path: live HPAs may reference
    reviewed held-back rules the adapter does not serve yet, and those reads
    can never return items.
    """
    paths = set()
    for hpa in hpas.get('items', []):
        namespace = hpa['metadata']['namespace']
        for metric in hpa.get('spec', {}).get('metrics', []):
            kind = metric.get('type')
            if kind == 'External':
                name = metric['external']['metric']['name']
                if name in served_names:
                    paths.add(f'/apis/external.metrics.k8s.io/v1beta1/namespaces/{namespace}/{name}')
            elif kind == 'Pods':
                name = metric['pods']['metric']['name']
                if name in served_names:
                    paths.add(f'/apis/custom.metrics.k8s.io/v1beta1/namespaces/{namespace}/pods/*/{name}')
    return sorted(paths)


def rollback_errors(target, configmap, deployment, apiservices, hpas):
    """A stored rollback target must keep every live rule except reviewed additions,
    every metric a live HPA consumes, the live Deployment arguments and both
    live APIService specs."""
    errors = []
    maps = [obj for obj in target if obj['kind'] == 'ConfigMap' and 'config.yaml' in obj.get('data', {})]
    if len(maps) != 1:
        return ['Rollback target has no single adapter rules ConfigMap; HOLD the rollback']
    target_config = yaml.safe_load(maps[0]['data']['config.yaml'])
    live_config = yaml.safe_load(configmap['data']['config.yaml'])
    target_names = _rule_names(target_config)
    live_names = _rule_names(live_config)
    missing = live_names - target_names
    missing -= ROLLBACK_REMOVABLE_RULES
    if missing:
        errors.append(f'Rollback target drops live rules {sorted(missing)}; HOLD the rollback')
    # Only metrics the live adapter serves can gate the rollback: HPAs may
    # reference reviewed held-back rules before their rollout lands them.
    consumed = hpa_adapter_metric_names(hpas)
    unserved = (consumed & live_names) - target_names
    if unserved:
        errors.append(f'Rollback target drops rules live HPAs consume {sorted(unserved)}; HOLD the rollback')
    claimable_name = CLAIMABLE_RULE['name']['as']
    if claimable_name in consumed:
        live_claimable = [
            rule for rule in live_config.get('externalRules', []) if rule.get('name', {}).get('as') == claimable_name
        ]
        target_claimable = [
            rule for rule in target_config.get('externalRules', []) if rule.get('name', {}).get('as') == claimable_name
        ]
        if live_claimable in ([CLAIMABLE_RULE], [CLAIMABLE_RULE_60]) and target_claimable == [CLAIMABLE_RULE_LIVE]:
            errors.append(
                f'Rollback target downgrades live HPA metric {claimable_name} to claimable-only selector; '
                'switch the HPA back to admissible first and HOLD the rollback'
            )
    deployments = [obj for obj in target if obj['kind'] == 'Deployment']
    live_args = deployment['spec']['template']['spec']['containers'][0]['args']
    if len(deployments) != 1 or deployments[0]['spec']['template']['spec']['containers'][0]['args'] != live_args:
        errors.append('Rollback target Deployment arguments differ from live; HOLD the rollback')
    target_apis = {obj['metadata']['name']: api_spec(obj) for obj in target if obj['kind'] == 'APIService'}
    live_apis = {obj['metadata']['name']: api_spec(obj) for obj in apiservices['items']}
    if set(target_apis) != API_SERVICES or target_apis != live_apis:
        errors.append('Rollback target APIService specs differ from live or are incomplete; HOLD the rollback')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('rendered', 'configmap', 'deployment', 'apiservices'):
        parser.add_argument(f'--{name}', type=Path)
    parser.add_argument(
        '--hpas',
        type=Path,
        help='captured kubectl get hpa -A -o json; required with --rollback-target and --hpa-reads',
    )
    parser.add_argument(
        '--require-live-config', action='store_true', help='require exact live rules for rollback review'
    )
    parser.add_argument(
        '--rollback-target',
        action='store_true',
        help='check a stored rollback target (--rendered) keeps live rules, Deployment args and APIServices',
    )
    parser.add_argument(
        '--hpa-reads',
        action='store_true',
        help='print the kubectl --raw read path for every adapter-served metric a live HPA consumes',
    )
    parser.add_argument(
        '--phrase-boost-overlay', type=Path, help='emit temporary external rules from prod adapter values'
    )
    parser.add_argument('--phrase-boost', action='store_true', help='verify the reviewed temporary adapter additions')
    args = parser.parse_args()
    if args.phrase_boost_overlay:
        external = yaml.safe_load(args.phrase_boost_overlay.read_text())['rules']['external']
        print(yaml.safe_dump({'rules': {'external': canary_overlay(external)}}))
        return False
    if args.phrase_boost and (args.rollback_target or args.require_live_config):
        parser.error('temporary additions are forward only')
    if args.hpa_reads:
        if args.hpas is None or args.configmap is None:
            parser.error('--hpa-reads requires --hpas and --configmap')
        configmap = yaml.safe_load(args.configmap.read_text())
        served = _rule_names(yaml.safe_load(configmap['data']['config.yaml']))
        for path in hpa_metric_read_paths(json.load(args.hpas.open()), served):
            print(path)
        return False
    missing = [name for name in ('rendered', 'configmap', 'deployment', 'apiservices') if getattr(args, name) is None]
    if missing:
        parser.error('the following arguments are required: ' + ', '.join(f'--{name}' for name in missing))
    rendered = [obj for obj in yaml.safe_load_all(args.rendered.read_text()) if obj]
    if args.rollback_target:
        if args.require_live_config:
            parser.error('--rollback-target and --require-live-config are exclusive')
        if args.hpas is None:
            parser.error('--rollback-target requires --hpas (kubectl get hpa -A -o json)')
        errors = rollback_errors(
            rendered,
            yaml.safe_load(args.configmap.read_text()),
            yaml.safe_load(args.deployment.read_text()),
            yaml.safe_load(args.apiservices.read_text()),
            json.load(args.hpas.open()),
        )
        for error in errors:
            print(f'DRIFT: {error}')
        if not errors:
            print('PASS: rollback target keeps live rules, Deployment args and APIService specs.')
        return bool(errors)
    reports, errors = compare(
        rendered,
        yaml.safe_load(args.configmap.read_text()),
        yaml.safe_load(args.deployment.read_text()),
        yaml.safe_load(args.apiservices.read_text()),
        allow_reviewed_changes=not args.require_live_config,
        phrase_boost=args.phrase_boost,
    )
    for report in reports:
        print(report, end='')
    for error in errors:
        print(f'DRIFT: {error}')
    if not errors:
        print('PASS: rules match the reviewed expectation; Deployment args and APIService specs match.')
    return bool(errors)


if __name__ == '__main__':
    raise SystemExit(main())
