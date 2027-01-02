"""Static contracts for Grafana alert rules."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from prometheus_client import CollectorRegistry
from prometheus_client.parser import text_string_to_metric_families

from paging.redis_probe.probe import Probe
from scripts.redis_pager_route import REDIS_PAGER_RECEIVER, REDIS_PAGER_TARGET, REDIS_PAGER_UID
from tests.support.gmp_queue_rules import queue_recording_names
from tests.unit.test_timeliness_metrics_are_scraped import FRESH_NEWEST, NEWEST
from utils.lifecycle_metrics import PhaseMetrics

REPO = Path(__file__).resolve().parents[3]
MONITORING = REPO / "backend/charts/monitoring"
ALERT_SOURCES = MONITORING / "alerts"
PROD_STACK_VALUES = MONITORING / "kube-prometheus-stack/prod_omi_monitoring_values.yaml"
ERROR_COUNT_RULES = {
    "cew4j7ruiik1sd",  # Backend 4XX
    "cew4jcnpa68sga",  # Backend 5XX
    "cew97rzyegdtsa",  # Backend-sync 4XX
    "cew97uqu791q8a",  # Backend-sync 5XX
    "eew96lge97gg0e",  # Backend-integration 4XX
    "eew96o25qztvkf",  # Backend-integration 5XX
}
REQUIRED_HUMAN_ANNOTATIONS = {
    "summary",
    "user_impact",
    "scope",
    "verification",
    "safe_next_action",
}
REQUIRED_IDENTITY_LABELS = {"alert_identity", "component", "impact"}
IMPACT_TIERS = {"infrastructure", "product", "user-experience"}
UNSAFE_ANNOTATION_MARKERS = ("{{", "}}", "$values", "traceback", "stack trace")
LIVE_TRANSCRIPTION_FAILURE_RULE = "omi-journey-live-transcription-fail"
LIVE_TRANSCRIPTION_FAILURE_EXPR = 'sum(increase(omi_live_stt_accepted_total[30m]))'
REASON_UNKNOWN_RATIO_UID = "omi-reason-unknown-ratio"
REASON_UNKNOWN_RATIO_EXPR = (
    '(sum by (family) (rate(omi_reason_unknown_total[30m])) '
    '/ clamp_min(sum by (family) (rate(omi_reason_total[30m])), 1e-9)) '
    'and on (family) '
    '(sum by (family) (increase(omi_reason_total[30m])) > 50)'
)


# Grafana rejects a rule whose UID exceeds 40 characters with
# "UID is longer than 40 symbols", at create time. A repo export is a mirror, so
# an over-long UID costs nothing until someone tries to provision it -- and then
# the rule that was written, reviewed, and merged simply cannot be made live.
# Two rules were already past the limit before this was pinned.
GRAFANA_MAX_UID_LENGTH = 40


def _rules(path: Path) -> dict[str, dict]:
    rules = json.loads(path.read_text(encoding="utf-8"))
    by_uid = {rule["uid"]: rule for rule in rules}
    assert len(by_uid) == len(rules), f"duplicate Grafana alert UID in {path}"
    return by_uid


def _split_rules() -> dict[str, dict]:
    rules = {}
    for path in sorted(ALERT_SOURCES.glob("*.json")):
        for uid, rule in _rules(path).items():
            assert uid not in rules, f"duplicate Grafana alert UID across split exports: {uid}"
            rules[uid] = rule
    return rules


def _all_rule_exports() -> dict[str, dict[str, dict]]:
    return {
        "combined": _rules(MONITORING / "alert-rules.json"),
        "split": _split_rules(),
    }


def test_batch_queue_safety_has_a_two_hour_page_and_a_separate_incomplete_scan_page():
    for export_name, rules in _all_rule_exports().items():
        assert 'omi-batch-queue-uncommitted-2h' not in rules
        late = rules['omi-batch-unit-unpublished-2h']
        nodes = {node['refId']: node for node in late['data']}
        assert nodes['D']['model']['expression'] == '($A > 7200 && $B < 1200) || ($C > 7200 && $F < 120)', export_name
        selector = '{namespace="prod-omi-backend"}'
        assert nodes['A']['model']['expr'] == (
            'max((omi_batch_timeliness_new_oldest_age_seconds'
            '{leg=~"uncommitted|quarantined|assignment_held|projection"} >= 0) '
            f'and ignoring(leg) {FRESH_NEWEST}) or vector(0)'
        )
        assert nodes['B']['model']['expr'] == f'(time() - max({NEWEST})) or vector(1e9)'
        assert nodes['C']['model']['expr'] == f'max(omi_batch_pipeline_oldest_age_seconds{selector} >= 0) or vector(0)'
        assert (
            nodes['F']['model']['expr']
            == f'max(time() - omi_batch_pipeline_metrics_refreshed_at_seconds{selector}) or vector(1e9)'
        )
        blind = rules['omi-batch-queue-safety-blind']
        expr = blind['data'][0]['model']['expr']
        assert expr == (
            f'((max(time() - omi_batch_pipeline_metrics_refreshed_at_seconds{selector}) >= bool 900) or vector(1))'
            f' + (count(count by (priority) (omi_batch_pipeline_oldest_age_seconds{selector} != omi_batch_pipeline_oldest_age_seconds{selector})) or vector(0))'
            f' + (count(count by (priority) (omi_batch_pipeline_retry_age_seconds{selector} != omi_batch_pipeline_retry_age_seconds{selector})) or vector(0))'
        )
        for rule in (late, blind):
            assert rule['for'] == '5m'
            assert rule['labels']['tier'] == 'page'
            assert rule['labels']['audience'] == 'human'
            assert rule['notification_settings']['receiver'] == 'Omi - Services Alerting (Telegram)'
            assert not rule['notification_settings']['mute_time_intervals']


def test_pusher_db_saturation_sums_task_kinds_and_tracks_configured_capacity():
    for export_name, rules in _all_rule_exports().items():
        rule = rules['omi-pusher-db-executor-saturated']
        assert rule['for'] == '10m', export_name
        assert rule['data'][0]['model']['expr'] == (
            'sum without (task) (omi_executor_task_active{job="pusher-metrics",executor="db"}) '
            '/ omi_executor_max_workers{job="pusher-metrics",executor="db"}'
        ), export_name
        assert rule['data'][2]['model']['conditions'][0]['evaluator'] == {'params': [0.99], 'type': 'gt'}


COUNTER_FN_ON_GAUGE_DEBT = {
    # Pre-existing rules that apply rate() to a stackdriver_ GAUGE. The exporter
    # publishes Cloud Monitoring DELTA metrics as gauges whose value is the count
    # for one alignment window, so rate() over them is not a per-second rate.
    #
    # Measured 2026-08-25 on the backend-listen LB: rate(...[5m]) read 1.82 where
    # the correct avg_over_time(avg(...))/60 read 0.63 req/sec -- wrong by ~3x, and
    # the error scales with the series' volatility rather than being a fixed factor.
    #
    # These are NOT being rewritten here. Their thresholds were calibrated
    # empirically against the wrong values, so a mechanical rewrite would silently
    # re-tune these rules. That needs its own change with a human
    # deciding each threshold. This set is a RATCHET: it may shrink, never grow.
    "dew9ala448r9cc",
    "few9anlyv16v4a",  # critical, pages
    "bew9aeqgx2w3kf",
    "eew9ai0vlsyrke",
}


def test_stackdriver_error_count_rules_treat_no_data_as_zero_errors():
    """Grafana's Stackdriver empty result is healthy for these error counters."""
    rules = _rules(MONITORING / "alert-rules.json")

    assert ERROR_COUNT_RULES <= rules.keys()
    for uid in ERROR_COUNT_RULES:
        rule = rules[uid]
        assert rule["noDataState"] == "OK", rule["title"]
        query = rule["data"][0]["model"]
        assert query["datasource"]["type"] == "stackdriver"
        assert any("backend_request_count" in value for value in query["timeSeriesList"]["filters"])


def test_split_alert_exports_preserve_error_count_no_data_contract():
    """The deployable combined export and group exports must not drift."""
    combined = _rules(MONITORING / "alert-rules.json")
    split = _split_rules()

    assert ERROR_COUNT_RULES <= split.keys()
    for uid in ERROR_COUNT_RULES:
        assert combined[uid]["noDataState"] == split[uid]["noDataState"] == "OK"


def test_alert_uids_are_short_enough_for_grafana_to_accept():
    """Every exported rule must be creatable; Grafana caps UIDs at 40 characters."""
    for export_name, rules in _all_rule_exports().items():
        over = {uid: len(uid) for uid in rules if len(uid) > GRAFANA_MAX_UID_LENGTH}
        assert not over, f"{export_name}: Grafana will reject these UIDs at create time: {over}"


def test_unknown_reason_ratio_alert_is_family_scoped_and_volume_guarded():
    """Unknown enum labels warn only when their family has enough recent traffic."""
    for export_name, rules in _all_rule_exports().items():
        rule = rules[REASON_UNKNOWN_RATIO_UID]
        assert rule["labels"]["alert_identity"] == REASON_UNKNOWN_RATIO_UID, export_name
        assert rule["labels"]["severity"] == "warning", export_name
        assert rule["noDataState"] == "OK", export_name
        assert rule["execErrState"] == "KeepLast", export_name
        assert rule["for"] == "30m", export_name
        assert rule["isPaused"] is False, export_name
        assert rule["record"] is None, export_name

        queries = {node["refId"]: node for node in rule["data"]}
        assert queries["A"]["model"]["expr"] == REASON_UNKNOWN_RATIO_EXPR, export_name
        assert queries["A"]["model"]["instant"] is True, export_name
        assert "sum by (family)" in queries["A"]["model"]["expr"], export_name
        assert queries["B"]["model"]["type"] == "reduce", export_name
        assert queries["B"]["model"]["expression"] == "A", export_name
        threshold = queries["C"]["model"]
        assert threshold["type"] == "threshold", export_name
        assert threshold["expression"] == "B", export_name
        assert threshold["conditions"][0]["evaluator"] == {"params": [0.02], "type": "gt"}, export_name

        annotations = rule["annotations"]
        assert "2%" in annotations["threshold"], export_name
        assert "50" in annotations["threshold"], export_name
        assert "30m" in annotations["threshold"], export_name
        assert "Parakeet" in annotations["incident"], export_name
        assert "cancelled-to-connection_lost" in annotations["incident"], export_name
        assert "$75/day" in annotations["incident"], export_name
        assert "five days" in annotations["incident"], export_name
        assert "emitting site" in annotations["safe_next_action"], export_name
        assert "unknown" in annotations["safe_next_action"], export_name


# The prod Grafana Loki and Cloud Logging datasource UIDs, carried by the held
# raw-line rules. Referenced here so a rule that names the datasource only by UID
# cannot slip past the type check below. The Cloud Logging plugin's type is
# googlecloud-logging-datasource; omi-cr-start-fail ran unpaused on it for three
# months because only "cloudlogging" was listed.
LOG_DATASOURCE_UIDS = {"aet29e27cgmwwc", "deuxlwt1d569sb"}
LOG_DATASOURCE_TYPES = {"loki", "cloudlogging", "googlecloud-logging-datasource"}


def test_live_alert_rules_never_query_log_datasources():
    """No unpaused rule may query a log datasource (Loki, Cloud Logging).

    A raw-line alert query re-scans log lines on every 60s tick, blows the 30s
    datasource timeout, drops evaluation ticks, and has twice loaded the
    alerting plane into Grafana 502s: 2026-10-13 via Cloud Logging (#21390)
    and 2026-10-14 via Loki on {namespace="prod-omi-backend"} (196 failures in
    3h from one rule alone). Held rules stay paused through
    ``metric-inventory.prod.json`` ``admission_holds``; re-admission requires a
    bounded counter metric, never a log datasource.
    """
    offenders: dict[str, set[str]] = {}
    for export_name, rules in _all_rule_exports().items():
        for uid, rule in rules.items():
            if rule.get("isPaused"):
                continue
            for node in rule.get("data", []):
                model = node.get("model") or {}
                ds_type = (model.get("datasource") or {}).get("type", "")
                ds_uid = node.get("datasourceUid") or ""
                if ds_type in LOG_DATASOURCE_TYPES or ds_uid in LOG_DATASOURCE_UIDS:
                    offenders.setdefault(uid, set()).add(export_name)
    assert not offenders, (
        "live alert rules query a log datasource for raw lines "
        f"(2026-10-13/#21390 failure class): {sorted(offenders)}; "
        "pause the rule and record an admission hold, or move it to a bounded counter metric"
    )


CORRUPTED_STREAM_LOG_RULE = "df2a40h2fbjswe"
CORRUPTED_STREAM_METRIC_RULE = "omi-listen-audio-decode-failures"
CORRUPTED_STREAM_METRIC_EXPR = (
    'sum(increase(omi_listen_audio_decode_failures_total{job="backend-listen-metrics"}[15m])) or vector(0)'
)


def test_retired_corrupted_stream_log_rule_keeps_the_decode_failures_counter():
    """The retired raw-log rule must retain bounded decode-failure coverage.

    The old definition is archived in retired-loki-alerts.json for a reviewed,
    manual cleanup. Canonical exports must keep the Prometheus replacement.
    """
    for export_name, rules in _all_rule_exports().items():
        assert CORRUPTED_STREAM_LOG_RULE not in rules, export_name
        replacement = rules[CORRUPTED_STREAM_METRIC_RULE]
        assert replacement["isPaused"] is False, export_name
        assert replacement["data"][0]["model"]["expr"] == CORRUPTED_STREAM_METRIC_EXPR, export_name
        assert replacement["data"][0]["datasourceUid"] == "prometheus", export_name
        models = {query["refId"]: query["model"] for query in replacement["data"]}
        assert models["A"]["instant"] is True, export_name
        assert models["C"]["type"] == "math", export_name
        assert models["C"]["expression"] == "$A > 0", export_name
        assert replacement["condition"] == "D", export_name
        assert models["D"]["type"] == "reduce", export_name
        assert models["D"]["expression"] == "C", export_name
        assert models["D"].get("reducer") == "last", export_name
        assert replacement["execErrState"] == "KeepLast", export_name
        assert replacement["notification_settings"]["receiver"] == "Omi - Services Alerting (Telegram)", export_name
        assert replacement["noDataState"] == "OK", export_name
        assert replacement["for"] == "5m", export_name


def test_managed_gke_disables_unavailable_control_plane_scrapes_and_alerts():
    """Managed GKE must not page on control-plane targets it cannot expose.

    kube-prometheus-stack gates each control-plane PrometheusRule group on the
    component ``enabled`` flag, so ``enabled: false`` alone suppresses the
    ``*Down`` alerts. Do not also set ``defaultRules.disabled`` — that would
    keep the alert off after a future self-managed control-plane re-enable.
    """
    values = yaml.safe_load(PROD_STACK_VALUES.read_text(encoding="utf-8"))

    for component in ("kubeProxy", "kubeScheduler", "kubeControllerManager"):
        assert values[component]["enabled"] is False

    disabled = (values.get("defaultRules") or {}).get("disabled") or {}
    for alert in ("KubeProxyDown", "KubeSchedulerDown", "KubeControllerManagerDown"):
        assert alert not in disabled


def test_combined_alert_export_matches_every_split_source_rule():
    """The combined Grafana import is an exact UID-indexed copy of split sources."""
    combined, split = _all_rule_exports().values()

    assert combined.keys() == split.keys()
    for uid in combined:
        assert combined[uid] == split[uid], uid


def test_enabled_reduce_expressions_have_a_top_level_reducer():
    for export_name, rules in _all_rule_exports().items():
        for uid, rule in rules.items():
            if rule.get("isPaused") is True:
                continue
            for query in rule["data"]:
                model = query["model"]
                if model.get("type") == "reduce":
                    reducer = model.get("reducer")
                    assert isinstance(reducer, str) and reducer.strip(), f"{export_name}:{uid}:{query['refId']}"


def test_datasource_backed_alert_queries_carry_a_nonzero_relative_range():
    """Grafana rejects a datasource query whose relative range is 0s..0s.

    A merged rule shipped ``relativeTimeRange`` ``{from: 0, to: 0}`` on a
    Prometheus selector node; source lint passed but provisioning failed with
    ``invalid relative time range [From: 0s, To: 0s]`` (SCA-2055/SCA-2062).
    Expression nodes keep the 0s window Grafana ignores for them.
    """
    for export_name, rules in _all_rule_exports().items():
        for uid, rule in rules.items():
            for query in rule["data"]:
                if query["datasourceUid"] in ("__expr__", "-100"):
                    continue
                window = query["relativeTimeRange"]
                assert window["from"] > window["to"], f"{export_name}:{uid}:{query['refId']}"
                assert window["from"] > 0, f"{export_name}:{uid}:{query['refId']}"
                assert window["to"] >= 0, f"{export_name}:{uid}:{query['refId']}"


def test_durable_queue_oldest_ready_alert_pages_on_age_absence_or_sustained_unknown():
    for rules in _all_rule_exports().values():
        rule = rules['omi-queue-oldest-ready']
        assert len(rule['uid']) < 40
        expr = rule['data'][0]['model']['expr']
        assert 'omi_queue_oldest_ready_age_seconds' in expr
        assert 'absent(omi_queue_oldest_ready_age_seconds)' in expr
        assert '21600' in expr
        assert 'max(omi_queue_oldest_ready_sample_unknown) > 0' in expr
        assert rule['for'] == '5m'
        assert rule['noDataState'] == 'Alerting'
        assert rule['labels']['alert_identity'] == 'omi-queue-oldest-ready'


def test_grafana_alert_rules_have_safe_human_impact_metadata():
    """Every operator notification explains human impact without raw error output."""
    for export_name, rules in _all_rule_exports().items():
        for uid, rule in rules.items():
            annotations = rule["annotations"]
            labels = rule["labels"]

            assert REQUIRED_HUMAN_ANNOTATIONS <= annotations.keys(), f"{export_name}:{uid}"
            assert REQUIRED_IDENTITY_LABELS <= labels.keys(), f"{export_name}:{uid}"
            assert labels["alert_identity"] == uid, f"{export_name}:{uid}"
            assert labels["impact"] in IMPACT_TIERS, f"{export_name}:{uid}"

            for key in REQUIRED_HUMAN_ANNOTATIONS:
                value = annotations[key]
                assert isinstance(value, str) and value.strip(), f"{export_name}:{uid}:{key}"
                value_lower = value.lower()
                assert not any(
                    marker in value_lower for marker in UNSAFE_ANNOTATION_MARKERS
                ), f"{export_name}:{uid}:{key} exposes raw alert output"

            assert isinstance(labels["component"], str) and labels["component"].strip(), f"{export_name}:{uid}"


def test_soniox_rate_limit_and_single_leg_alerts_use_live_capacity_signals():
    rules = _rules(ALERT_SOURCES / "live-stt.json")
    assert {"omi-soniox-rate-limited", "omi-stt-single-leg-risk"} <= rules.keys()

    rate_limit = rules["omi-soniox-rate-limited"]
    assert rate_limit["for"] == "10m"
    assert "provider_rate_limited" in rate_limit["data"][0]["model"]["expr"]

    single_leg = rules["omi-stt-single-leg-risk"]
    expression = single_leg["data"][0]["model"]["expr"]
    assert single_leg["for"] == "10m"
    assert "omi_live_stt_open_streams" in expression
    assert "omi_live_stt_accepted_total" in expression
    assert "omi_live_stt_terminal_total" in expression
    assert "omi_stt_provider_retired" in expression

    dashboard = json.loads((MONITORING / "dashboards/gke/backend-listen.json").read_text(encoding="utf-8"))
    panels = {panel["title"]: panel for panel in dashboard["panels"]}
    assert "omi_live_stt_open_streams" in panels["Live STT open provider streams"]["targets"][0]["expr"]
    assert "provider_rate_limited" in panels["Soniox rate-limited streams/sec"]["targets"][0]["expr"]


def test_pusher_degradation_uses_listener_emitter_metrics():
    """The reconnect degradation gauge is emitted by backend-listen, not Pusher."""
    rule = _rules(ALERT_SOURCES / "pusher.json")["bfobs1pusherdeg01"]
    expr = rule["data"][0]["model"]["expr"]

    assert 'pusher_sessions_degraded{job="backend-listen-metrics"}' in expr
    assert 'backend_listen_active_ws_connections{job="backend-listen-metrics"}' in expr
    assert 'job="pusher-metrics"' not in expr


@pytest.mark.parametrize("export", ["alerts/pusher.json", "alert-rules.json"])
def test_pusher_app_rates_and_coverage_use_the_same_queries_on_the_dashboard(export):
    rules = _rules(MONITORING / export)
    dashboard = json.loads((MONITORING / "dashboards/gke/pusher.json").read_text())
    panels = {panel["id"]: panel for panel in dashboard["panels"]}
    loss = "omi-pusher-http-telemetry-missing"
    loss_expr = " ".join(rules[loss]["data"][0]["model"]["expr"].split())
    for uid, panel_id, target, threshold, duration, status in [
        ("cew923rcn3ncwb", 3, 0, 1, "5m", 'status_class="4xx"'),
        ("aew926uoh6o00c", 3, 1, 1, "3m", 'status_class="5xx"'),
        ("dew91uem0dnggb", 1, 0, 10, "5m", 'status_class=~"[1-5]xx"'),
        (loss, 19, 0, 0, "10m", None),
    ]:
        rule = rules[uid]
        query, _, condition = rule["data"]
        assert condition["model"]["conditions"][0]["evaluator"] == {"type": "gt", "params": [threshold]}
        assert rule["for"] == duration and not rule["isPaused"]
        assert rule["noDataState"] == ("Alerting" if uid == loss else "KeepLast")
        assert rule["notification_settings"]["receiver"] == "Omi - Services Alerting (Telegram)"
        assert rule["notification_settings"].get("mute_time_intervals", []) == (
            [] if uid == loss else ["omi-tier-silent"]
        )
        assert rule["labels"]["tier"] == ("page" if uid == loss else "agent")
        assert rule["annotations"]["__dashboardUid__"] == dashboard["uid"]
        assert rule["annotations"]["__panelId__"] == str(panel_id)
        panel = panels[panel_id]
        series = panel["targets"][target]
        assert query["datasourceUid"] == panel["datasource"]["uid"] == series["datasource"]["uid"] == "prometheus"
        assert series["expr"] == query["model"]["expr"]
        if status:
            assert f'rate(omi_pusher_http_requests_total{{job="pusher-metrics",{status}}}[5m])' in series["expr"]
            assert " ".join(series["expr"].split()).endswith(f"and on () (( {loss_expr} ) == 0)")
        assert "or vector(0)" not in series["expr"]
        assert not panel["fieldConfig"]["defaults"]["custom"]["spanNulls"]

    assert "Ingress only" in panels[4]["title"]
    assert panels[2]["targets"][0]["expr"] == panels[1]["targets"][0]["expr"].replace(
        "sum (", "sum by (status_class) (", 1
    )


def test_llm_gateway_alerts_cover_client_black_holes_and_ready_endpoints():
    split = _rules(MONITORING / "alerts" / "resilience.json")
    combined = _rules(MONITORING / "alert-rules.json")
    expected = {"omi-llm-gateway-client-reachability", "omi-llm-gateway-no-ready-endpoints"}

    assert expected <= split.keys()
    assert expected <= combined.keys()
    reachability_expr = split["omi-llm-gateway-client-reachability"]["data"][0]["model"]["expr"]
    # Only the initialized circuit gauge is a live client signal; the extraction and
    # first-byte families had zero prod series for 10 days (2026-10-13 backtest).
    # Gateway pods export a permanent 0 for this client gauge; scope to client jobs so it cannot mask them.
    assert reachability_expr == 'max(llm_gateway_circuit_open{job=~"backend-listen-metrics|pusher-metrics"}) > bool 0'
    assert "llm_gateway_chat_extraction_requests_total" not in reachability_expr
    assert "llm_gateway_client_first_byte_seconds_bucket" not in reachability_expr
    endpoint_rule = split["omi-llm-gateway-no-ready-endpoints"]
    assert endpoint_rule["noDataState"] == "Alerting"
    assert 'kube_endpoint_address{' in endpoint_rule["data"][0]["model"]["expr"]
    assert 'ready="true"' in endpoint_rule["data"][0]["model"]["expr"]
    assert 'or vector(0)' in endpoint_rule["data"][0]["model"]["expr"]


LISTEND = "custom-domains-api-omi-me-listend-49a4-be"
INCUMBENT = "custom-domains-api-omi-me-backend-listen-49a4-be"


def test_listen_lb_panels_and_alerts_track_the_serving_backend():
    dashboard = json.loads((MONITORING / "dashboards/gke/backend-listen.json").read_text())
    panels = {p["title"]: p for p in dashboard["panels"]}
    for title in ("Request count (RPS)", "Request latency", "Error rate", "Response code"):
        for target in panels[title]["targets"]:
            if target["queryType"] == "promQL":
                assert f'"backend_target_name"="{LISTEND}"' in target["promQLQuery"]["expr"]
            else:
                filters = target["timeSeriesList"]["filters"]
                i = filters.index("resource.label.backend_target_name")
                assert filters[i + 1 : i + 3] == ["=", LISTEND]

    rules = _split_rules()
    for uid, op, threshold in (
        ("bevzeigrns5xca", "gt", 8),
        ("cevzen5b94z5sb", "gt", 1),
        ("tz_backend_listen_lb_zero", "lt", 0.001),
    ):
        rule = rules[uid]
        expr = rule["data"][0]["model"]["expr"]
        assert 'backend_target_name=~"custom-domains-api-omi-me-(backend-listen|listend)-49a4-be"' in expr
        assert "or vector(0)" not in expr
        assert rule["noDataState"] in ("Alerting", "NoData")
        assert rule["data"][-1]["model"]["conditions"][0]["evaluator"] == {"type": op, "params": [threshold]}


def test_listen_lb_queries_on_minute_deltas(tmp_path):
    """Exercise the exported queries with steady DELTA gauges and missing series."""
    promtool = os.environ.get("PROMTOOL_BIN") or shutil.which("promtool")
    if not promtool:
        pytest.skip("local PromQL execution requires promtool")
    rules = _rules(MONITORING / "alert-rules.json")
    four, five, traffic, zone = (
        rules[uid]["data"][0]["model"]["expr"]
        for uid in ("bevzeigrns5xca", "cevzen5b94z5sb", "tz_backend_listen_lb_zero", "omi-listen-neg-zone-no-traffic")
    )

    def series(name, value):
        return {"series": name, "values": f"{value}x12"}

    def requests(target, code, count, scope="a"):
        return series(
            "stackdriver_https_lb_rule_loadbalancing_googleapis_com_https_backend_request_count"
            f'{{backend_target_name="{target}",response_code_class="{code}",backend_scope="us-central1-{scope}",'
            'backend_type="NETWORK_ENDPOINT_GROUP",backend_scope_type="ZONE"}',
            count,
        )

    def check(expr, value=None):
        samples = [] if value is None else [{"labels": "{}", "value": value}]
        return {"expr": expr, "eval_time": "12m", "exp_samples": samples}

    def case(inputs, *checks):
        return {"interval": "1m", "input_series": inputs, "promql_expr_test": checks}

    healthy = requests(LISTEND, 200, 60)
    cases = [case([requests(target, 500, 120)], check(five, 2)) for target in (LISTEND, INCUMBENT)] + [
        case([requests(LISTEND, 500, 42), requests(INCUMBENT, 500, 48)], check(five, 1.5)),
        case([requests(LISTEND, 400, 540)], check(four, 9), check(five, 0)),
        case([healthy], check(traffic, 1), check(four, 0), check(five, 0)),
        case([requests(LISTEND, 200, 0)], check(traffic, 0)),
        case([requests(INCUMBENT, 200, 60)], check(traffic), check(four), check(five)),
    ]

    pods = []
    for suffix in ("a", "b"):
        pod = f'namespace="prod-omi-backend",pod="prod-omi-listend-abc123-aaaa{suffix}"'
        pods.extend(
            [
                series(f'kube_pod_status_ready{{{pod},condition="true"}}', 1),
                series(f'kube_pod_info{{{pod},node="{suffix}"}}', 1),
                series(
                    f'kube_node_info{{job="kube-state-metrics",node="{suffix}",provider_id="gce://p/us-central1-{suffix}/n"}}',
                    1,
                ),
            ]
        )
    for target, missing in ((LISTEND, 0), (INCUMBENT, 1)):
        cases.append(
            case(
                pods + [healthy, requests(target, 200, 60, "b")],
                {
                    "expr": zone,
                    "eval_time": "12m",
                    "exp_samples": [
                        {"labels": '{zone="us-central1-a"}', "value": 0},
                        {"labels": '{zone="us-central1-b"}', "value": missing},
                    ],
                },
            )
        )
    cases.append(case(pods, check(zone)))
    fixture = tmp_path / "listen.yaml"
    fixture.write_text(yaml.safe_dump({"tests": cases}))
    subprocess.run([promtool, "test", "rules", str(fixture)], check=True, timeout=15)


def test_backend_listen_neg_zone_coverage_and_socket_skew_alerts():
    split = _rules(ALERT_SOURCES / "transcription-services.json")
    combined = _rules(MONITORING / "alert-rules.json")
    expected = {"omi-listen-neg-zone-no-traffic", "omi-listen-websocket-zone-skew"}

    assert expected <= split.keys()
    assert expected <= combined.keys()
    for uid in expected:
        assert split[uid] == combined[uid]
        assert split[uid]["for"] == "10m"
        assert split[uid]["data"][0]["datasourceUid"] == "prometheus"

    missing_zone = split["omi-listen-neg-zone-no-traffic"]
    missing_expr = missing_zone["data"][0]["model"]["expr"]
    assert 'kube_pod_status_ready' in missing_expr and 'pod=~"prod-omi-listend-' in missing_expr
    assert f'backend_target_name="{LISTEND}"' in missing_expr
    assert 'backend_type="NETWORK_ENDPOINT_GROUP"' in missing_expr
    assert 'backend_scope_type="ZONE"' in missing_expr and '"backend_scope"' in missing_expr
    assert "unless on (zone)" in missing_expr
    assert missing_zone["noDataState"] == "Alerting"
    assert missing_zone["labels"]["severity"] == "critical"

    skew = split["omi-listen-websocket-zone-skew"]
    skew_expr = skew["data"][0]["model"]["expr"]
    assert "backend_listen_active_ws_connections" in skew_expr
    assert 'pod=~"prod-omi-backend-listen(-slot-b)?-[a-f0-9]+-[a-z0-9]+"' in skew_expr
    assert "< bool on () group_left()" in skew_expr
    assert "0.5" in skew_expr
    assert "> 100" in skew_expr
    assert skew["noDataState"] == "OK"
    assert skew["labels"]["severity"] == "warning"


def test_backend_listen_neg_endpoint_coverage_exporter_alerts():
    split = _rules(ALERT_SOURCES / "transcription-services.json")
    combined = _rules(MONITORING / "alert-rules.json")
    expected = {
        "omi-listen-neg-endpoint-coverage",
        "omi-listen-neg-endpoints-unattached",
        "omi-listen-neg-exporter-stale",
    }

    assert expected <= split.keys()
    assert expected <= combined.keys()
    for uid in expected:
        rule = split[uid]
        assert rule == combined[uid]
        assert rule["data"][0]["datasourceUid"] == "prometheus"
        assert rule["labels"]["alert_identity"] == uid

    coverage = split["omi-listen-neg-endpoint-coverage"]
    coverage_expr = coverage["data"][0]["model"]["expr"]
    assert coverage["for"] == "10m"
    assert coverage["labels"]["severity"] == "warning"
    assert "omi_listen_lb_attached_ready_endpoints" in coverage_expr
    assert "omi_listen_lb_ready_pods" in coverage_expr
    assert "< bool 0.8" in coverage_expr
    assert ">= bool 5" in coverage_expr
    assert coverage["noDataState"] == "OK"

    unattached = split["omi-listen-neg-endpoints-unattached"]
    unattached_expr = unattached["data"][0]["model"]["expr"]
    assert unattached["for"] == "5m"
    assert unattached["labels"]["severity"] == "critical"
    assert "omi_listen_lb_neg_attached" in unattached_expr
    assert "omi_listen_lb_neg_endpoints" in unattached_expr
    assert "== bool 0" in unattached_expr
    assert "> bool 0" in unattached_expr
    assert unattached["noDataState"] == "OK"

    stale = split["omi-listen-neg-exporter-stale"]
    stale_expr = stale["data"][0]["model"]["expr"]
    assert stale["for"] == "10m"
    assert stale["labels"]["severity"] == "warning"
    metric = "omi_listen_lb_exporter_last_success_timestamp_seconds"
    assert f"time() - min({metric}) > 300" in stale_expr
    assert f"count({metric}) < 2" in stale_expr
    assert f"absent({metric})" in stale_expr
    assert "or on () vector(0)" in stale_expr
    assert stale["noDataState"] == "Alerting"


def test_llm_gateway_fallback_ticket_counts_only_successful_actual_failover():
    for rules in _all_rule_exports().values():
        expression = rules["bfobs1llmgfb01"]["data"][0]["model"]["expr"]
        assert 'llm_gateway_requests_total' in expression
        assert 'route_serving_class="actual_fallback"' in expression
        assert 'fallback_used="true"' in expression
        assert 'fallback_reason!="none"' in expression
        assert 'outcome="success"' in expression
        assert 'used_lkg' not in expression
        assert 'llm_gateway_chat_extraction_requests_total' not in expression


def test_live_transcription_alert_is_traffic_gated_and_ignores_idle_no_data():
    """The real-traffic alert must not page before any live sessions exist."""
    for rules in _all_rule_exports().values():
        rule = rules[LIVE_TRANSCRIPTION_FAILURE_RULE]
        assert rule["noDataState"] == "OK"
        assert rule["data"][0]["model"]["expr"] == LIVE_TRANSCRIPTION_FAILURE_EXPR
        assert 'omi_live_stt_terminal_total{outcome="failure"}' in rule["data"][1]["model"]["expr"]
        assert 'omi_live_stt_accepted_total' in rule["data"][1]["model"]["expr"]
        assert rule["data"][2]["model"]["expression"] == "$A >= 20 && $B > 0.10"
        assert rule["annotations"]["__dashboardUid__"] == "omi-resilience-fallbacks"
        assert rule["annotations"]["__panelId__"] == "10"


SILENT_FAILURE_RUNBOOK = "backend/docs/runbooks/silent-failure-detection.md"
PRE_ROUTE_REJECTION_RULE = "omi-llm-gateway-invalid-requests"
PRE_ROUTE_REJECTION_EXPR = (
    'sum(increase(llm_gateway_request_rejections_total{error_class="invalid_request"}[30m])) or vector(0)'
)
LANE_ZERO_SUCCESS_RULE = "omi-llm-gateway-lane-zero-success"
LANE_ZERO_SUCCESS_EXPR = (
    'sum by (lane_id) (increase(llm_gateway_requests_total{outcome="success"}[6h])) '
    'or sum by (lane_id) (increase(llm_gateway_requests_total[6h])) * 0'
)
SIGNAL_DEAD_RULE = "omi-journey-signal-dead"
CHAT_TRAFFIC_ZERO_RULE = "tz_chat_agent_requests_zero"
SILENT_FAILURE_RULES = {
    PRE_ROUTE_REJECTION_RULE,
    "omi-llm-gateway-lane-failure-ratio",
    LANE_ZERO_SUCCESS_RULE,
    SIGNAL_DEAD_RULE,
    CHAT_TRAFFIC_ZERO_RULE,
}


def test_pre_route_rejection_alert_watches_the_counter_lanes_cannot_see():
    """Validation rejections never reach llm_gateway_requests_total.

    During the 2026-08-19 desktop chat outage the chat lane's request counter
    read 100% success for 19 hours, because every failing request was rejected
    before a route was selected. The rejection counter is the only witness.
    """
    for export_name, rules in _all_rule_exports().items():
        rule = rules[PRE_ROUTE_REJECTION_RULE]
        assert rule["data"][0]["model"]["expr"] == PRE_ROUTE_REJECTION_EXPR, export_name
        assert "llm_gateway_requests_total" not in rule["data"][0]["model"]["expr"]
        assert rule["data"][2]["model"]["conditions"][0]["evaluator"]["params"] == [2]
        assert rule["noDataState"] == "OK"
        assert rule["labels"]["severity"] == "critical"


def test_lane_zero_success_alert_zero_fills_lanes_that_never_succeeded():
    """A lane with no success series must still be visible.

    Without the ``or ... * 0`` term a lane that has never once succeeded
    produces no ratio series at all, so total failure would be silent.
    """
    for export_name, rules in _all_rule_exports().items():
        rule = rules[LANE_ZERO_SUCCESS_RULE]
        assert rule["data"][1]["model"]["expr"] == LANE_ZERO_SUCCESS_EXPR, export_name
        assert rule["data"][2]["model"]["expression"] == "$A >= 20 && $B < 1"
        assert rule["noDataState"] == "OK"


def test_journey_signal_dead_alert_treats_missing_evidence_as_the_failure():
    """Journey alerts go quiet when their counter dies; this one does not."""
    for export_name, rules in _all_rule_exports().items():
        rule = rules[SIGNAL_DEAD_RULE]
        expression = rule["data"][0]["model"]["expr"]

        assert "omi_journey_accepted_total" in expression, export_name
        assert "llm_gateway_requests_total" in expression, export_name
        assert rule["noDataState"] == "Alerting", export_name
        assert rule["labels"]["severity"] == "critical", export_name
        # chat_response arrives through the Cloud Run metrics bridge, verified
        # live at ~28MB / 52,662 omi_ series per prod scrape (#12146). Its
        # liveness arm is gated on the chat-agent lane so quiet hours do not
        # page: that lane measured min 9, p01 15, p05 23 requests/hour over
        # 7 production days, so > 20/1h only demands liveness at above-p05
        # chat demand.
        assert 'journey="chat_response"' in expression, export_name
        assert 'lane_id="omi:auto:chat-agent"' in expression, export_name


def test_silent_failure_alerts_link_the_shared_runbook():
    runbook = (REPO / SILENT_FAILURE_RUNBOOK).read_text(encoding="utf-8")

    for export_name, rules in _all_rule_exports().items():
        assert SILENT_FAILURE_RULES <= rules.keys(), export_name
        for uid in SILENT_FAILURE_RULES:
            assert rules[uid]["annotations"]["runbook"] == SILENT_FAILURE_RUNBOOK, f"{export_name}:{uid}"

    for expression in (PRE_ROUTE_REJECTION_EXPR, LANE_ZERO_SUCCESS_EXPR):
        assert expression in runbook


def test_chat_traffic_zero_threshold_sits_below_the_measured_weekly_floor():
    """9 requests was the quietest hour observed in the week before this rule.

    Sampled at 15-minute resolution over 7 days of production: min 9, p01 15,
    p05 23, median 55, and zero evaluations below 5.
    """
    for export_name, rules in _all_rule_exports().items():
        rule = rules[CHAT_TRAFFIC_ZERO_RULE]
        assert rule["data"][2]["model"]["conditions"][0]["evaluator"]["type"] == "lt", export_name
        assert 'lane_id="omi:auto:chat-agent"' in rule["data"][0]["model"]["expr"]


# 2026-08-30 capture-finalization outage: success stayed at 0% for hours
# (failure ~360/h, stale ~290/h, accepted ~750/h, oldest job ~5.9 days, dead
# letters ~2.5k/day) while every listen/pusher critical stayed Normal because
# they only watch LB traffic, ready pods, WS counts, and 5xx rates. Warning
# journey rules existed (#11991) but nothing page-class watched the user
# outcome. These rules page on that exact fingerprint.
PAGE_CLASS_JOURNEY_RULES = {
    "omi-journey-capture-success-critical": ("speech-processing", "NoData", "$A >= 20 && $B < 0.90"),
    "omi-journey-pusher-success-critical": ("live-transcription", "NoData", "$A >= 20 && $B < 0.90"),
    "omi-journey-chat-success-critical": ("ai-chat", "NoData", "$A >= 20 && $B < 0.90 && $E >= 5"),
    "omi-journey-capture-settle-gap": ("speech-processing", "NoData", "$A >= 100 && $B > 50"),
    "omi-capture-oldest-nonterminal": ("speech-processing", "Alerting", None),
    "omi-capture-dead-letter-surge": ("speech-processing", "Alerting", None),
}


def test_memory_admission_failure_pages_on_the_first_bounded_runtime_error():
    """A systemic memory fence/config error has no safe nonzero rate."""
    uid = "omi-capture-finalization-memory-fence"
    for export_name, rules in _all_rule_exports().items():
        rule = rules[uid]
        query = rule["data"][0]["model"]["expr"]
        assert 'omi_capture_finalization_failures_total{reason=~"memory_fence|memory_config"}' in query, export_name
        assert "[5m]" in query and "or vector(0)" in query, export_name
        assert rule["for"] == "0s", export_name
        assert rule["labels"]["severity"] == "critical", export_name
        assert rule["labels"]["impact"] == "user-experience", export_name
        assert rule["noDataState"] == "Alerting", export_name
        assert rule["notification_settings"]["receiver"] == "Omi - Services Alerting (Telegram)", export_name


def test_page_class_journey_rules_cover_the_capture_outage_fingerprint():
    """Every Core Features journey tile has a page-class rule behind it."""
    for export_name, rules in _all_rule_exports().items():
        for uid, (component, no_data, gate) in PAGE_CLASS_JOURNEY_RULES.items():
            rule = rules[uid]  # missing from an export fails the lookup
            assert rule["labels"]["severity"] == "critical", f"{export_name}:{uid}"
            assert rule["labels"]["instatus_component"] == component, f"{export_name}:{uid}"
            assert rule["labels"]["impact"] == "user-experience", f"{export_name}:{uid}"
            assert rule["noDataState"] == no_data, f"{export_name}:{uid}"
            assert rule["for"] in {"10m", "15m"}, f"{export_name}:{uid}"
            assert rule["notification_settings"]["receiver"] == "Omi - Services Alerting (Telegram)"
            math_nodes = [d["model"]["expression"] for d in rule["data"] if d["model"].get("type") == "math"]
            if gate is not None:
                assert math_nodes == [gate], f"{export_name}:{uid}"
            else:
                assert not math_nodes, f"{export_name}:{uid}"


def test_page_class_success_rules_pair_numerator_and_denominator_from_one_emitter():
    """A success ratio is only meaningful when both sides come from the same counter."""
    for export_name, rules in _all_rule_exports().items():
        for uid, journey in (
            ("omi-journey-capture-success-critical", "capture_finalization"),
            ("omi-journey-pusher-success-critical", "pusher_session"),
            ("omi-journey-chat-success-critical", "chat_response"),
        ):
            exprs = [d["model"]["expr"] for d in rules[uid]["data"] if d["model"].get("expr")]
            assert all(
                f'omi_journey_terminal_total{{journey="{journey}"' in e for e in exprs[1:]
            ), f"{export_name}:{uid}"
            assert f'omi_journey_accepted_total{{journey="{journey}"}}' in exprs[0], f"{export_name}:{uid}"


def test_finalization_queue_rules_read_the_replicated_series_correctly():
    """The age reads the pod with the newest summary, since a pod that lost the lease keeps its last age."""
    for export_name, rules in _all_rule_exports().items():
        age_expr = rules["omi-capture-oldest-nonterminal"]["data"][0]["model"]["expr"]
        assert age_expr == (
            "max(last_over_time(listen_finalization_oldest_nonterminal_age_seconds[30m]) and on(pod) "
            "(last_over_time(listen_finalization_summary_last_success_timestamp_seconds[30m]) == "
            "scalar(max(last_over_time(listen_finalization_summary_last_success_timestamp_seconds[30m])))))"
        ), export_name
        assert rules["omi-capture-oldest-nonterminal"]["data"][0]["relativeTimeRange"]["from"] == 1800, export_name
        panel = next(p for p in json.loads(RESILIENCE_DASHBOARD.read_text())["panels"] if p["id"] == 9)
        (drawn,) = [t["expr"] for t in panel["targets"] if "oldest_nonterminal" in t["expr"]]
        assert drawn == age_expr, export_name
        dead_expr = rules["omi-capture-dead-letter-surge"]["data"][0]["model"]["expr"]
        assert dead_expr == "sum(increase(listen_finalization_dead_letter_total[1h]))", export_name


def test_finalization_summary_freshness_separates_stale_from_never_published():
    stale_expr = "time() - max(max_over_time(listen_finalization_summary_last_success_timestamp_seconds[30m])) > 900"
    absent_expr = "absent_over_time(listen_finalization_summary_last_success_timestamp_seconds[30m])"
    for export_name, rules in _all_rule_exports().items():
        stale = rules["omi-capture-summary-stale"]
        assert stale["data"][0]["model"]["expr"] == stale_expr, export_name
        assert stale["data"][0]["relativeTimeRange"]["from"] == 1800, export_name
        assert stale["data"][2]["model"]["conditions"][0]["evaluator"]["params"] == [0]
        assert stale["for"] == "5m", export_name
        assert stale["labels"]["severity"] == "critical", export_name
        assert stale["noDataState"] == "OK", export_name

        never_published = rules["omi-capture-summary-never-published"]
        assert never_published["data"][0]["model"]["expr"] == absent_expr, export_name
        assert never_published["data"][0]["relativeTimeRange"]["from"] == 1800, export_name
        assert never_published["for"] == "30m", export_name
        assert never_published["labels"]["severity"] == "warning", export_name
        assert never_published["noDataState"] == "OK", export_name
        assert "not a page" in never_published["annotations"]["threshold"], export_name


def test_live_stt_evidence_loss_rules_are_volume_gated_settlement_proxies():
    for export_name, rules in _all_rule_exports().items():
        warning = rules["omi-stt-evidence-loss"]
        critical = rules["omi-stt-evidence-loss-critical"]
        for rule, duration, threshold, severity in (
            (warning, "30m", "0.01", "warning"),
            (critical, "10m", "0.03", "critical"),
        ):
            assert rule["for"] == duration, f"{export_name}:{rule['uid']}"
            assert rule["data"][0]["relativeTimeRange"]["from"] == 900
            assert rule["data"][1]["relativeTimeRange"]["from"] == 900
            assert "increase(omi_stt_cost_routing_settlements_total" in rule["data"][0]["model"]["expr"]
            assert "$A >= 100 && $B > " + threshold == rule["data"][2]["model"]["expression"]
            assert "omi_stt_fleet_health_write_dropped_total" in rule["data"][1]["model"]["expr"]
            assert "omi_stt_cost_routing_evidence_errors_total" in rule["data"][1]["model"]["expr"]
            assert "omi_stt_cost_routing_emission_ack_errors_total" in rule["data"][1]["model"]["expr"]
            assert "Settlement-normalized proxy" in rule["annotations"]["threshold"]
            assert "day of data" in rule["annotations"]["threshold"]
            assert rule["labels"]["severity"] == severity
        assert warning["uid"] != critical["uid"]


def test_live_stt_gate_sentinel_is_excluded_from_provider_health_and_alerted_separately():
    for export_name, rules in _all_rule_exports().items():
        provider = rules["omi-stt-fallback-leg-dead"]
        gate = rules["omi-stt-gate-unavailable"]
        # The leg rule allowlists real provider legs, so the vendor gate sentinel can never match it.
        for node in provider["data"][:2]:
            assert STT_FALLBACK_LEG_SELECTOR in node["model"]["expr"], export_name
            assert "vendor" not in node["model"]["expr"], export_name
        assert 'to_mode="vendor"' in gate["data"][0]["model"]["expr"], export_name
        # Admitted-cohort ratio with a volume floor, plus a label-independent
        # all-sessions guard: the chronic presence-gate level on non-admitted
        # sessions (p50 ~24%, p90 ~50%) must not page, and a missing demand_cohort
        # label must not hide an outage.
        expr = gate["data"][0]["model"]["expr"]
        assert 'omi_listen_demand_failure_detail_total{job="backend-listen-metrics",demand_cohort="admitted"' in expr
        assert 'demand_cohort="admitted"}[15m])) >= 50' in expr, export_name
        guard = expr[expr.index('"all_sessions_guard"') - 600 :]
        assert "omi_fallback_total" in guard and "> 0.6)" in guard and ">= 100" in guard, export_name
        assert gate["data"][2]["model"]["conditions"][0]["evaluator"] == {"params": [0], "type": "gt"}, export_name
        assert gate["for"] == "15m", export_name
        assert 'reason="gate_unavailable"' in gate["data"][0]["model"]["expr"], export_name
        assert gate["folderUID"] == provider["folderUID"], export_name
        assert gate["notification_settings"]["receiver"] == provider["notification_settings"]["receiver"]


def test_backend_sync_alert_sums_revisions_and_states_before_its_service_threshold():
    rules = _all_rule_exports()
    for export_name, rule_set in rules.items():
        rule = rule_set["cew97x299of7kb"]
        query = rule["data"][0]["model"]["timeSeriesList"]
        assert query["crossSeriesReducer"] == "REDUCE_SUM", export_name
        assert query["groupBys"] == [], export_name
        assert rule["data"][2]["model"]["conditions"][0]["evaluator"]["params"] == [72]


RESILIENCE_DASHBOARD = MONITORING / "dashboards/omi-services/resilience-fallbacks.json"
SILENT_FAILURE_PANELS = {
    PRE_ROUTE_REJECTION_RULE: "12",
    "omi-llm-gateway-lane-failure-ratio": "13",
    LANE_ZERO_SUCCESS_RULE: "13",
    SIGNAL_DEAD_RULE: "14",
    CHAT_TRAFFIC_ZERO_RULE: "13",
}


def test_silent_failure_alerts_link_a_panel_that_shows_their_own_signal():
    """ "Confirm it in the linked panel" is only actionable if the panel plots it."""
    dashboard = json.loads(RESILIENCE_DASHBOARD.read_text(encoding="utf-8"))
    panels = {str(panel["id"]): panel for panel in dashboard["panels"]}
    metric_for_panel = {
        "12": "llm_gateway_request_rejections_total",
        "13": "llm_gateway_requests_total",
        "14": "omi_journey_accepted_total",
    }

    for panel_id, metric in metric_for_panel.items():
        assert panel_id in panels, f"resilience dashboard is missing panel {panel_id}"
        assert any(metric in target["expr"] for target in panels[panel_id]["targets"]), panel_id

    for export_name, rules in _all_rule_exports().items():
        for uid, panel_id in SILENT_FAILURE_PANELS.items():
            annotations = rules[uid]["annotations"]
            assert annotations["__dashboardUid__"] == dashboard["uid"], f"{export_name}:{uid}"
            assert annotations["__panelId__"] == panel_id, f"{export_name}:{uid}"


JOURNEY_SELECTOR = re.compile(r'journey="([a-z_]+)"')
JOURNEY_METRIC_PREFIXES = ("omi_journey_", "omi_client_journey_")
# A journey may be exempt from liveness coverage only while its counter provably
# cannot arrive. Each entry needs a reason and must be deleted in the same change
# that makes the counter reachable. chat_response was the last exemption: its
# counter now arrives through the verified Cloud Run metrics bridge (#11998,
# #12146 measured a live ~28MB / 52,662-series prod scrape), and the liveness
# rule covers it with a chat-agent-lane traffic gate.
LIVENESS_EXEMPT_JOURNEYS: dict[str, str] = {}


def _journeys_alerted_on(rules: dict[str, dict]) -> dict[str, set[str]]:
    alerted: dict[str, set[str]] = {}
    for uid, rule in rules.items():
        if uid == SIGNAL_DEAD_RULE:
            continue
        for query in rule["data"]:
            expression = query["model"].get("expr") or ""
            if not any(prefix in expression for prefix in JOURNEY_METRIC_PREFIXES):
                continue
            for journey in JOURNEY_SELECTOR.findall(expression):
                alerted.setdefault(journey, set()).add(uid)
    return alerted


def test_every_alerted_journey_is_covered_by_the_liveness_rule():
    """An alert whose input counter is dead does not fail loudly — it goes quiet.

    omi-journey-chat-fail sat armed and unfirable for its entire existence
    because omi_journey_accepted_total{journey="chat_response"} is emitted from
    an unscraped Cloud Run process. A desktop chat outage then ran for roughly
    19 hours with no page. Adding a journey alert without liveness coverage
    recreates that exact hole, so it fails here instead.
    """
    for export_name, rules in _all_rule_exports().items():
        liveness = rules[SIGNAL_DEAD_RULE]["data"][0]["model"]["expr"]
        # Client live delivery has a distinct, traffic-gated counter-silence
        # warning. Do not weaken coverage or mutate the existing generic rule.
        liveness += " " + rules["omi-slo-live-signal-dead"]["data"][0]["model"]["expr"]
        covered = set(JOURNEY_SELECTOR.findall(liveness))
        covered |= (
            set(re.findall(r'journey=~"([a-z_|]+)"', liveness)[0].split("|"))
            if re.findall(r'journey=~"([a-z_|]+)"', liveness)
            else set()
        )

        for journey, uids in _journeys_alerted_on(rules).items():
            if journey in LIVENESS_EXEMPT_JOURNEYS:
                assert LIVENESS_EXEMPT_JOURNEYS[journey].strip(), journey
                assert (
                    journey not in covered
                ), f"{export_name}: {journey} is both exempt and covered — delete the exemption"
                continue
            assert journey in covered, (
                f"{export_name}: {journey} is alerted on by {sorted(uids)} but is not covered by "
                f"{SIGNAL_DEAD_RULE}. Either add it to the liveness rule or record why its counter "
                f"cannot arrive in LIVENESS_EXEMPT_JOURNEYS."
            )


def test_liveness_exemptions_are_documented_in_the_runbook():
    runbook = (REPO / SILENT_FAILURE_RUNBOOK).read_text(encoding="utf-8")

    for journey in LIVENESS_EXEMPT_JOURNEYS:
        assert journey in runbook, f"{journey} is exempt from liveness coverage but the runbook does not say why"


def test_no_alert_applies_a_counter_function_to_a_stackdriver_gauge():
    """rate()/increase()/irate() over a stackdriver_ series is always a bug.

    stackdriver_exporter publishes Cloud Monitoring DELTA metrics as GAUGES whose
    value is the count for one alignment window. A counter function over that
    returns a plausible wrong number instead of an error -- which is exactly how
    two Firestore cost alerts shipped in #12193 that could never cross their
    thresholds: rate() read 75.7 where real volume was ~936/sec. Read volume must
    be recovered with avg_over_time(avg(...))/60.

    Failure-Class: FC-alert-never-provably-fired
    """
    offenders = set()
    counter_fn_over_stackdriver = re.compile(r"\b(?:rate|irate|increase)\s*\(\s*[^)]*\bstackdriver_")
    for _export_name, rules in _all_rule_exports().items():
        for uid, rule in rules.items():
            for node in rule.get("data", []):
                expr = (node.get("model") or {}).get("expr")
                if isinstance(expr, str) and counter_fn_over_stackdriver.search(expr):
                    offenders.add(uid)
    new_offenders = offenders - COUNTER_FN_ON_GAUGE_DEBT
    assert not new_offenders, (
        "rate()/irate()/increase() applied to a stackdriver_ gauge in: "
        + ", ".join(sorted(new_offenders))
        + ". Use avg_over_time(avg(<metric>)[<window>:<step>]) / 60 for a per-second rate."
    )
    stale = COUNTER_FN_ON_GAUGE_DEBT - offenders
    assert not stale, (
        "these UIDs were fixed or removed -- delete them from COUNTER_FN_ON_GAUGE_DEBT so the "
        "ratchet keeps tightening: " + ", ".join(sorted(stale))
    )


START_FAIL_RULE = "omi-cr-start-fail"
START_FAIL_LOG_METRIC = MONITORING / "cloud-run-start-failures.log-metric.json"
START_FAIL_EXPR = (
    'sum by (service_name) (sum_over_time(logging_googleapis_com:user_omi_cloud_run_instance_start_failures'
    '{monitored_resource="cloud_run_revision",project_id="based-hardware",service_name!="omi-grafana"}[5m]))'
)


def test_cloud_run_instance_start_fail_alert_reads_a_bounded_log_counter():
    """2026-09-01: minScale kept /health green while new Cloud Run instances failed to start.

    The rule used to query Cloud Logging rows. Its reduce rejected them ("input
    data must be a wide series") and execErrState=OK turned every evaluation into
    Normal, so it could never fire. It now reads a log-based counter through GMP.
    sum_over_time, not increase: on a GMP DELTA log metric increase() returns no
    sample for a single-point window and extrapolates otherwise (measured
    2026-12-03 on user_backend_route_5xx: 459 vs 393 vs 388 log entries).
    """
    metric = json.loads(START_FAIL_LOG_METRIC.read_text(encoding="utf-8"))
    assert metric["name"] == "omi_cloud_run_instance_start_failures"
    assert metric["metricDescriptor"]["metricKind"] == "DELTA"
    assert metric["metricDescriptor"]["valueType"] == "INT64"
    assert not metric.get("labelExtractors")  # resource labels only; no unbounded log labels
    assert metric["disabled"] is False
    assert 'resource.type="cloud_run_revision"' in metric["filter"]
    assert 'textPayload:"STARTUP TCP probe failed"' in metric["filter"]
    assert 'textPayload:"instance could not start successfully"' in metric["filter"]
    for rules in _all_rule_exports().values():
        rule = rules[START_FAIL_RULE]
        assert rule["title"] == "Cloud Run - instance start failures"
        assert rule["noDataState"] == "OK"
        assert rule["execErrState"] == "KeepLast"
        assert rule["for"] == "5m"
        assert rule["labels"]["severity"] == "critical"
        assert rule["labels"]["instatus_component"] == "api"
        assert rule["labels"]["impact"] == "product"
        nodes = {node["refId"]: node for node in rule["data"]}
        query = nodes["A"]
        assert query["datasourceUid"] == "gmp-cloud-run"
        assert query["model"]["datasource"] == {"type": "prometheus", "uid": "gmp-cloud-run"}
        assert query["model"]["expr"] == START_FAIL_EXPR
        assert f"user_{metric['name']}" in query["model"]["expr"]
        assert nodes["B"]["model"]["expression"] == "$A > 0"
        assert nodes["C"]["model"]["type"] == "reduce"
        assert nodes["C"]["model"]["expression"] == "B"
        assert nodes["C"]["model"]["reducer"] == "last"
        assert rule["condition"] == "C"
        assert "omi-grafana" in rule["annotations"]["scope"]


def test_every_reduce_node_names_its_reducer():
    """A reduce node without a reducer fails every evaluation.

    omi-listen-audio-decode-failures shipped a reduce node with no "reducer"
    (2026-10-15); every tick failed with "[sse.parseError] failed to parse
    expression [D]: no reducer specified" and KeepLast hid it as Normal.
    """
    missing = sorted(
        f"{export_name}:{uid}:{node['refId']}"
        for export_name, rules in _all_rule_exports().items()
        for uid, rule in rules.items()
        for node in rule["data"]
        if (node.get("model") or {}).get("type") == "reduce"
        and not (isinstance(node["model"].get("reducer"), str) and node["model"]["reducer"])
    )
    assert not missing, f"reduce nodes without a reducer: {missing}"


STT_CHAIN_EXHAUSTED_RATIO_EXPR = (
    'sum(increase(omi_fallback_total{job="backend-listen-metrics",component="stt_selection",'
    'outcome="exhausted"}[5m])) / clamp_min(sum(increase(omi_listen_accepted_total'
    '{job="backend-listen-metrics"}[5m])), 1)'
)
STT_CHAIN_EXHAUSTED_TRAFFIC_EXPR = 'sum(increase(omi_listen_accepted_total{job="backend-listen-metrics"}[5m]))'
# omi-stt-fallback-leg-dead reads GMP (gmp-cloud-run), approved by David on 2026-12-03 despite the
# 5 % per-point value gate: fire/no-fire matched at 289/289 shadow points with wide margins, and the
# in-cluster query cannot finish inside the evaluation timeout (evidence:
# omi-workspace data/run-2026-12-03-core-features-dashboard/alert-shadow/, 2026-12-02T21:00Z-2026-12-03T21:00Z).
STT_FALLBACK_LEG_GMP_SCOPE = (
    'project_id="based-hardware",cluster="prod-omi-gke",namespace="prod-omi-backend",'
    'job="prod-omi-backend-listen-bulk"'
)
# Only provider-to-provider legs count. The old to_mode denylist also matched one-way markers that can
# only emit degraded and a selection marker, so it fired on a design bug, not a dead leg (evidence:
# omi-workspace data/run-2026-12-03-core-features-dashboard/fallback-leg/, 2026-12-03). Both modes are allowlisted and
# capability, allocation and config refusals are excluded.
STT_FALLBACK_LEG_SELECTOR = (
    'component=~"stt_selection|stt_live_session",from_mode=~"parakeet|modulate|soniox|deepgram",'
    'to_mode=~"parakeet|modulate|soniox|deepgram",'
    'reason!~"capability_mismatch|allocation_rejected|config_incomplete"'
)
STT_FALLBACK_LEG_ATTEMPTS_EXPR = (
    'sum by (to_mode) (increase(omi_fallback_total{'
    + STT_FALLBACK_LEG_GMP_SCOPE
    + ','
    + STT_FALLBACK_LEG_SELECTOR
    + '}[6h]))'
    ' unless on(to_mode) label_replace(max by (provider) (omi_stt_provider_retired{'
    + STT_FALLBACK_LEG_GMP_SCOPE
    + '} == 1),'
    ' "to_mode", "$1", "provider", "(.*)")'
)
# Retired providers (e.g. Deepgram) are intentionally unfunded and must not page.
# to_mode="unavailable" is the no-provider-left sentinel: it can never recover, so
# including it made the rule fire on every evaluation (2026-10-13 replay).
STT_FALLBACK_LEG_RECOVERED_EXPR = (
    'sum by (to_mode) (increase(omi_fallback_total{'
    + STT_FALLBACK_LEG_GMP_SCOPE
    + ','
    + STT_FALLBACK_LEG_SELECTOR
    + ',outcome="recovered"}[6h])) or sum by (to_mode) '
    '(increase(omi_fallback_total{' + STT_FALLBACK_LEG_GMP_SCOPE + ',' + STT_FALLBACK_LEG_SELECTOR + '}[6h])) * 0'
)
STT_PROVIDER_BUDGET_EXPR = (
    '(sum by (provider) (increase(omi_stt_stream_close_total{job="backend-listen-metrics",'
    'reason="provider_budget_exhausted"}[5m])) > 0 or max by (provider) '
    '(omi_stt_provider_circuit_open{job="backend-listen-metrics",kind="account"}) == 1) '
    'unless on (provider) (max by (provider) (omi_stt_provider_retired{job="backend-listen-metrics"} == 1))'
)
STT_PROVIDER_RETIRED_EXPR = '(max by (provider) (omi_stt_provider_retired{job="backend-listen-metrics"} == 1))'
STT_CHAIN_EXHAUSTION_RULES = {
    "omi-stt-chain-exhausted-warn": ("warning", "$A >= 50 && $B > 0.35", "10m"),
    "omi-stt-chain-exhausted-page": ("critical", "$A >= 50 && $B > 0.60", "5m"),
}


def test_stt_chain_exhaustion_alerts_ratio_listen_accepted_on_the_listen_job():
    """initialize_stt deaths never built a LiveSTTAttempt, so the 10% live-STT
    ratio is blind to them. These rules watch omi_fallback_total exhausted over
    the socket-accept counter that does increment at /v4/listen accept.
    """
    for export_name, rules in _all_rule_exports().items():
        for uid, (severity, gate, pending) in STT_CHAIN_EXHAUSTION_RULES.items():
            rule = rules[uid]
            assert rule["labels"]["severity"] == severity, f"{export_name}:{uid}"
            assert rule["labels"]["impact"] == "user-experience", f"{export_name}:{uid}"
            assert rule["noDataState"] == "OK", f"{export_name}:{uid}"
            assert rule["for"] == pending, f"{export_name}:{uid}"
            exprs = [d["model"]["expr"] for d in rule["data"] if d["model"].get("expr")]
            assert exprs[0] == STT_CHAIN_EXHAUSTED_TRAFFIC_EXPR, f"{export_name}:{uid}"
            assert exprs[1] == STT_CHAIN_EXHAUSTED_RATIO_EXPR, f"{export_name}:{uid}"
            math_nodes = [d["model"]["expression"] for d in rule["data"] if d["model"].get("type") == "math"]
            assert math_nodes == [gate], f"{export_name}:{uid}"
            assert "increase(" in exprs[1] and "rate(" not in exprs[1], f"{export_name}:{uid}"
            assert 'job="backend-listen-metrics"' in exprs[1], f"{export_name}:{uid}"
            assert "evaluated_bad" in rule["annotations"], f"{export_name}:{uid}"
            assert "evaluated_good" in rule["annotations"], f"{export_name}:{uid}"
            assert "0.817" in rule["annotations"]["evaluated_bad"], f"{export_name}:{uid}"
            assert "0.251" in rule["annotations"]["evaluated_good"], f"{export_name}:{uid}"
            assert rule["annotations"]["__dashboardUid__"] == "omi-resilience-fallbacks"
            assert rule["annotations"]["__panelId__"] == "15"


def test_stt_fallback_leg_dead_alert_zero_fills_legs_with_no_recovered_series():
    """A to_mode that never recovered produces no recovered series; without the
    `or ... * 0` term, 100% handshake failure (Deepgram since 2026-09-14) is silent.
    """
    for export_name, rules in _all_rule_exports().items():
        rule = rules["omi-stt-fallback-leg-dead"]
        assert rule["labels"]["severity"] == "warning", export_name
        assert rule["noDataState"] == "OK", export_name
        assert rule["for"] == "30m", export_name
        queries = [d for d in rule["data"] if d["model"].get("expr")]
        for query in queries:
            assert query["datasourceUid"] == "gmp-cloud-run", export_name
            assert query["model"]["datasource"] == {"type": "prometheus", "uid": "gmp-cloud-run"}, export_name
        exprs = [d["model"]["expr"] for d in queries]
        assert exprs[0] == STT_FALLBACK_LEG_ATTEMPTS_EXPR, export_name
        assert exprs[1] == STT_FALLBACK_LEG_RECOVERED_EXPR, export_name
        math_nodes = [d["model"]["expression"] for d in rule["data"] if d["model"].get("type") == "math"]
        assert math_nodes == ["$A >= 50 && $B < 1"], export_name
        assert "evaluated_bad" in rule["annotations"], export_name
        assert "recovered=0" in rule["annotations"]["evaluated_bad"], export_name
        assert 'component=~"stt_selection|stt_live_session"' in exprs[0], export_name
        assert 'component="other"' not in exprs[0], export_name
        assert rule["annotations"]["__panelId__"] == "16"


def test_stt_provider_budget_alert_pages_on_typed_stream_closes():
    """Monthly/quota exhaustion is never transient. The 2026-09-19 Soniox
    organization_monthly_budget_exhausted outage closed every hop and was
    unpaged for 27.5h because recovered was recorded at connect.

    2026-09-26 revision: the alert is per provider (the aggregated form carried
    no signal — Deepgram kept it firing for days) and subtracts deployment-
    retired providers so an intentionally unfunded leg (hosted Deepgram, per
    the 2026-09 cost ruling) cannot page forever.

    2026-09-26 review fix: budget closes stop the moment pods open the 30m
    account bench (no dial, no close), so the increase() term alone went green
    mid-outage and flapped on every half-open probe. The rule now also holds
    while the per-pod account breaker gauge is open and only resolves once the
    cooldown has cleared — i.e. after a top-up actually took effect.
    """
    for export_name, rules in _all_rule_exports().items():
        rule = rules["omi-stt-provider-budget"]
        assert len(rule["uid"]) < 40, export_name
        assert rule["labels"]["severity"] == "critical", export_name
        assert rule["labels"]["impact"] == "product", export_name
        assert rule["noDataState"] == "OK", export_name
        assert rule["for"] == "2m", export_name
        exprs = [d["model"]["expr"] for d in rule["data"] if d["model"].get("expr")]
        assert exprs[0] == STT_PROVIDER_BUDGET_EXPR, export_name
        assert "sum by (provider)" in exprs[0], export_name
        # The or-union must be parenthesized: `unless` binds tighter than `or`,
        # so without the parens the retired exclusion would only guard the gauge
        # term and budget closes on a retired provider would page forever.
        assert exprs[0].startswith("("), export_name
        union_close = exprs[0].index(") unless on (provider)")
        union = exprs[0][1:union_close]
        assert " > 0 or " in union, export_name
        assert 'reason="provider_budget_exhausted"' in union, export_name
        assert 'kind="account"' in union, export_name
        assert "unless on (provider)" in exprs[0], export_name
        assert "omi_stt_provider_retired" in exprs[0], export_name
        math_nodes = [d["model"]["expression"] for d in rule["data"] if d["model"].get("type") == "math"]
        assert math_nodes == ["$A > 0"], export_name
        assert "top up" in rule["annotations"]["summary"].lower(), export_name
        assert "evaluated_bad" in rule["annotations"], export_name
        assert "evaluated_good" in rule["annotations"], export_name
        assert "gauge=1" in rule["annotations"]["evaluated_bad"], export_name
        assert rule["annotations"]["__panelId__"] == "18"


LIVE_TRANSCRIPTION_SUCCESS_RULE = "omi-live-transcription-success-low"
LIVE_TRANSCRIPTION_SUCCESS_TOTAL_EXPR = (
    'sum(increase(omi_live_session_transcript_outcome_total{job="backend-listen-metrics",'
    'outcome=~"transcribed|no_transcript"}[5m]))'
)
LIVE_TRANSCRIPTION_SUCCESS_RATIO_EXPR = (
    '(sum(increase(omi_live_session_transcript_outcome_total{job="backend-listen-metrics",'
    'outcome="transcribed"}[5m])) or vector(0)) / clamp_min(sum(increase('
    'omi_live_session_transcript_outcome_total{job="backend-listen-metrics",'
    'outcome=~"transcribed|no_transcript"}[5m])), 1)'
)


def test_live_transcription_success_alert_measures_the_user_felt_outcome():
    """The headline SLI: did this session get any transcript?

    2026-09-26 incident: ~34.8k of ~35k sessions failed for hours and nothing
    paged, because every existing rule watched provider plumbing instead of
    the session outcome. too_short sessions stay out of the denominator so
    quiet nights cannot page, and the >= 50 volume guard keeps no-data healthy.
    Failed reconnect sockets are counted as no_transcript, so a reconnect storm
    grows the denominator and cannot hide a near-zero success ratio.
    """
    for export_name, rules in _all_rule_exports().items():
        rule = rules[LIVE_TRANSCRIPTION_SUCCESS_RULE]
        assert len(rule["uid"]) < 40, export_name
        assert rule["labels"]["severity"] == "critical", export_name
        assert rule["labels"]["impact"] == "user-experience", export_name
        assert rule["noDataState"] == "OK", export_name
        assert rule["for"] == "10m", export_name
        exprs = [d["model"]["expr"] for d in rule["data"] if d["model"].get("expr")]
        assert exprs[0] == LIVE_TRANSCRIPTION_SUCCESS_TOTAL_EXPR, export_name
        assert exprs[0] != exprs[1], export_name
        assert 'outcome="transcribed"' in exprs[1], export_name
        assert 'outcome="too_short"' not in exprs[1], export_name
        assert "clamp_min" in exprs[1], export_name
        math_nodes = [d["model"]["expression"] for d in rule["data"] if d["model"].get("type") == "math"]
        assert math_nodes == ["$A >= 50 && $B < 0.90"], export_name
        assert rule["notification_settings"]["receiver"] == "Omi - Services Alerting (Telegram)", export_name
        assert (REPO / rule["annotations"]["runbook"]).is_file(), export_name


def test_soniox_budget_exhaustion_alert_pages_from_a_close_in_five_minutes():
    uid = "omi-soniox-budget-exhausted"
    expected_expr = (
        'sum(increase(omi_stt_stream_close_total{job="backend-listen-metrics",provider="soniox",'
        'reason="provider_budget_exhausted"}[5m]))'
    )
    for export_name, rules in _all_rule_exports().items():
        rule = rules[uid]
        assert rule["title"] == "Soniox balance exhausted — top up now", export_name
        assert rule["annotations"]["summary"] == "Soniox balance exhausted — top up now", export_name
        assert rule["labels"]["alert_identity"] == uid, export_name
        assert rule["labels"]["severity"] == "critical", export_name
        assert rule["for"] == "0s", export_name
        exprs = [node["model"]["expr"] for node in rule["data"] if node["model"].get("expr")]
        assert exprs == [expected_expr], export_name
        math_nodes = [node["model"]["expression"] for node in rule["data"] if node["model"].get("type") == "math"]
        assert math_nodes == ["$A > 0"], export_name
        nodes = {node["refId"]: node["model"] for node in rule["data"]}
        assert rule["condition"] == "D", export_name
        assert nodes["D"]["type"] == "reduce", export_name
        assert nodes["D"]["expression"] == "C", export_name
        assert nodes["C"]["expression"] == "$A > 0", export_name


def test_modulate_fallback_alert_names_the_operator_lever():
    for export_name, rules in _all_rule_exports().items():
        incident = rules["omi-modulate-failing-soniox"]
        assert "Modulate failing" in incident["annotations"]["summary"], export_name
        assert "Soniox availability" in incident["annotations"]["summary"], export_name
        assert "Soniox runway" not in incident["annotations"]["summary"], export_name
        assert "traffic on Soniox" in incident["annotations"]["summary"], export_name
        assert incident["notification_settings"]["receiver"] == "Omi - Services Alerting (Telegram)"


def test_live_transcription_success_alert_fires_when_no_transcribed_series_exists():
    """All no_transcript, zero transcribed must page, not read as No Data.

    sum() of a selector with no series is an empty vector, not 0; empty /
    number is No Data in Grafana math, and noDataState=OK would store the rule
    as healthy through a rolling restart straight into a total outage (every
    pod fresh, no outcome child incremented yet). The numerator zero-fills via
    `or vector(0)` — the same defense omi-stt-fallback-leg-dead uses for a
    recovered series that was never born — and the emitter pre-creates all
    three outcome children at process start so the numerator is a real series.
    """
    for export_name, rules in _all_rule_exports().items():
        rule = rules[LIVE_TRANSCRIPTION_SUCCESS_RULE]
        exprs = [d["model"]["expr"] for d in rule["data"] if d["model"].get("expr")]
        assert exprs[1] == LIVE_TRANSCRIPTION_SUCCESS_RATIO_EXPR, export_name
        numerator = exprs[1][: exprs[1].index(") / clamp_min")]
        assert numerator.startswith("("), export_name
        assert numerator.endswith("or vector(0)"), export_name
        # only the numerator is zero-filled: the denominator (the volume
        # guard's subject) must stay a plain sum so a quiet night is still
        # No Data / OK rather than a 0-ratio page.
        denominator = exprs[1][exprs[1].index("clamp_min") :]
        assert "or vector(0)" not in denominator, export_name
        assert "or vector(0)" not in exprs[0], export_name
        # evaluated_bad must name the zero-transcribed contract case.
        assert "no transcribed series" in rule["annotations"]["evaluated_bad"], export_name


def test_stt_leg_error_rate_reads_a_metric_every_connect_path_emits():
    """omi_stt_leg_attempts_total is configured-chain-only and was empty in prod
    while the chain was off (2026-09-26 incident: the rule could never fire).
    The rule now reads omi_stt_provider_connect_total, which both the legacy
    order and the configured chain record, and excludes retired providers.
    """
    for export_name, rules in _all_rule_exports().items():
        rule = rules["omi-stt-leg-error-rate"]
        expressions = " ".join(d["model"].get("expr", "") for d in rule["data"])
        assert "omi_stt_leg_attempts_total" not in expressions, export_name
        assert "omi_stt_provider_connect_total" in expressions, export_name
        assert 'outcome="failure"' in expressions, export_name
        assert "unless on (provider)" in expressions, export_name
        assert STT_PROVIDER_RETIRED_EXPR in expressions, export_name
        assert 'job="backend-listen-metrics"' in expressions, export_name
        assert rule["noDataState"] == "OK", export_name
        assert "omi-stt-chain-terminal" not in rules, export_name


# Series only the configured-order chain (STT_CONNECT_ORDER_FROM_CONFIG) ever
# increments: declared in utils/stt/live_metrics.py, .inc()-ed solely from
# utils/stt/live_chain.py. Being declared is not being emitted — while the
# chain was off in prod both series were permanently empty and the rules
# reading them were unfirable (the exact failure this gate family cites).
CHAIN_ONLY_STT_SERIES = {
    "omi_stt_leg_attempts_total": "utils/stt/live_chain.py",
    "omi_stt_chain_exhausted_total": "utils/stt/live_chain.py",
}


def test_alert_rules_do_not_read_chain_only_series_without_documenting_the_dependency():
    """Failure-Class: FC-alert-never-provably-fired

    Declaring a Counter in backend source is not proof a rule can fire: these
    chain-only series sit at zero/absent on any deployment without the
    configured chain. A rule may read one only if its scope annotation names
    the series AND the configured-chain dependency it is betting on.
    """
    for export_name, rules in _all_rule_exports().items():
        for uid, rule in rules.items():
            expressions = " ".join(d["model"].get("expr", "") for d in rule.get("data", []))
            for series, emitter in CHAIN_ONLY_STT_SERIES.items():
                if series not in expressions:
                    continue
                scope = rule["annotations"].get("scope", "")
                assert series in scope and "configured chain" in scope.lower(), (
                    f"{export_name}:{uid} reads {series}, incremented only from {emitter} on the "
                    f"configured-order chain: an empty series on every deployment without it "
                    "(FC-alert-never-provably-fired). Document the dependency in the rule's "
                    "scope annotation or read the every-path counter instead."
                )


# Metrics that legitimately come from outside the backend source tree. Each
# entry must name its emitter; anything not listed here and not declared in
# backend source as a Counter/Gauge/Histogram fails the gate below. This is an
# exact-name ratchet, not a prefix family: a typo inside a family (kube_,
# container_, stackdriver_, ...) must fail exactly like an omi_* typo does, so
# adding a new external metric to a rule requires naming it here.
EXTERNAL_ALERT_METRICS = {
    "up": "Prometheus builtin target health",
    "scrape_samples_scraped": "Prometheus builtin per-scrape sample count",
    # kube-state-metrics
    "kube_deployment_spec_replicas": "kube-state-metrics",
    "kube_deployment_status_replicas": "kube-state-metrics",
    "kube_deployment_status_replicas_ready": "kube-state-metrics",
    "kube_endpoint_address": "kube-state-metrics",
    "kube_horizontalpodautoscaler_status_target_metric": "kube-state-metrics",
    "kube_node_info": "kube-state-metrics",
    "kube_pod_container_resource_limits": "kube-state-metrics",
    "kube_pod_container_status_restarts_total": "kube-state-metrics",
    "kube_pod_info": "kube-state-metrics",
    "kube_pod_status_phase": "kube-state-metrics",
    "kube_pod_status_ready": "kube-state-metrics",
    "namespace_workload_pod:kube_pod_owner:relabel": "kube-state-metrics relabeling rule",
    # cAdvisor
    "container_memory_working_set_bytes": "cAdvisor",
    # prometheus-stackdriver-exporter
    "stackdriver_firestore_instance_firestore_googleapis_com_document_read_count": "prometheus-stackdriver-exporter",
    # GMP Cloud Monitoring native metric (gmp-cloud-run datasource)
    "cloudtasks_googleapis_com:queue_task_attempt_count": "Cloud Tasks native queue acknowledgements",
    "firestore_googleapis_com:document_read_count": "GMP Cloud Monitoring native metric",
    "stackdriver_https_lb_rule_loadbalancing_googleapis_com_https_backend_request_count": "prometheus-stackdriver-exporter",
    "stackdriver_internal_http_lb_rule_loadbalancing_googleapis_com_https_internal_backend_latencies_bucket": (
        "prometheus-stackdriver-exporter"
    ),
    "stackdriver_internal_http_lb_rule_loadbalancing_googleapis_com_https_internal_backend_latencies_count": (
        "prometheus-stackdriver-exporter"
    ),
    "stackdriver_monitoring_last_scrape_error": "prometheus-stackdriver-exporter",
    # Workspace gate runner (infra/metrics/pipeline-census/gate.py) writes a
    # node_exporter textfile; it is not a backend process.
    "omi_pipeline_ledger_gate_receipt_generated_at_seconds": "workspace census gate textfile",
    "omi_pipeline_ledger_gate_verdict": "workspace census gate textfile",
    "omi:batch_gpu_auto_floor_peak": "kube-prometheus-stack/prod_omi_monitoring_values.yaml",
    "omi_go_batch_cohere_decisions_total": "backend-go/cmd/workerd/cohere_lane.go",
    "omi_go_batch_cohere_fallback_total": "backend-go/internal/adapters/sessionstore/cohere.go",
    "omi_go_batch_extra_try_total": "backend-go/internal/adapters/sessionstore/second_error.go",
    "omi_go_batch_gpu_handover_total": "backend-go/internal/adapters/sessionstore/routes.go",
    "omi_go_batch_route_chunks_total": "backend-go/internal/adapters/sessionstore/routes.go",
    "omi_go_batch_route_oldest_runnable_age_seconds": "backend-go/cmd/workerd/session_routes.go",
    "omi_go_batch_session_audio_oldest_owed_seconds": "backend-go/cmd/workerd/session_audio.go",
    "omi_go_batch_session_audio_unmarked": "backend-go/cmd/workerd/playback_sample.go",
    "omi_go_batch_session_audio_expiring": "backend-go/cmd/workerd/playback_sample.go",
    "omi_go_batch_session_audio_sample_age_seconds": "backend-go/cmd/workerd/playback_sample.go",
    "omi_go_batch_session_audio_copy_not_kept": "backend-go/cmd/workerd/playback_sample.go",
    "omi_go_batch_session_audio_pull_waiting": "backend-go/cmd/workerd/playback_sample.go",
    "omi_go_batch_unpublished_sessions_over_1h": "backend-go/cmd/workerd/ages.go",
    "omi_go_batch_sampler_leader": "backend-go/cmd/workerd/leader.go",
    "omi_session_privacy_pending_age_seconds": "backend-go/cmd/workerd/session_privacy_purge.go",
    "omi_session_privacy_purge_failures_total": "backend-go/cmd/workerd/session_privacy_purge.go",
    # Cloud Logging declarations, queried directly through GMP (never the local exporter).
    "logging_googleapis_com:user_omi_pipeline_upload_admission_503": "batch-projection/log-metrics.json",
    "logging_googleapis_com:user_omi_pipeline_firestore_contention_exhausted": "batch-projection/log-metrics.json",
    "logging_googleapis_com:user_omi_pipeline_owner_drain_advanced_count": "batch-projection/log-metrics.json",
    "logging_googleapis_com:user_omi_pipeline_owner_drain_advanced_sum": "batch-projection/log-metrics.json",
    "logging_googleapis_com:user_omi_pipeline_owner_drain_claim_busy": "batch-projection/log-metrics.json",
    "logging_googleapis_com:user_omi_cloud_run_instance_start_failures": "cloud-run-start-failures.log-metric.json",
}

# Backend counters whose alert may arrive before the producer lands. Both reason
# counters are now declared by utils/observability/reasons.py (#22422).
# The scan-loop family is declared by database/guarded_scan.py (SCA-7909).
PENDING_BACKEND_ALERT_METRICS: dict[str, str] = {}

_METRIC_DECLARATION = re.compile(r"(?:Counter|Gauge|Histogram|GaugeMetricFamily)\(\s*['\"]([a-zA-Z0-9_:]+)['\"]")
_PROMQL_KEYWORDS = frozenset(
    {
        "sum",
        "by",
        "without",
        "increase",
        "rate",
        "irate",
        "avg_over_time",
        "max_over_time",
        "min_over_time",
        "count_over_time",
        "sum_over_time",
        "last_over_time",
        "stddev_over_time",
        "quantile_over_time",
        "absent",
        "absent_over_time",
        "clamp_min",
        "clamp_max",
        "vector",
        "scalar",
        "or",
        "and",
        "unless",
        "on",
        "ignoring",
        "group_left",
        "group_right",
        "offset",
        "bool",
        "histogram_quantile",
        "topk",
        "bottomk",
        "quantile",
        "count",
        "max",
        "min",
        "avg",
        "sort",
        "sort_desc",
        "label_replace",
        "delta",
        "idelta",
        "deriv",
        "predict_linear",
        "resets",
        "changes",
        "abs",
        "ceil",
        "floor",
        "round",
        "sgn",
        "exp",
        "ln",
        "log2",
        "log10",
        "sqrt",
        "time",
        "day_of_week",
        "hour",
        "timestamp",
    }
)
_PROMQL_GROUP_CLAUSE = re.compile(r"\b(?:by|on|ignoring|without|group_left|group_right)\s*\([^)]*\)")
_HISTOGRAM_SUFFIXES = ("_bucket", "_sum", "_count")


def _declared_backend_metric_names() -> set[str]:
    names: set[str] = set()
    for path in (REPO / "backend").rglob("*.py"):
        text = str(path)
        if "/tests/" in text or "/testing/" in text or "/.venv/" in text:
            continue
        source = path.read_text(encoding="utf-8", errors="ignore")
        names |= set(_METRIC_DECLARATION.findall(source))
        if path == REPO / 'backend/utils/translation_core/metrics.py':
            # Translation creates or reuses registered counters through this helper.
            names.update(re.findall(r"_counter\(\s*['\"]([a-zA-Z0-9_:]+)['\"]", source))
        # Resolve the bounded lifecycle helper's literal prefixes through its
        # real collector, rather than allowlisting names no producer emits.
        for prefix in re.findall(r"PhaseMetrics\(\s*['\"]([a-zA-Z0-9_:]+)['\"]", source):
            registry = CollectorRegistry()
            PhaseMetrics(prefix, ['state'], registry=registry)
            names.update(metric.name for metric in registry.collect())
        if path in (
            REPO / 'backend/utils/executors.py',
            REPO / 'backend/utils/conversations/pipeline_ledger_metrics.py',
        ):
            # These helpers construct/reuse registered Gauge objects with fixed names.
            names |= set(re.findall(r"_gauge\(\s*['\"]([a-zA-Z0-9_:]+)['\"]", path.read_text(encoding='utf-8')))
    # The standalone probe emits text exposition directly. Read a real
    # populated snapshot so the gate follows its emitted sample names.
    probe = Probe()
    probe.sample = (1, 1, 0.0)
    names.update(
        sample.name
        for family in text_string_to_metric_families(probe.metrics().decode("utf-8"))
        for sample in family.samples
    )
    return names


# Scanned once at import (collection) time: the walk over backend source costs
# ~0.4s CPU, which would otherwise blow the fast-unit per-call budget.
DECLARED_BACKEND_METRIC_NAMES = _declared_backend_metric_names()


def _alert_expr_metric_names(expr: str) -> set[str]:
    # Drop label values, then grouping clauses, so only selectors remain.
    stripped = _PROMQL_GROUP_CLAUSE.sub(" ", re.sub(r'"[^"]*"', '""', expr))
    names = set()
    for match in re.finditer(r"\b([a-z_][a-z0-9_]*(?::[a-z_][a-z0-9_]*)*)\b", stripped):
        token = match.group(1)
        if token in _PROMQL_KEYWORDS:
            continue
        if re.search(rf"\b{re.escape(token)}\s*(?:=~?|![=~])", stripped):
            continue  # label key in a matcher (=, =~, != or !~)
        names.add(token)
    return names


def _is_external_alert_metric(token: str) -> bool:
    return token in EXTERNAL_ALERT_METRICS


def test_every_alert_expression_metric_is_emitted_in_backend_source():
    """An alert reading a metric nothing emits can never fire.

    Failure-Class: FC-alert-never-provably-fired

    omi-stt-chain-terminal and omi-stt-leg-error-rate read
    omi_stt_chain_exhausted_total / omi_stt_leg_attempts_total, which only the
    configured-order chain emits; with the chain off in prod both series were
    permanently empty and the rules were unfirable through the whole 2026-09-26
    incident. This gate fails when an alert expression references a metric
    name that is neither declared as a Counter/Gauge/Histogram anywhere in
    backend source nor explicitly allowlisted as an external emitter above.
    """
    declared = DECLARED_BACKEND_METRIC_NAMES
    recorded = queue_recording_names()
    assert declared, "metric declaration scan found nothing; the gate is broken"

    def _base(token: str) -> str:
        for suffix in _HISTOGRAM_SUFFIXES:
            if token.endswith(suffix):
                return token[: -len(suffix)]
        return token

    offenders: dict[str, set[str]] = {}
    for export_name, rules in _all_rule_exports().items():
        for uid, rule in rules.items():
            for node in rule.get("data", []):
                model = node.get("model") or {}
                expr = model.get("expr")
                is_promql = (
                    node.get("datasourceUid") == "prometheus"
                    or (model.get("datasource") or {}).get("type") == "prometheus"
                )
                if not is_promql or not isinstance(expr, str) or not expr:
                    continue
                for token in _alert_expr_metric_names(expr):
                    base = _base(token)
                    if (
                        base in declared
                        or token in declared
                        or (node.get("datasourceUid") == "gmp-cloud-run" and token in recorded)
                        or _is_external_alert_metric(token)
                        or base in PENDING_BACKEND_ALERT_METRICS
                        or token in PENDING_BACKEND_ALERT_METRICS
                    ):
                        continue
                    offenders.setdefault(token, set()).add(f"{export_name}:{uid}")
    assert not offenders, (
        "Alert expressions reference metric names no backend source declares (and that are not "
        "allowlisted external emitters): "
        + "; ".join(f"{token} <- {sorted(uids)}" for token, uids in sorted(offenders.items()))
        + ". Emit the metric or allowlist the external emitter. Failure-Class: FC-alert-never-provably-fired"
    )


def test_pending_backend_alert_metric_allowances_expire_when_the_producer_lands():
    """The companion producer PR should replace these temporary allowlist entries."""
    assert not (set(PENDING_BACKEND_ALERT_METRICS) & DECLARED_BACKEND_METRIC_NAMES)


# Cloud Logging tokens counted by Grafana rules, mapped to the Cloud Run
# services that actually emit them. A query that pins resource.labels.service_name
# to a set that is not exactly those emitters either watches a service that
# never produces the numerator (permanently 0) or drops the service that does.
# Measured 2026-09-21 00:00–18:00Z on based-hardware:
#   created: 9626, all backend-sync-backfill; backend-sync created = 0
#   merged:  21482 backend-sync-backfill + 757 backend-sync
CLOUD_LOGGING_TOKEN_EMITTERS = {
    "omi_sync_intake outcome=created": frozenset({"backend-sync-backfill"}),
    "omi_sync_intake outcome=merged": frozenset({"backend-sync", "backend-sync-backfill"}),
}
_SERVICE_NAME_PIN = re.compile(r'resource\.labels\.service_name="([^"]+)"')


def test_dispatch_alert_and_panel_require_positive_traffic():
    rule = _split_rules()['bfobs1syncenq01']
    dash = json.loads((MONITORING / 'dashboards/omi-services/resilience-fallbacks.json').read_text())
    panel = next(p for p in dash['panels'] if str(p['id']) == rule['annotations']['__panelId__'])
    query = rule['data'][0]
    target = panel['targets'][0]
    assert query['datasourceUid'] == target['datasource']['uid'] == 'gmp-cloud-run'
    assert rule['noDataState'] == 'NoData'
    expr = query['model']['expr']
    assert expr == target['expr']
    assert expr.count('omi_sync_dispatch_attempts_total') == 2 and 'mode="enqueue_uncertain"' in expr
    assert expr.endswith(' > 0)') and 'clamp_min' not in expr


def test_sync_intake_fragmentation_alert_uses_cloud_logging_until_scrape_exists():
    """backend-sync is not in the Cloud Run metrics exporter allowlist, so a
    Prometheus alert on omi_sync_intake_total would be permanently empty=healthy.
    """
    for export_name, rules in _all_rule_exports().items():
        rule = rules["omi-sync-intake-fragmented"]
        assert rule["labels"]["severity"] == "warning", export_name
        assert rule["noDataState"] == "OK", export_name
        assert rule["execErrState"] == "OK", export_name
        queries = [d for d in rule["data"] if d.get("datasourceUid") == "deuxlwt1d569sb"]
        assert len(queries) == 2, export_name
        created, merged = (q["model"]["queryText"] for q in queries)
        created_services = set(_SERVICE_NAME_PIN.findall(created))
        merged_services = set(_SERVICE_NAME_PIN.findall(merged))
        assert created_services == {"backend-sync-backfill"}, export_name
        assert merged_services == {"backend-sync", "backend-sync-backfill"}, export_name
        assert 'omi_sync_intake outcome=created' in created
        assert 'omi_sync_intake outcome=merged' in merged
        assert "jsonPayload.message" in created and "textPayload" in created
        math_nodes = [d["model"]["expression"] for d in rule["data"] if d["model"].get("type") == "math"]
        assert math_nodes == ["$C >= 100 && $C / ($C + $D + 0.001) > 0.80"], export_name
        assert "9626" in rule["annotations"]["evaluated_good"], export_name
        assert "0.302" in rule["annotations"]["evaluated_good"], export_name
        assert rule["annotations"]["__panelId__"] == "17"


def test_cloud_logging_alert_filters_pin_only_services_that_emit_the_counted_token():
    """A Logging count whose service_name pin is not the token's emitters cannot fire.

    omi-sync-intake-fragmented watched backend-sync for
    ``omi_sync_intake outcome=created``. That service emitted zero created
    lines (measured 2026-09-21 00:00–18:00Z); the numerator was permanently 0.
    """
    for export_name, rules in _all_rule_exports().items():
        for uid, rule in rules.items():
            for node in rule.get("data", []):
                model = node.get("model") or {}
                datasource = model.get("datasource") or {}
                if datasource.get("type") != "googlecloud-logging-datasource":
                    continue
                query = model.get("queryText") or ""
                pinned = set(_SERVICE_NAME_PIN.findall(query))
                if not pinned:
                    continue
                for token, emitters in CLOUD_LOGGING_TOKEN_EMITTERS.items():
                    if token not in query:
                        continue
                    assert pinned == emitters, (
                        f"{export_name}:{uid} log filter for {token!r} pins "
                        f"{sorted(pinned)} but emitters are {sorted(emitters)}"
                    )


def test_stt_exhaustion_dashboard_panels_plot_the_alerted_series():
    dashboard = json.loads(RESILIENCE_DASHBOARD.read_text(encoding="utf-8"))
    panels = {panel["id"]: panel for panel in dashboard["panels"]}
    assert "omi_fallback_total" in panels[15]["targets"][0]["expr"]
    assert 'outcome="exhausted"' in panels[15]["targets"][0]["expr"]
    assert "omi_listen_accepted_total" in panels[15]["targets"][0]["expr"]
    assert 'job="backend-listen-metrics"' in panels[15]["targets"][0]["expr"]
    assert "omi_fallback_total" in panels[16]["targets"][0]["expr"]
    assert 'outcome="recovered"' in panels[16]["targets"][0]["expr"]
    assert "to_mode" in panels[16]["targets"][0]["expr"]
    assert "stt_live_session" in panels[16]["targets"][0]["expr"]
    assert "omi_sync_intake_total" in panels[17]["targets"][0]["expr"]
    assert "Scrape gap" in panels[17]["description"]
    assert "omi_stt_stream_close_total" in panels[18]["targets"][0]["expr"]
    assert "provider_budget_exhausted" in panels[18]["fieldConfig"]["defaults"]["description"]


def test_windowed_live_stt_rules_cover_admission_and_pre_audio_failures():
    """September 19 account outage: failover success must not hide exhausted accounts.

    2026-09-26: omi-stt-chain-terminal is deleted (it read the configured-chain-only
    omi_stt_chain_exhausted_total, empty in prod while the chain was off) and
    omi-stt-leg-error-rate reads the every-path connect counter instead.
    """
    expected = {
        'omi-stt-leg-error-rate': ('omi_stt_provider_connect_total', 'by (provider)'),
        'omi-stt-account-state': ('omi_stt_stream_close_total', 'reason="provider_auth_rejected"'),
        'omi-stt-window-saturated': ('omi_stt_window_sessions_active', 'omi_stt_window_sessions_capacity'),
        LIVE_TRANSCRIPTION_SUCCESS_RULE: ('omi_live_session_transcript_outcome_total', 'clamp_min'),
    }
    for rules in _all_rule_exports().values():
        for uid, metrics in expected.items():
            rule = rules[uid]
            expressions = ' '.join(d['model'].get('expr', '') for d in rule['data'])
            assert all(metric in expressions for metric in metrics), uid
            assert 'job="backend-listen-metrics"' in expressions
            assert rule['noDataState'] == 'OK'
            assert any('$A' in d['model'].get('expression', '') for d in rule['data'])
            assert (REPO / rule['annotations']['runbook']).is_file()


LISTEN_DASHBOARD = MONITORING / "dashboards/gke/backend-listen.json"


def test_backend_listen_dashboard_has_live_transcription_health_row():
    """The 2026-09-26 incident had no panel answering 'did sessions get
    transcripts, and which provider is benched'. The row the headline alert
    links to must plot the alerted series: headline %, per-provider sessions
    served and connect success, breaker-open pods, and error classes.
    """
    dashboard = json.loads(LISTEN_DASHBOARD.read_text(encoding="utf-8"))
    panels = {panel["id"]: panel for panel in dashboard["panels"]}
    row = panels[16]
    assert row["type"] == "row"
    assert row["title"] == "Live transcription health"

    exprs = {panel_id: " ".join(t["expr"] for t in panels[panel_id]["targets"]) for panel_id in range(17, 23)}
    assert "omi_live_session_transcript_outcome_total" in exprs[17]
    assert 'outcome="transcribed"' in exprs[17]
    assert "omi_live_session_transcript_outcome_total" in exprs[18]
    assert "omi_live_stt_accepted_total" in exprs[19]
    assert "omi_stt_provider_connect_total" in exprs[20]
    assert 'outcome="success"' in exprs[20]
    assert "omi_stt_provider_retired" in exprs[20]
    assert "omi_stt_provider_circuit_open" in exprs[21]
    assert "omi_stt_provider_connect_total" in exprs[22]
    assert "error_class" in exprs[22]
    for panel_id in range(17, 23):
        assert 'job="backend-listen-metrics"' in exprs[panel_id], panel_id
    # Success percentages are red below the 90% floor and green above it: the
    # 2026-09-26 review caught these steps inverted (green base, red at 90),
    # which painted a healthy 99% line red and a 10% outage green.
    for panel_id in (17, 20):
        steps = panels[panel_id]["fieldConfig"]["defaults"]["thresholds"]["steps"]
        assert steps == [
            {"color": "red", "value": 0},
            {"color": "green", "value": 90},
        ], panel_id


# ---------------------------------------------------------------------------
# Structural PromQL syntax gate: every Prometheus expression in every rule
# export and dashboard must at least balance its braces/brackets/parens and
# use only label-matcher selector blocks. No PromQL parser is a backend
# dependency, so this is deliberately structural — but it is exactly the class
# of defect the 2026-09-26 review caught (an extra `}` before the range
# selector made two shipped panels error instead of plotting while every
# substring-based assertion stayed green).
# ---------------------------------------------------------------------------
_GRAFANA_VARIABLE = re.compile(r"\$(?:__\w+|\{[^}]*\}|\w+)")
_PROMQL_LABEL_MATCHERS = re.compile(
    r"^\{\s*(?:(?:\"[a-zA-Z_][a-zA-Z0-9_]*\"|[a-zA-Z_][a-zA-Z0-9_]*)\s*(?:=~|!~|!=|=)\s*"
    r"(?:\"[^\"]*\"|'[^']*'|`[^`]*`)"
    r"(?:\s*,\s*(?:\"[a-zA-Z_][a-zA-Z0-9_]*\"|[a-zA-Z_][a-zA-Z0-9_]*)\s*(?:=~|!~|!=|=)\s*"
    r"(?:\"[^\"]*\"|'[^']*'|`[^`]*`))*)?\s*\}$"
)


def _mask_promql_strings(normalized: str) -> str | None:
    """Blank out string literals so their contents cannot unbalance the check.

    Returns None when a literal is unterminated (itself a syntax error).
    """

    out: list[str] = []
    i = 0
    while i < len(normalized):
        char = normalized[i]
        if char in "\"'`":
            end = normalized.find(char, i + 1)
            if end == -1:
                return None
            out.append(char + "n" + char)
            i = end + 1
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _promql_syntax_errors(expr: str) -> list[str]:
    normalized = _GRAFANA_VARIABLE.sub("5m", expr)
    masked = _mask_promql_strings(normalized)
    if masked is None:
        return ["unterminated string literal"]
    errors: list[str] = []
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: list[str] = []
    for char in masked:
        if char in "([{":
            stack.append(char)
        elif char in ")]}":
            if not stack or stack[-1] != pairs[char]:
                errors.append(f"unbalanced {char!r}")
                break
            stack.pop()
    if not errors and stack:
        errors.append(f"unclosed {stack[-1]!r}")
    for match in re.finditer(r"\{[^{}]*\}", masked):
        if not _PROMQL_LABEL_MATCHERS.match(match.group(0)):
            errors.append(f"brace block {match.group(0)[:50]!r} is not a label-matcher selector")
    return errors


def _prometheus_exprs_from_node(node: object, where: str) -> list[tuple[str, str]]:
    """Every Prometheus expr in one dashboard JSON tree.

    Grafana's usual panel shape carries the datasource on the panel and leaves
    each target as a bare ``{expr, legendFormat, refId}``; those targets inherit
    the panel's Prometheus datasource and are live queries. Loki panels share
    that shape, so inheritance only follows an explicit panel-level prometheus
    datasource. Stackdriver targets expose ``promQLQuery.expr`` (a different
    dialect) instead of ``expr`` and never match.
    """
    found: list[tuple[str, str]] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            datasource = node.get("datasource")
            if isinstance(node.get("expr"), str) and isinstance(datasource, dict):
                if datasource.get("type") == "prometheus":
                    found.append((where, node["expr"]))
            if isinstance(datasource, dict) and datasource.get("type") == "prometheus":
                targets = node.get("targets")
                if isinstance(targets, list):
                    for target in targets:
                        if (
                            isinstance(target, dict)
                            and target.get("datasource") is None
                            and isinstance(target.get("expr"), str)
                        ):
                            found.append((where, target["expr"]))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(node)
    return found


def _dashboard_prometheus_exprs() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for path in sorted((MONITORING / "dashboards").rglob("*.json")):
        found.extend(
            _prometheus_exprs_from_node(json.loads(path.read_text(encoding="utf-8")), str(path.relative_to(REPO)))
        )
    return found


def test_every_prometheus_expression_in_alerts_and_dashboards_is_well_formed():
    """Prometheus rejects a syntactically invalid expr at query time, so the
    panel errors instead of plotting and the alert errors instead of firing —
    while every name-based contract assertion stays green. Both the rule
    exports and the dashboards they link to must at least parse structurally.
    """
    checked = 0
    offenders: dict[str, set[str]] = {}
    for export_name, rules in _all_rule_exports().items():
        for uid, rule in rules.items():
            for node in rule.get("data", []):
                model = node.get("model") or {}
                expr = model.get("expr")
                is_promql = (
                    node.get("datasourceUid") == "prometheus"
                    or (model.get("datasource") or {}).get("type") == "prometheus"
                )
                if not is_promql or not isinstance(expr, str) or not expr:
                    continue
                checked += 1
                for error in _promql_syntax_errors(expr):
                    offenders.setdefault(error, set()).add(f"{export_name}:{uid}")
    for where, expr in _dashboard_prometheus_exprs():
        checked += 1
        for error in _promql_syntax_errors(expr):
            offenders.setdefault(error, set()).add(where)
    assert checked > 100, "the scan found too few exprs; the gate is broken"
    assert not offenders, "PromQL syntax errors in alert/dashboard expressions: " + "; ".join(
        f"{error} <- {sorted(places)}" for error, places in sorted(offenders.items())
    )


def test_inherited_datasource_targets_join_the_promql_gate():
    """A target without its own datasource inherits the panel's, so a bare
    ``{expr, refId}`` under a prometheus panel is a live Prometheus query.
    Round 3 of the 2026-09-26 review: 82 such targets (omi-translation,
    parakeet-asr-monitoring, deepgram-self-hosted, omi-services-overview) were
    skipped, so the extra ``}`` that broke two shipped panels passed this gate
    everywhere the datasource lived on the panel.
    """
    panel: dict = {
        "datasource": {"type": "prometheus", "uid": "prometheus"},
        "targets": [
            {"expr": 'sum(rate(omi_x_total{outcome="failure"}}[$__rate_interval]))', "refId": "A"},
        ],
    }
    exprs = [expr for _, expr in _prometheus_exprs_from_node(panel, "synthetic.json")]
    assert exprs == [panel["targets"][0]["expr"]]
    assert _promql_syntax_errors(exprs[0]), "an unbalanced brace in an inherited target must fail the gate"

    # Non-prometheus panels keep the same shape and must not contribute, and a
    # target that names its own datasource is judged by that datasource alone.
    loki_panel = {
        "datasource": {"type": "loki", "uid": "loki"},
        "targets": [{"expr": 'sum(count_over_time({job="omi"}[5m]))}', "refId": "A"}],
    }
    mixed_panel = {
        "datasource": {"type": "prometheus", "uid": "prometheus"},
        "targets": [
            {"expr": "invalid loki } syntax", "refId": "A", "datasource": {"type": "loki", "uid": "loki"}},
        ],
    }
    assert _prometheus_exprs_from_node(loki_panel, "synthetic.json") == []
    assert _prometheus_exprs_from_node(mixed_panel, "synthetic.json") == []


REDIS_CACHE_CONN_WARN = "omi-redis-cache-conn-warn"
REDIS_CACHE_CONN_WARN_EXPR = (
    'sum(increase(omi_fallback_total{job=~"backend-listen-metrics|pusher-metrics",component="other",'
    'from_mode="cache_write",reason=~"auth_error|connection_error|timeout",outcome="degraded"}[10m])) or vector(0)'
)
REDIS_CACHE_CONN_TRAFFIC_EXPR = 'sum(increase(omi_listen_accepted_total{job="backend-listen-metrics"}[5m]))'
REDIS_CACHE_CONN_RATIO_EXPR = (
    'sum(increase(omi_fallback_total{job=~"backend-listen-metrics|pusher-metrics",component="other",'
    'from_mode="cache_write",reason=~"auth_error|connection_error|timeout",outcome="degraded"}[5m])) '
    '/ clamp_min(sum(increase(omi_listen_accepted_total{job="backend-listen-metrics"}[5m])), 1)'
)


def test_redis_cache_connection_alerts_watch_listen_and_pusher_fail_open():
    """Auth and connection fail-opens are omi_fallback_total, the same signal sibling rules use.

    capacity_full stays on its own reason so a maxmemory event does not page this rule.
    Sustained errors warn. The pilot pages on either qualifying traffic impact
    or a fresh failed PING even when there are no listen accepts.
    """
    selector = f'{{job="omi-redis-serving-probe",target="{REDIS_PAGER_TARGET}"}}'
    attempt = f'omi_redis_authenticated_ping_last_attempt_seconds{selector}'
    expected_page_expr = (
        f'((({REDIS_CACHE_CONN_RATIO_EXPR}) > bool 0.5)\n'
        f' * ({REDIS_CACHE_CONN_TRAFFIC_EXPR} >= bool 50) == 1)\n'
        f'or on() max((omi_redis_authenticated_ping_success{selector}\n'
        f' and ({attempt} >= time() - 90)\n'
        f' and ({attempt} <= time())) == bool 0)'
    )
    for export_name, rules in _all_rule_exports().items():
        warn = rules[REDIS_CACHE_CONN_WARN]
        page = rules[REDIS_PAGER_UID]
        assert warn["ruleGroup"] == "Resilience", export_name
        assert warn["for"] == "10m", export_name
        assert warn["noDataState"] == "OK", export_name
        assert warn["labels"]["severity"] == "warning", export_name
        assert warn["labels"]["impact"] == "infrastructure", export_name
        assert warn["labels"]["component"] == "live-transcription", export_name
        assert warn["data"][0]["model"]["expr"] == REDIS_CACHE_CONN_WARN_EXPR, export_name
        assert warn["data"][0]["relativeTimeRange"]["from"] == 600, export_name
        assert warn["data"][2]["model"]["conditions"][0]["evaluator"] == {"params": [0], "type": "gt"}, export_name
        assert "capacity_full" not in warn["data"][0]["model"]["expr"], export_name

        assert page["ruleGroup"] == "Resilience", export_name
        assert page["for"] == "5m", export_name
        assert page["noDataState"] == page["execErrState"] == "KeepLast", export_name
        assert page["labels"]["severity"] == "critical", export_name
        assert page["labels"]["impact"] == "user-experience", export_name
        assert page["labels"]["paging_target"] == REDIS_PAGER_TARGET, export_name
        assert page["data"][0]["model"]["expr"] == expected_page_expr, export_name
        assert page["data"][1]["model"]["expression"] == "A", export_name
        assert page["data"][2]["model"]["expression"] == "B", export_name
        assert page["condition"] == page["data"][2]["refId"] == "C", export_name
        assert page["data"][2]["model"]["conditions"][0]["evaluator"] == {"params": [0], "type": "gt"}, export_name
        assert page["notification_settings"]["receiver"] == REDIS_PAGER_RECEIVER, export_name
        assert "capacity_full" not in page["data"][0]["model"]["expr"], export_name


def test_retired_loki_alerts_cannot_reenter_canonical_sources():
    retired = json.loads((MONITORING / "retired-loki-alerts.json").read_text())
    retired_uids = {rule["uid"] for rule in retired["rules"]}
    assert retired_uids == {"afd0krbk1bugwf", "fewwk2goqfklcf", "devzd05c0bocgc", "df2a40h2fbjswe"}
    holds = json.loads((MONITORING / "metric-inventory.prod.json").read_text())["admission_holds"]
    assert retired_uids.isdisjoint(holds)
    for export_name, rules in _all_rule_exports().items():
        assert retired_uids.isdisjoint(rules), export_name


def test_llm_gateway_lane_failure_ratio_excludes_proactive_admission_refusals():
    # 2026-10-19: proactive-notification per-user/per-item admission caps
    # (proactivity_admission.call_limit) refuse before any provider call and
    # must not count as lane failures; other lanes' pre-provider errors still do.
    for export_name, rules in _all_rule_exports().items():
        expr = rules["omi-llm-gateway-lane-failure-ratio"]["data"][1]["model"]["expr"]
        assert (
            'lane_id="omi:auto:proactive-notification",error_class="invalid_request",provider="none"' in expr
        ), export_name
        assert expr.count('outcome!="success"') == 3, export_name


def test_live_stt_capacity_full_and_provider_terminal_alerts_are_per_target_and_volume_guarded():
    # 2026-10-19: Modulate legs connected cleanly while sessions exhausted on
    # capacity_full (mostly replay_ring_cap); connect-error alerts saw nothing.
    for export_name, rules in _all_rule_exports().items():
        capacity = rules["omi-stt-capacity-full-exhausted"]
        terminal = rules["omi-stt-provider-terminal-failure-ratio"]
        for rule in (capacity, terminal):
            assert rule["labels"]["severity"] == "warning", export_name
            assert rule["for"] == "30m", export_name
            assert rule["noDataState"] == "OK", export_name
        cap = {node["refId"]: node["model"] for node in capacity["data"]}
        assert "sum by (to_mode)" in cap["B"]["expr"], export_name
        assert 'reason="capacity_full",outcome="exhausted"' in cap["B"]["expr"], export_name
        assert cap["C"]["expression"] == "$A >= 100 && $B > 0.15", export_name
        assert "subtype=" in capacity["annotations"]["safe_next_action"], export_name
        term = {node["refId"]: node["model"] for node in terminal["data"]}
        assert "sum by (provider)" in term["A"]["expr"], export_name
        assert 'outcome="success"' in term["A"]["expr"], export_name
        assert "omi_live_stt_terminal_failures_total" in term["B"]["expr"], export_name
        assert term["C"]["expression"] == "$A >= 30 && $B > 0.75", export_name


def test_local_delivery_and_sync_budget_siblings_cover_reasons_the_capacity_rules_lost():
    # 2026-10-22: P34 (#23074) moved Soniox/Modulate local delivery deaths off
    # capacity_full, and Modulate's 429 "Insufficient credits" paged nothing
    # until #23234 typed it provider_budget_exhausted on sync jobs.
    for export_name, rules in _all_rule_exports().items():
        local = rules["omi-stt-local-delivery-exhausted"]
        assert local["labels"]["severity"] == "warning", export_name
        assert local["for"] == "30m", export_name
        nodes = {node["refId"]: node["model"] for node in local["data"]}
        assert (
            'reason=~"send_queue_full|replay_send_stalled|delivery_expired",outcome="exhausted"' in nodes["B"]["expr"]
        ), export_name
        assert nodes["C"]["expression"] == "$A >= 100 && $B > 0.02", export_name
        budget = rules["omi-sync-provider-budget-exhausted"]
        assert budget["labels"]["severity"] == "critical", export_name
        assert budget["for"] == "5m", export_name
        assert budget["data"][0]["datasourceUid"] == "gmp-cloud-run", export_name
        nodes = {node["refId"]: node["model"] for node in budget["data"]}
        assert 'outcome="provider_budget_exhausted"' in nodes["A"]["expr"], export_name
        assert "backend-sync|backend-sync-backfill" in nodes["A"]["expr"], export_name
        assert nodes["C"]["expression"] == "$A >= 3", export_name


def test_chat_journey_rules_require_a_failure_floor_before_firing():
    # 2026-10-19: ~22 chat terminals in a quiet half hour with 4 provider
    # rejects drove success to 0.81; the floor keeps that from paging.
    failures = 'sum(increase(omi_journey_terminal_total{journey="chat_response",outcome="failure"}[30m]))'
    for export_name, rules in _all_rule_exports().items():
        for uid, gate in (
            ("omi-journey-chat-success-critical", "$A >= 20 && $B < 0.90 && $E >= 5"),
            ("omi-journey-chat-fail", "$A >= 20 && $B > 0.10 && $E >= 5"),
        ):
            nodes = {node["refId"]: node["model"] for node in rules[uid]["data"]}
            assert nodes["E"]["expr"] == failures, f"{export_name}:{uid}"
            assert nodes["C"]["expression"] == gate, f"{export_name}:{uid}"


def test_live_stt_session_exhaustion_and_availability_escape_alerts():
    # 2026-10-20: a listen roll benched Soniox; with no target at stage 100 the
    # router's availability escape served benched Modulate and session
    # exhaustion ran 6-11% for over an hour with no alert.
    for export_name, rules in _all_rule_exports().items():
        ratio = {node["refId"]: node["model"] for node in rules["omi-stt-chain-exhausted-ratio"]["data"]}
        assert "omi_stt_chain_exhausted_total" in ratio["B"]["expr"], export_name
        assert ratio["C"]["expression"] == "$A >= 600 && $B > 0.08", export_name
        assert "[60m]" in ratio["B"]["expr"], export_name
        assert rules["omi-stt-chain-exhausted-ratio"]["for"] == "20m", export_name
        escape = rules["omi-stt-no-full-stage-target"]
        expr = escape["data"][0]["model"]["expr"]
        assert "min by (target)" in expr and "== 100" in expr, export_name
        # NaN is a pristine GateState (stage 100) and must count as full.
        assert "!=" in expr, export_name
        assert escape["data"][1]["model"]["expression"] == "$A == 0", export_name
        assert escape["for"] == "10m", export_name
        assert escape["noDataState"] == "OK", export_name


def test_sync_failure_reason_and_firestore_commit_exhaustion_alerts():
    # 2026-10-16: the fresh-lane switch raised sync upstream_error ~8x and went
    # unnoticed for 5 days; Firestore Commit RESOURCE_EXHAUSTED windows expire
    # in-flight transactions. Both must key on their real labels.
    for export_name, rules in _all_rule_exports().items():
        sync = {node["refId"]: node["model"] for node in rules["omi-sync-failure-reason-step"]["data"]}
        assert "sum by (namespace, outcome)" in sync["A"]["expr"], export_name
        assert "[7d] offset 60m" in sync["B"]["expr"], export_name
        # 2026-10-21: #22977 split internal failures out of upstream_error; a relabel
        # must not page, so a reason also needs the service's total failure share up.
        assert sync["C"]["expression"] == "$A >= 50 && $B > 3 && $G > 1.5", export_name
        assert "sum by (namespace) (" in sync["G"]["expr"], export_name
        assert "[7d] offset 60m" in sync["G"]["expr"], export_name
        assert "backend-integration" not in sync["A"]["expr"], export_name
        ceiling = rules["omi-sync-total-failure-share-ceiling"]
        ceiling_nodes = {node["refId"]: node["model"] for node in ceiling["data"]}
        assert ceiling_nodes["C"]["expression"] == "$A > 0.08 && $B >= 200", export_name
        assert "sum by (namespace)" in ceiling_nodes["A"]["expr"], export_name
        assert ceiling["labels"]["severity"] == "warning", export_name
        assert ceiling["for"] == "30m", export_name
        assert rules["omi-sync-failure-reason-step"]["labels"]["severity"] == "critical", export_name
        fs = rules["omi-firestore-commit-resource-exhausted"]
        filters = fs["data"][0]["model"]["timeSeriesList"]["filters"]
        assert "Commit" in filters and "RESOURCE_EXHAUSTED" in filters, export_name
        assert fs["data"][2]["model"]["expression"] == "$B > 10", export_name
        assert fs["for"] == "5m", export_name


def test_backfill_queue_wait_warning_uses_dispatched_histogram_and_sustained_p95():
    for rules in _all_rule_exports().values():
        rule = rules['omi-sync-backfill-queue-wait-high']
        assert rule['data'][0]['datasourceUid'] == 'gmp-cloud-run'
        assert rule['data'][0]['model']['expr'] == (
            'histogram_quantile(0.95, sum by (le) (rate(omi_sync_queue_wait_seconds_bucket{'
            'project_id="based-hardware",cluster="__run__",job="omi-cloud-run-application-metrics",'
            'namespace=~"backend-sync|backend-sync-backfill",lane="backfill"}[30m])))'
        )
        assert rule['data'][1]['model']['expression'] == '$A > 1800'
        assert rule['for'] == '30m' and rule['labels']['severity'] == 'warning'
        assert rule['noDataState'] == 'OK' and not rule['isPaused']
        assert rule['labels']['owner'] == 'planscost'
        assert rule['notification_settings'] == {
            'receiver': 'Omi - Services Alerting (Telegram)',
            'group_by': ['alertname'],
            'group_wait': '5m',
            'group_interval': '1h',
            'repeat_interval': '24h',
            'mute_time_intervals': ['omi-tier-silent'],
        }


def test_finalization_latched_states_have_dwell_stock_and_daily_loss_alerts():
    specs = {
        'omi-finalization-byok-dwell-info': (
            'max(listen_finalization_oldest_blocked_byok_age_seconds)',
            259200,
            'agent',
            '15m',
        ),
        'omi-finalization-dead-letter-stock': (
            'max(listen_finalization_jobs{status="dead_letter"})',
            1000,
            'agent',
            '15m',
        ),
        'omi-finalization-dead-letter-age': (
            'max(listen_finalization_oldest_dead_letter_age_seconds)',
            604800,
            'agent',
            '15m',
        ),
        'omi-finalization-byok-abandoned': (
            'max(listen_finalization_byok_session_abandoned_last_24h)',
            0,
            'agent',
            '0s',
        ),
    }
    for export_name, rules in _all_rule_exports().items():
        for uid, (expr, threshold, tier, pending) in specs.items():
            rule = rules[uid]
            assert rule['data'][0]['model']['expr'] == expr, (export_name, uid)
            assert rule['data'][0]['datasourceUid'] == 'prometheus'
            assert rule['data'][2]['model']['conditions'][0]['evaluator'] == {'params': [threshold], 'type': 'gt'}
            assert rule['for'] == pending
            assert rule['noDataState'] == 'NoData'
            assert rule['execErrState'] == 'KeepLast'
            assert not rule['isPaused']
            assert rule['labels'] == {
                'severity': 'critical' if tier == 'page' else 'warning',
                'instatus_component': 'speech-processing',
                'alert_identity': uid,
                'component': 'speech-processing',
                'impact': 'user-experience',
                'tier': tier,
                'audience': 'human' if tier == 'page' else 'agent',
                'owner': 'two-lane-lead',
            }
            assert rule['annotations']['runbook'] == 'backend/docs/listen_finalization_jobs.mdx'
            assert rule['annotations']['safe_next_action']
            assert rule['notification_settings']['receiver'] == 'Omi - Services Alerting (Telegram)'
            assert ('mute_time_intervals' in rule['notification_settings']) == (tier != 'page')


def test_missing_audio_waits_warn_and_have_their_own_panel():
    uid = 'omi-finalization-archive-waits'
    summary = 'last_over_time(listen_finalization_summary_last_success_timestamp_seconds[30m])'
    queries = [
        f'max(last_over_time({metric}[30m]) and on(pod) ({summary} == scalar(max({summary}))))'
        for metric in ('listen_finalization_oldest_archive_wait_age_seconds', 'listen_finalization_archive_waits')
    ]
    assert uid in json.loads((MONITORING / 'live-alert-gate.json').read_text())['uids']
    for export_name, rules in _all_rule_exports().items():
        rule = rules[uid]
        assert [node['model'].get('expr') for node in rule['data'][:2]] == queries, export_name
        assert rule['data'][2]['model']['expression'] == '$A > 86400 || $B > 50'
        assert (rule['condition'], rule['for'], rule['isPaused']) == ('D', '1h', False)
        # The gauges first appear with the backend-listen deploy that follows the rule import.
        assert rule['noDataState'] == 'OK'
        assert rule['labels'] == {**rules['omi-finalization-dead-letter-age']['labels'], 'alert_identity': uid}
        assert rule['labels']['severity'] == 'warning'
        assert rule['annotations']['__panelId__'] == '21'
    panels = {panel['id']: panel for panel in json.loads(RESILIENCE_DASHBOARD.read_text())['panels']}
    assert [target['expr'] for target in panels[21]['targets']] == queries[::-1]
    (age_axis,) = panels[21]['fieldConfig']['overrides']
    assert age_axis['matcher']['options'] == panels[21]['targets'][1]['legendFormat']
    assert {'id': 'custom.axisPlacement', 'value': 'right'} in age_axis['properties']


def test_lifecycle_pages_use_new_cohorts_freshness_and_imported_blind_companions():
    specs = {
        'omi-record-pending-dwell': ('omi_batch_record_pending', '', 7200, '10m'),
        'omi-enrichment-fresh-dwell': ('omi_enrichment_obligation', '{lane="fresh"}', 3600, '10m'),
        'omi-finalization-byok-dwell-page': ('omi_finalization_byok', '', 259200, '1h'),
    }
    gate = set(json.loads((MONITORING / 'live-alert-gate.json').read_text())['uids'])
    for rules in _all_rule_exports().values():
        for uid, (prefix, selector, threshold, pending) in specs.items():
            freshness = 900 if prefix == 'omi_batch_record_pending' else 1200
            page = rules[uid]
            assert page['data'][0]['model']['expr'] == (
                f'max({prefix}_new_oldest_age_seconds{selector} and ignoring(state, lane) '
                f'(time() - {prefix}_observed_at_seconds < {freshness}))'
            )
            assert page['data'][2]['model']['conditions'][0]['evaluator']['params'] == [threshold]
            assert page['for'] == pending
            assert page['noDataState'] == 'OK'
            assert page['labels']['tier'] == ('agent' if prefix == 'omi_finalization_byok' else 'page')
            assert page['isPaused'] is False
            if prefix != 'omi_finalization_byok':
                assert '2026-11-04T09:27Z' in page['annotations']['scope']
            assert page['notification_settings']['mute_time_intervals'] == (
                ['omi-tier-silent'] if prefix == 'omi_finalization_byok' else []
            )
            for suffix in ('', '-stale', '-blind'):
                rule = rules[uid + suffix]
                assert rule['uid'] in gate
                assert rule['annotations']['evidence_date'] == '2026-11-04'
                assert rule['annotations']['intended_final_threshold']
                if suffix:
                    assert rule['labels']['tier'] == 'agent'
                    assert rule['noDataState'] == 'Alerting'
                    assert prefix in rule['data'][0]['model']['expr']
    assert 'omi-record-nojob-dwell' not in gate
    assert {'omi-record-nojob-stock', 'omi-record-nojob-blind', 'omi-finalization-dead-letter-stock'} <= gate


def test_pair_page_uses_recent_jobs_and_stock_stays_agent_tier():
    gate = set(json.loads((MONITORING / 'live-alert-gate.json').read_text())['uids'])
    ids = {
        'omi-finalization-pair-drift',
        'omi-finalization-pair-stock',
        'omi-finalization-pair-drift-stale',
        'omi-finalization-pair-drift-blind',
        'omi-enrichment-summary-repair-stock',
        'omi-enrichment-repair-stock-stale',
    }
    assert ids <= gate
    for rules in _all_rule_exports().values():
        page = rules['omi-finalization-pair-drift']
        assert page['data'][0]['model']['expr'] == (
            'max((sum without(kind) (omi_finalization_pair_new_mismatch)) and '
            'topk by(leg) (1, omi_finalization_pair_observed_at_seconds) and '
            '(time() - omi_finalization_pair_observed_at_seconds < 2100))'
        )
        assert page['data'][2]['model']['conditions'][0]['evaluator']['params'] == [25]
        assert page['for'] == '30m' and page['noDataState'] == 'OK'
        assert page['labels']['tier'] == 'page'
        assert not page['notification_settings']['mute_time_intervals']
        assert '2026-11-04T09:27Z' in page['annotations']['scope']
        assert 'job.created_at' in page['annotations']['scope']
        assert rules['omi-finalization-pair-drift-stale']['data'][0]['model']['expr'] == (
            '(time() - min(max by(leg) (omi_finalization_pair_observed_at_seconds))) or vector(1e9)'
        )
        for uid in ids:
            rule = rules[uid]
            assert rule['annotations']['evidence_date'] == '2026-11-04'
            assert rule['annotations']['intended_final_threshold']
            if uid != page['uid']:
                assert rule['labels']['tier'] == 'agent'
                assert rule['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
            if uid.endswith(('-stale', '-blind')):
                assert rule['noDataState'] == 'Alerting'
        stock = rules['omi-finalization-pair-stock']
        assert stock['data'][0]['model']['expr'] == (
            'max((sum without(kind) (omi_finalization_pair_mismatch)) and '
            'topk by(leg) (1, omi_finalization_pair_observed_at_seconds))'
        )
        assert rules['omi-finalization-pair-drift-blind']['data'][0]['model']['expr'] == (
            'max(omi_finalization_pair_scan_truncated and '
            'topk by(leg) (1, omi_finalization_pair_observed_at_seconds) and '
            '(time() - omi_finalization_pair_observed_at_seconds < 2100)) or vector(1)'
        )
        repair = rules['omi-enrichment-summary-repair-stock']
        assert repair['data'][0]['model']['expr'] == 'max(omi_enrichment_summary_repair_count)'
        assert repair['data'][2]['model']['conditions'][0]['evaluator']['params'] == [100]
        assert 'not retry attempts or a retry cap' in repair['annotations']['scope']


def test_held_dead_letter_volume_is_agent_only_and_uses_reasoned_stock_plus_unique_expiry_rate():
    for export_name, rules in _all_rule_exports().items():
        rule = rules['omi-batch-held-expired-volume']
        nodes = {node['refId']: node['model'] for node in rule['data']}
        assert nodes['A']['expr'] == (
            'max(omi_batch_held_expired_units and '
            '(time() - omi_batch_held_expired_observed_at_seconds < 900)) or vector(0)'
        ), export_name
        assert nodes['B']['expr'] == 'sum(increase(omi_batch_held_expired_total[30m])) or vector(0)'
        assert nodes['C']['expr'] == '(time() - max(omi_batch_held_expired_observed_at_seconds)) or vector(1e9)'
        assert nodes['D']['expression'] == '($A > 100 && $C < 900) || $B > 10'
        assert rule['labels']['tier'] == rule['labels']['audience'] == 'agent'
        assert rule['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
        assert rule['for'] == '5m' and not rule['isPaused']
        assert 'legacy' in rule['annotations']['scope']
        assert 'projection_state=quarantine_held with held_expired_reason=held_expired' in rule['annotations']['scope']
        assert 'restorable' in rule['annotations']['safe_next_action']
        assert 'Never delete' in rule['annotations']['safe_next_action']


def test_pusher_storage_queue_and_memory_alerts_observe_fresh_current_state():
    expected = {
        'omi-pusher-storage-queue-warning': (256, '10m', 'agent'),
        'omi-pusher-storage-queue-critical': (512, '10m', 'page'),
        'omi-pusher-memory-working-set-high': (0.75, '15m', 'page'),
    }
    for export_name, rules in _all_rule_exports().items():
        for uid, (threshold, pending, tier) in expected.items():
            rule = rules[uid]
            assert rule['for'] == pending, export_name
            assert rule['labels']['tier'] == tier
            assert rule['labels']['audience'] == ('agent' if tier == 'agent' else 'human')
            assert rule['labels']['owner'] == 'omi-lifecycle'
            assert rule['noDataState'] == 'OK'
            assert rule['data'][2]['model']['conditions'][0]['evaluator'] == {'params': [threshold], 'type': 'gt'}
            assert {'evaluated_bad', 'evaluated_good', 'threshold', 'runbook'} <= rule['annotations'].keys()
            assert rule['annotations']['runbook'] == 'backend/docs/runbooks/audio-durable-outbox.md'
            expr = rule['data'][0]['model']['expr']
            assert 'rate(' not in expr and 'increase(' not in expr
            assert 'time() - timestamp(' in expr and '< 120' in expr
            if threshold > 1:
                selector = 'omi_executor_task_queued{job="pusher-metrics",executor="storage"}'
                assert expr == f'sum without (task) ({selector} and (time() - timestamp({selector}) < 120))'
            else:
                assert 'container_memory_working_set_bytes' in expr
                assert 'namespace="prod-omi-backend",container!="",image!=""' in expr
                assert 'workload="prod-omi-pusher",workload_type=~"deployment"' in expr
                assert expr.count('timestamp(') == 2  # memory AND workload-owner freshness
                assert expr.endswith('/ 3758096384')  # chart limit: 3.5 GiB


def test_pusher_pcm_refusals_are_sustained_agent_only_pressure():
    for export_name, rules in _all_rule_exports().items():
        rule = rules['omi-pusher-storage-pcm-refusals']
        assert rule['for'] == '30m', export_name
        assert rule['labels']['tier'] == 'agent' and rule['labels']['audience'] == 'agent'
        assert rule['labels']['owner'] == 'omi-lifecycle'
        assert rule['noDataState'] == 'OK'
        expr = rule['data'][0]['model']['expr']
        assert 'sum by (stage) (rate(omi_pusher_storage_pcm_refusals_total{job="pusher-metrics"}[5m])' in expr
        assert 'timestamp(' in expr and '< 120' in expr
        assert rule['data'][2]['model']['conditions'][0]['evaluator'] == {'params': [0], 'type': 'gt'}
        assert 'no receipt' in rule['annotations']['user_impact']
        assert 'PUSHER_STORAGE_PCM_BUDGET_MB' in rule['annotations']['safe_next_action']


def test_paid_hold_pages_through_the_queue_publisher():
    from paging.publisher import QUEUE_ROUTES
    from paging.queue_routes import QUEUE_PAGE_INSTANCES, QUEUE_SILENT_UIDS

    uid = 'omi-flow-cap-paid-hold-age'
    for rules in _all_rule_exports().values():
        rule = rules[uid]
        queue = rule['labels']['queue']
        assert uid in QUEUE_SILENT_UIDS
        assert queue in QUEUE_PAGE_INSTANCES[uid]
        assert (uid, queue) not in QUEUE_ROUTES
        assert rule['labels']['tier'] == rule['labels']['audience'] == 'agent'
        assert rule['labels']['severity'] == 'warning'
        assert rule['notification_settings']['receiver'] == 'Omi - Services Alerting (Telegram)'
        assert rule['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
        assert rule['annotations']['owner'] == 'Pipeline'
        assert rule['annotations']['review_by'] == '2026-12-23'
        expr = rule['data'][0]['model']['expr']
        assert 'omi_held_content_paid_oldest_age_seconds' in expr and '> 86400' in expr
        assert 'omi_held_content_paid_observed_at_seconds' in expr


def test_recovery_rules_require_repeated_failures_with_demand():
    for rules in _all_rule_exports().values():
        enrichment = rules['omi-enrichment-recovery-failing']['data'][0]['model']['expr']
        assert 'omi_recovery_failed_total' in enrichment and 'omi_recovery_attempted_total' in enrichment
        assert 'sum by (component)' in enrichment and '>= 3' in enrichment
        retry = rules['omi-summary-auto-retry-failing']['data'][0]['model']['expr']
        assert 'omi_summary_auto_retry_total' in retry and 'failed|error' in retry
        assert 'omi_recovery_attempted_total' in retry and '>= 3' in retry


def test_go_audio_conflict_needs_no_minimum_volume():
    for rules in _all_rule_exports().values():
        rule = rules['omi-go-session-audio-conflict']
        nodes = {node['refId']: node['model'] for node in rule['data']}
        assert (
            nodes['A']['expr']
            == 'sum(increase(omi_go_session_audio_chunks_total{cluster="__run__",outcome="conflict"}[30m]) '
            'or increase(omi_go_session_audio_chunks_total{namespace="prod-omi-backend",job="go-playback-saver",'
            'outcome="conflict"}[30m])) or vector(0)'
        )
        assert nodes['C']['expression'] == '$A > 0'


def test_go_audio_age_does_not_need_a_task_and_share_covers_both_savers():
    for rules in _all_rule_exports().values():
        age = rules['omi-go-session-audio-overdue']['data']
        assert age[0]['model']['expr'] == (
            'max(omi_go_batch_session_audio_oldest_owed_seconds{job="prod-omi-workerd"}) or vector(0)'
        )
        assert age[1]['model']['expression'] == '$A > 86400'
        share = rules['omi-go-session-audio-unsaved-share']['data'][0]['model']['expr']
        assert share.count('job="go-playback-saver"') == share.count('cluster="__run__"') == 3
        assert '>= 100' in share


def test_live_translation_failure_rate_pages_on_the_dashboard_population():
    for rules in _all_rule_exports().values():
        rule = rules['omi-live-translation-failure-rate']
        query, threshold, reduce = rule['data']
        assert query['datasourceUid'] == 'gmp-cloud-run'
        assert query['relativeTimeRange']['from'] == 86400
        # Success and failure counters have distinct labels. Union before summing
        # keeps either side alone and leaves the denominator absent if both vanish.
        scope = (
            '{project_id="based-hardware",cluster=~"prod-omi-gke|__run__",'
            'job=~"prod-omi-backend-listen(-bulk)?|omi-cloud-run-application-metrics"}'
        )
        errors = f'increase(omi_translation_errors_total{scope}[24h])'
        successes = f'increase(omi_translation_requests_total{scope}[24h])'
        assert query['model']['expr'] == f'(sum({errors}) or vector(0)) / clamp_min(sum({successes} or {errors}), 1)'
        assert threshold['model']['expression'] == '$A > 0.005'
        assert reduce['model']['expression'] == threshold['refId']
        assert rule['condition'] == reduce['refId']
        assert rule['noDataState'] == 'NoData'
        assert not rule['isPaused']
        assert rule['labels']['tier'] == 'page'
        assert not rule['notification_settings'].get('mute_time_intervals')
        assert (
            rule['notification_settings']['receiver']
            == rules['omi-slo-live-warning']['notification_settings']['receiver']
        )


@pytest.mark.parametrize('export', ['alerts/batch-timeliness.json', 'alert-rules.json'])
def test_stale_batch_sample_pages_a_human(export):
    rule = _rules(MONITORING / export)['omi-batch-timeliness-sample-stale']
    assert 'or vector(1e9)' in rule['data'][0]['model']['expr']
    assert rule['noDataState'] == 'Alerting'
    assert rule['labels']['tier'] == 'page'
    assert rule['labels']['audience'] == 'human'
    assert rule['labels']['severity'] == 'critical'
    settings = rule['notification_settings']
    assert settings['mute_time_intervals'] == []
    assert (settings['group_wait'], settings['group_interval'], settings['repeat_interval']) == ('30s', '5m', '4h')


@pytest.mark.parametrize('export', ['alerts/go-batch.json', 'alert-rules.json'])
def test_go_batch_route_age_keeps_its_zero_fallback(export):
    rule = _rules(MONITORING / export)['omi-go-batch-route-age-missing']
    assert 'or vector(0)' in rule['data'][0]['model']['expr']
