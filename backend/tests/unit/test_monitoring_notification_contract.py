"""Telegram delivery contracts; execute the real Go template with synthetic alerts."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.redis_pager_route import (
    CENSUS_INFO_UID,
    GOAL_PIPELINE_WARNING_UIDS,
    QUEUE_PAGE_INSTANCES,
    QUEUE_OWNER_UIDS,
    QUEUE_PAGE_RECEIVER,
    QUEUE_SILENT_UIDS,
    QUEUE_TARGET,
)
from scripts.redis_pager_route import REDIS_PAGER_RECEIVER, REDIS_PAGER_TARGET, REDIS_PAGER_UID, TELEGRAM_RECEIVER

ROOT = Path(__file__).resolve().parents[3]
MONITORING = ROOT / 'backend/charts/monitoring'
NOTIFICATIONS = MONITORING / 'notifications'
# SCA-2116: standing backlog breaches retain page severity with a daily repeat
# until the owned 2026-12-08 review. Other critical rules retain the 4h default.
DAILY_BACKLOG_PAGES = {
    'omi-batch-unit-unpublished-2h',
    'omi-record-pending-dwell',
    'omi-enrichment-fresh-dwell',
    'omi-pipeline-projection-drain-stall',
    'omi-pipeline-held-row-age',
}
# A rule whose stated detection budget includes the notification wait may shorten
# its own group wait, so the first routed notification still meets that budget.
# SCA-8627: firing is ~11m after the last sample; the 5m default wait put the first
# notification at ~16m against the rule's 15m budget. 1m keeps it at ~12m.
SHORT_GROUP_WAIT = {'omi-scrape-backend-integration': '1m', CENSUS_INFO_UID: '30s'}


def test_severity_timing_and_actionable_annotations():
    dashboards = {json.loads(path.read_text())['uid'] for path in (MONITORING / 'dashboards').rglob('*.json')}
    for path in [MONITORING / 'alert-rules.json', *sorted((MONITORING / 'alerts').glob('*.json'))]:
        for rule in json.loads(path.read_text()):
            uid = rule['uid']
            labels = rule['labels']
            severity = labels['severity']
            assert severity in {'critical', 'warning', 'ticket'}, rule['uid']
            wait, interval, repeat = ('30s', '5m', '4h') if severity == 'critical' else ('5m', '1h', '24h')
            wait = SHORT_GROUP_WAIT.get(uid, wait)
            if rule['uid'] in DAILY_BACKLOG_PAGES:
                assert rule['labels']['tier'] == 'page' and rule['labels']['owner'], rule['uid']
                assert 'SCA-2116' in rule['annotations']['page_disposition'], rule['uid']
                assert rule['annotations']['page_review_by'] == '2026-12-08', rule['uid']
                repeat = '24h'
            settings = dict(rule['notification_settings'])
            receiver = TELEGRAM_RECEIVER
            if uid == REDIS_PAGER_UID:
                assert labels.get('paging_target') == REDIS_PAGER_TARGET, uid
                assert labels.get('tier') == labels.get('audience') == 'agent', uid
                assert severity == 'critical', uid
                assert settings.pop('mute_time_intervals', []) == [], uid
                receiver = REDIS_PAGER_RECEIVER
            elif uid == CENSUS_INFO_UID:
                assert labels['owner'] == 'goal-pipeline'
                assert labels['tier'] == labels['audience'] == 'agent'
                assert severity == 'warning'
                assert labels.get('paging_target') is None
                assert settings.pop('mute_time_intervals') == ['omi-tier-silent'], uid
                receiver = TELEGRAM_RECEIVER
            elif uid in QUEUE_SILENT_UIDS:
                assert labels['owner'] == 'goal-pipeline'
                assert labels['tier'] == labels['audience'] == 'agent'
                assert severity == 'warning'
                assert labels.get('paging_target') is None
                assert rule['annotations']['owner'] == 'Pipeline'
                assert rule['annotations']['review_by'] == '2026-12-23'
                assert settings.pop('mute_time_intervals') == ['omi-tier-silent']
                receiver = TELEGRAM_RECEIVER
            elif uid in QUEUE_PAGE_INSTANCES or uid in QUEUE_OWNER_UIDS:
                page = uid in QUEUE_PAGE_INSTANCES
                assert labels['owner'] == 'goal-pipeline'
                assert labels['tier'] == ('page' if page else 'agent')
                assert severity == ('critical' if page else 'warning')
                if page:
                    assert labels.get('paging_target') == QUEUE_TARGET
                if page:
                    assert settings.pop('mute_time_intervals', []) == []
                    receiver = QUEUE_PAGE_RECEIVER
                else:
                    assert labels.get('audience') == 'agent'
                    assert settings.pop('mute_time_intervals') == ['omi-tier-silent'], uid
                    receiver = TELEGRAM_RECEIVER
            elif labels.get('tier') == 'agent':
                assert settings.pop('mute_time_intervals') == ['omi-tier-silent'], uid
            else:
                # A page may explicitly clear an earlier agent mute. Any
                # nonempty mute on a human rule still violates this contract.
                assert settings.pop('mute_time_intervals', []) == [], rule['uid']
            assert settings == {
                'receiver': receiver,
                'group_by': ['alertname'],
                'group_wait': wait,
                'group_interval': interval,
                'repeat_interval': repeat,
            }, rule['uid']
            annotations = rule['annotations']
            for key in ('summary', 'user_impact', 'safe_next_action', 'scope'):
                assert annotations[key].strip(), (rule['uid'], key)
            assert annotations.get('__dashboardUid__') in dashboards or annotations.get('dashboard_url', '').startswith(
                'https://monitor.omi.me/d/'
            ), rule['uid']
            # Grafana rejects a rule with __dashboardUid__ but no __panelId__ (HTTP 400 on provisioning PUT);
            # dashboard-only links use the dashboard_url annotation instead.
            assert ('__dashboardUid__' in annotations) == ('__panelId__' in annotations), rule['uid']
            if 'dashboard_url' in annotations:
                assert annotations['dashboard_url'].removeprefix('https://monitor.omi.me/d/') in dashboards, rule['uid']


def test_three_other_goal_pipeline_rules_use_the_shared_muted_receiver():
    rules = {}
    for path in [MONITORING / 'alert-rules.json', *sorted((MONITORING / 'alerts').glob('*.json'))]:
        rules.update({rule['uid']: rule for rule in json.loads(path.read_text())})
    assert GOAL_PIPELINE_WARNING_UIDS == {
        'omi-batch-delivered-share-stale',
        'omi-enrichment-recovery-failing',
        'omi-summary-auto-retry-failing',
    }
    for uid in GOAL_PIPELINE_WARNING_UIDS:
        rule = rules[uid]
        assert rule['labels']['tier'] == rule['labels']['audience'] == 'agent'
        assert rule['notification_settings']['receiver'] == TELEGRAM_RECEIVER
        assert rule['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
    shared = json.loads((NOTIFICATIONS / 'telegram-settings.json').read_text())
    assert 'disable_notification' not in shared


@pytest.fixture(scope='module')
def render(tmp_path_factory):
    # Go's standard text/template is Grafana's execution engine. No network/modules.
    go = shutil.which('go')
    assert go, 'Go is required to validate Grafana notification templates'
    runner = tmp_path_factory.mktemp('telegram') / 'main.go'
    runner.write_text('''package main
import ("encoding/json"; "os"; "text/template")
func main() {
 var data map[string]interface{}
 if err := json.NewDecoder(os.Stdin).Decode(&data); err != nil { panic(err) }
 t, err := template.ParseFiles(os.Args[1]); if err != nil { panic(err) }
 if err := t.ExecuteTemplate(os.Stdout, "omi.telegram.message", data); err != nil { panic(err) }
}
''')

    def execute(payload):
        return subprocess.run(
            [go, 'run', str(runner), str(NOTIFICATIONS / 'telegram.tmpl')],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout

    return execute


def payload(severity='critical', text='Pusher <5% & "bad" _[pod]_*', count=1, status='firing'):
    alert = {
        'Labels': dict.fromkeys(('alertname', 'pod', 'lane', 'provider'), text) | {'severity': severity},
        'Annotations': dict.fromkeys(('scope', 'summary', 'user_impact', 'safe_next_action', 'runbook'), text),
        'Values': {'B': 12.5, 'C': 1},
        'PanelURL': 'https://monitor.omi.me/d/pusher?viewPanel=3&orgId=1',
        'DashboardURL': 'https://monitor.omi.me/d/pusher',
        'GeneratorURL': 'https://monitor.omi.me/alerting/grafana/test/view',
        'SilenceURL': 'https://monitor.omi.me/alerting/silence/new?alertname=test&severity=critical',
    }
    return {
        'Status': status,
        'Alerts': {
            'Firing': [alert] * count if status == 'firing' else [],
            'Resolved': [alert] * count if status == 'resolved' else [],
        },
    }


def test_plain_text_is_safe_and_actionable(render):
    settings = json.loads((NOTIFICATIONS / 'telegram-settings.json').read_text())
    assert settings['parse_mode'] == 'None'  # HTML/Markdown characters are literal, never entities.
    assert settings['message'] == '{{ template "omi.telegram.message" . }}'
    message = render(payload())
    assert message.startswith('🚨 Pusher <5% & "bad" _[pod]_* |')
    for field in (
        'Summary:',
        'Impact:',
        'Values: map[B:12.5 C:1]',
        'pod=',
        'lane=',
        'provider=',
        'Dashboard/panel:',
        'Next:',
        'Runbook:',
        'Silence:',
        'Rule/all instances:',
    ):
        assert field in message
    assert 'viewPanel=3&orgId=1' in message
    assert render(payload('warning')).startswith('⚠️ DIGEST')
    assert render(payload('ticket')).startswith('⚠️ DIGEST')


def test_real_grafana_silence_url_is_kept(render):
    # Grafana silence URLs carry the rule UID plus every label matcher; measured 256-341 chars for our rules.
    data = payload()
    silence = 'https://monitor.omi.me/alerting/silence/new?alertmanager=grafana&' + '&'.join(
        f'matcher=label{i}%3D%22value-{i:02d}%22' for i in range(10)
    )
    assert 300 < len(silence) < 600
    data['Alerts']['Firing'][0]['SilenceURL'] = silence
    message = render(data)
    assert f'Silence: {silence}' in message
    assert len(message.encode('utf-16-le')) // 2 < 4096


def test_dashboard_url_annotation_is_the_fallback_link(render):
    data = payload()
    alert = data['Alerts']['Firing'][0]
    alert['PanelURL'] = alert['DashboardURL'] = ''
    alert['Annotations']['dashboard_url'] = 'https://monitor.omi.me/d/omi-core-features'
    assert 'Dashboard/panel: https://monitor.omi.me/d/omi-core-features' in render(data)


def test_storm_unicode_links_and_resolved_stay_bounded(render):
    data = payload(count=500)
    data['Alerts']['Firing'][0] = payload(text='🔥' * 10000)['Alerts']['Firing'][0]
    for key in ('PanelURL', 'GeneratorURL', 'SilenceURL'):
        data['Alerts']['Firing'][0][key] = 'https://monitor.omi.me/' + 'a' * 10000
    data['Alerts']['Firing'][0]['Values'] = {'x' * 10000: '🔥' * 10000}
    message = render(data)
    assert len(message.encode('utf-16-le')) // 2 < 4096
    assert 'Firing: 500' in message and 'link unavailable/oversized' in message
    assert '(full text in rule)' in message
    resolved = render(payload(count=500, status='resolved'))
    assert resolved.startswith('✅ RESOLVED') and len(resolved) < 300
    assert 'Recovered: 500' in resolved and 'Next:' not in resolved
    assert 'no instances' in render({'Status': 'resolved', 'Alerts': {'Firing': [], 'Resolved': []}})


def test_split_and_combined_rule_objects_are_byte_identical():
    # Semantic JSON equality alone misses accidental bulk reformatting.
    def objects(path):
        text = path.read_text()
        result = {json.loads(raw)['uid']: raw for raw in re.findall(r'^  \{\n.*?^  \}', text, re.M | re.S)}
        assert len(result) == len(json.loads(text)), f'{path.name}: every rule must use canonical indentation'
        return result

    combined = objects(MONITORING / 'alert-rules.json')
    split = {}
    for path in (MONITORING / 'alerts').glob('*.json'):
        split.update(objects(path))
    assert combined.keys() == split.keys()
    for uid, raw in split.items():
        assert combined[uid] == raw, uid


@pytest.mark.parametrize('environment', ['prod', 'dev'])
def test_alert_screenshots_stay_disabled(environment):
    # Screenshot renders call back into the same Grafana; under load they timed out,
    # held its HTTP handlers and made monitor.omi.me flap 502 (2026-10-13).
    values = (MONITORING / f'kube-prometheus-stack/{environment}_omi_monitoring_values.yaml').read_text()
    block = re.search(r'unified_alerting\.screenshots:\n(\s+)capture: (\w+)', values)
    assert block, 'unified_alerting.screenshots must be declared explicitly'
    assert block.group(2) == 'false'
