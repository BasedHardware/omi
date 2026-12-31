"""Exercise alert reconciliation, drift detection, and pre-write backups."""

import copy
import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.redis_pager_route import QUEUE_SILENT_UIDS, TELEGRAM_RECEIVER

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts/provision_monitoring_alerts.py'


@pytest.fixture(scope='module')
def provisioner():
    return SimpleNamespace(**runpy.run_path(str(SCRIPT)))


def rule(uid='example'):
    return {
        'uid': uid,
        'folderUID': 'folder',
        'ruleGroup': 'group',
        'title': uid,
        'condition': 'A',
        'data': [],
        'isPaused': False,
        'labels': {'alert_identity': uid},
        'notification_settings': {'receiver': 'Omi - Services Alerting (Telegram)'},
    }


class FakeGrafana:
    def __init__(self, rules):
        self.live = copy.deepcopy(rules)
        self.writes = []
        self.ignore_writes = False
        self.contacts = [{'name': TELEGRAM_RECEIVER, 'type': 'telegram'}]
        self.policies = None
        self.before_write = None

    def rules(self):
        return copy.deepcopy(self.live)

    def request(self, path, body=None, method='GET', *, editable=False):
        if path.endswith('contact-points'):
            return self.contacts
        if method == 'GET':
            if path.endswith('/policies') and self.policies is not None:
                return self.policies
            if path.startswith('/api/folders/'):
                return {'uid': path.rsplit('/', 1)[-1]}
            if path.startswith('/api/v1/provisioning/alert-rules/'):
                return copy.deepcopy(self.live.get(path.rsplit('/', 1)[-1]))
            raise AssertionError(f'unexpected read {path}')
        self.writes.append((method, path, copy.deepcopy(body), editable))
        if self.before_write is not None:
            callback, self.before_write = self.before_write, None
            callback()
        if not self.ignore_writes:
            uid = body['uid'] if body is not None else path.rsplit('/', 1)[-1]
            if method == 'DELETE':
                self.live.pop(uid, None)
            elif method in ('POST', 'PUT'):
                saved = copy.deepcopy(body)
                current = self.live.get(uid, {})
                saved['provenance'] = current.get('provenance', '') if editable else 'api'
                self.live[uid] = saved
            else:
                raise AssertionError(f'unexpected provisioning method {method}')
        return body


@pytest.mark.parametrize('scope', [None, 'census'])
def test_census_preflight_needs_no_dedicated_telegram_contacts(provisioner, scope):
    desired = provisioner.load_rules(provisioner.RULES)
    api = FakeGrafana({})
    api.contacts = [{'name': TELEGRAM_RECEIVER, 'type': 'telegram'}]

    provisioner.reconcile(api, desired, scope=scope)
    assert api.writes == []


def test_read_only_check_detects_paused_and_timing_drift_without_writes(provisioner):
    expected = rule()
    actual = {**expected, 'isPaused': True, 'notification_settings': {'receiver': 'other'}}
    api = FakeGrafana({'example': actual, 'unmanaged': rule('unmanaged')})
    differences = provisioner.reconcile(api, {'example': expected})
    assert 'isPaused,notification_settings' in differences[0]
    assert differences[1] == 'unmanaged: live but uncommitted (retained)'
    assert api.writes == []


def test_apply_backs_up_before_writes_and_strips_runtime_fields(provisioner, tmp_path):
    desired = {'example': {**rule(), 'id': 19, 'updated': 'old'}, 'new': rule('new')}
    old = {**rule(), 'title': 'old'}
    api = FakeGrafana({'example': old})
    backup = tmp_path / 'backup.json'
    assert provisioner.reconcile(api, desired, backup=backup) == []
    assert json.loads(backup.read_text()) == {
        'schema_version': 1,
        'source_sha': '',
        'source_run_id': '',
        'rules': [old],
        'created_uids': ['new'],
    }
    assert backup.stat().st_mode & 0o777 == 0o600
    assert [write[0] for write in api.writes] == ['PUT', 'POST']
    assert all('id' not in write[2] and 'updated' not in write[2] for write in api.writes)


def test_noop_does_not_write_and_preserves_extra_live_rules(provisioner, tmp_path):
    api = FakeGrafana({'example': rule(), 'extra': rule('extra')})
    assert provisioner.reconcile(api, {'example': rule()}, backup=tmp_path / 'backup') == [
        'extra: live but uncommitted (retained)'
    ]
    assert api.writes == []


def _soniox_rule(uid):
    return {
        **rule(uid),
        'condition': 'B',
        'data': [
            {
                'refId': 'A',
                'queryType': '',
                'datasourceUid': 'gmp-cloud-run',
                'relativeTimeRange': {'from': 900, 'to': 0},
                'model': {'expr': 'up', 'refId': 'A'},
            },
            {
                'refId': 'B',
                'datasourceUid': '__expr__',
                'relativeTimeRange': {'from': 0, 'to': 0},
                'model': {'expression': 'A > 1', 'refId': 'B'},
            },
        ],
        'for': '5m',
        'noDataState': 'OK',
        'execErrState': 'KeepLast',
        'isPaused': False,
        'notification_settings': {'receiver': 'Omi - Services Alerting (Telegram)'},
    }


def test_soniox_preimage_is_durable_before_legacy_apply_and_only_target_changes(provisioner, tmp_path, monkeypatch):
    uid = provisioner.SONIOX_DAILY_HOURS_UID
    soniox = _soniox_rule(uid)
    canaries = {
        canary_uid: {
            **rule(canary_uid),
            'isPaused': False,
            'execErrState': 'Alerting',
            'noDataState': 'Alerting',
        }
        for canary_uid in provisioner.CANARY_UIDS
    }
    desired = {uid: soniox, 'unrelated': rule('unrelated'), **canaries}
    scoped = provisioner.select_rules(desired, soniox_alert_only=True)
    assert set(scoped) == {uid}

    prior = {**_soniox_rule(uid), 'title': 'captured prior definition', 'provenance': 'api'}
    api = FakeGrafana(
        {
            uid: prior,
            'unrelated': {**rule('unrelated'), 'title': 'leave unchanged', 'provenance': 'api'},
            **{key: {**value, 'provenance': 'api'} for key, value in canaries.items()},
        }
    )
    probed = []
    monkeypatch.setitem(
        provisioner.reconcile.__globals__,
        'probe_datasources',
        lambda api, rules: probed.append(set(rules)) or [],
    )
    backup = tmp_path / 'soniox-backup.json'
    source_sha = 'a' * 40
    source_run_id = '46045070289'
    provisioner.prepare_soniox_alert(
        api,
        scoped,
        desired,
        backup,
        source_sha=source_sha,
        source_run_id=source_run_id,
    )

    # The prepare step is read-only; the workflow uploads this file before the
    # second command is allowed to apply the new rule.
    assert api.writes == []
    snapshot = json.loads(backup.read_text())
    assert snapshot['schema_version'] == 3
    assert snapshot['source_sha'] == source_sha
    assert snapshot['source_run_id'] == source_run_id
    assert snapshot['soniox_alert_rollback']['previous_rule'] == prior
    assert snapshot['soniox_alert_rollback']['desired_provenance'] == 'api'
    assert backup.stat().st_mode & 0o777 == 0o600

    provisioner.apply_soniox_snapshot(api, snapshot, soniox)

    assert probed == [set(provisioner.CANARY_UIDS)]
    assert len(api.writes) == 1
    assert api.writes[0][0] == 'PUT'
    assert api.writes[0][1].endswith('/' + uid)
    assert api.writes[0][1].startswith(provisioner.API)
    assert provisioner.comparable(api.live[uid]) == provisioner.comparable(soniox)
    assert api.live[uid]['provenance'] == 'api'
    assert api.live['unrelated']['title'] == 'leave unchanged'


def test_soniox_apply_refuses_preapply_definition_drift(provisioner, tmp_path):
    uid = provisioner.SONIOX_DAILY_HOURS_UID
    desired = _soniox_rule(uid)
    previous = {**_soniox_rule(uid), 'title': 'captured before edit', 'provenance': 'api'}
    snapshot = {
        'soniox_alert_rollback': {
            'uid': uid,
            'desired': provisioner.definition(desired),
            'previous_rule': previous,
            'desired_provenance': 'api',
        }
    }
    api = FakeGrafana({uid: {**previous, 'title': 'concurrent edit'}})

    with pytest.raises(ValueError, match='changed since the pre-apply snapshot'):
        provisioner.apply_soniox_snapshot(api, snapshot, desired)
    assert api.live[uid]['title'] == 'concurrent edit'
    assert api.writes == []


def test_soniox_only_read_check_ignores_unrelated_live_rules(provisioner):
    uid = provisioner.SONIOX_DAILY_HOURS_UID
    desired = {uid: rule(uid)}
    api = FakeGrafana({uid: rule(uid), 'unrelated': rule('unrelated')})

    assert provisioner.reconcile(api, desired, soniox_alert_only=True) == []
    assert api.writes == []


def test_failed_readback_is_not_reported_as_applied(provisioner, tmp_path):
    api = FakeGrafana({})
    api.ignore_writes = True
    assert provisioner.reconcile(api, {'example': rule()}, backup=tmp_path / 'backup') == ['example: absent']


def test_existing_ui_and_api_group_provenance_is_preserved(provisioner, tmp_path):
    for provenance, editable in [('', True), ('api', False)]:
        old = {**rule(), 'title': 'old', 'provenance': provenance}
        api = FakeGrafana({'example': old})
        assert (
            provisioner.reconcile(api, {'example': rule(), 'new': rule('new')}, backup=tmp_path / str(editable)) == []
        )
        assert all(write[3] is editable for write in api.writes)


def test_file_provisioner_is_not_taken_over_partway(provisioner, tmp_path):
    old = {**rule(), 'title': 'old', 'provenance': 'file'}
    api = FakeGrafana({'example': old})
    with pytest.raises(ValueError, match='another provisioner'):
        provisioner.reconcile(api, {'example': rule()}, backup=tmp_path / 'backup')
    assert api.writes == []
    assert not (tmp_path / 'backup').exists()


def test_existing_backup_prevents_any_writes(provisioner, tmp_path):
    backup = tmp_path / 'backup'
    backup.write_text('retain me')
    api = FakeGrafana({})
    with pytest.raises(FileExistsError):
        provisioner.reconcile(api, {'example': rule()}, backup=backup)
    assert api.writes == []
    assert backup.read_text() == 'retain me'


def test_missing_receiver_fails_before_backup_or_mutation(provisioner, tmp_path):
    api = FakeGrafana({})
    api.contacts = []
    backup = tmp_path / 'backup'
    with pytest.raises(ValueError, match='Telegram'):
        provisioner.reconcile(api, {'example': rule()}, backup=backup)
    assert not backup.exists()
    assert api.writes == []


def test_split_mismatch_duplicate_and_prod_only_fail_closed(provisioner, tmp_path):
    path = tmp_path / 'alert-rules.json'
    (tmp_path / 'alerts').mkdir()
    path.write_text(json.dumps([rule()]))
    (tmp_path / 'alerts/example.json').write_text(json.dumps([{**rule(), 'isPaused': True}]))
    with pytest.raises(ValueError, match='differ'):
        provisioner.load_rules(path)
    with pytest.raises(ValueError, match='duplicate'):
        provisioner.index_rules([rule(), rule()])
    with pytest.raises(ValueError, match='production-specific'):
        provisioner.Grafana('https://monitor.omiapi.com', 'never-log')


def test_actual_source_exports_match(provisioner):
    assert provisioner.load_rules(provisioner.RULES)


def _source_tree(tmp_path, rules):
    path = tmp_path / 'alert-rules.json'
    (tmp_path / 'alerts').mkdir()
    path.write_text(json.dumps(rules))
    for item in rules:
        (tmp_path / 'alerts' / f"{item['uid']}.json").write_text(json.dumps([item]))
    return path


@pytest.mark.parametrize(
    'window',
    [
        {'from': 0, 'to': 0},
        {'from': 900, 'to': 900},
        {'from': 0, 'to': 900},
        {'from': 900},
        {},
        None,
        {'from': '900', 'to': 0},
        {'from': True, 'to': 0},
    ],
)
def test_datasource_query_with_an_empty_or_invalid_relative_range_fails_before_provisioning(
    provisioner, tmp_path, window
):
    """Grafana rejects these windows with "invalid relative time range" (SCA-2055)."""
    broken = {
        **rule(),
        'data': [
            {'refId': 'A', 'datasourceUid': 'prometheus', 'relativeTimeRange': window},
            {'refId': 'B', 'datasourceUid': '__expr__', 'relativeTimeRange': {'from': 0, 'to': 0}},
        ],
    }
    with pytest.raises(ValueError, match='relative time range'):
        provisioner.load_rules(_source_tree(tmp_path, [broken]))


def test_expression_queries_keep_the_zero_window_and_datasource_queries_accept_a_past_window(provisioner, tmp_path):
    valid = {
        **rule(),
        'data': [
            {'refId': 'A', 'datasourceUid': 'prometheus', 'relativeTimeRange': {'from': 900, 'to': 0}},
            {'refId': 'B', 'datasourceUid': 'gmp-cloud-run', 'relativeTimeRange': {'from': 300, 'to': 0}},
            {'refId': 'C', 'datasourceUid': '__expr__', 'relativeTimeRange': {'from': 0, 'to': 0}},
            {'refId': 'D', 'datasourceUid': '-100', 'relativeTimeRange': {'from': 0, 'to': 0}},
        ],
    }
    assert list(provisioner.load_rules(_source_tree(tmp_path, [valid]))) == ['example']


def test_invalid_window_fails_before_the_provisioner_touches_grafana(provisioner, tmp_path, monkeypatch):
    broken = {
        **rule(),
        'data': [{'refId': 'A', 'datasourceUid': 'prometheus', 'relativeTimeRange': {'from': 0, 'to': 0}}],
    }
    path = _source_tree(tmp_path, [broken])

    def refuse(*_args, **_kwargs):
        raise AssertionError('provisioner reached Grafana')

    monkeypatch.setattr(provisioner, 'Grafana', refuse)
    monkeypatch.setattr(sys, 'argv', ['provision_monitoring_alerts.py', '--rules', str(path), '--lint'])
    assert provisioner.main() == 1


@pytest.mark.parametrize(
    'sample,expected_fail', [(1, False), (0, True), (float('nan'), True), (True, True), ('error', True)]
)
def test_query_probe_reads_finite_sentinel_without_provisioning(provisioner, sample, expected_fail, capsys):
    canary = {
        **rule('omi-datasource-test'),
        'data': [
            {'refId': 'A', 'relativeTimeRange': {'from': 600, 'to': 0}, 'model': {'refId': 'A'}},
            {'model': {'conditions': [{'evaluator': {'type': 'lt', 'params': [1]}}]}},
        ],
    }
    calls = []

    class QueryOnly:
        def request(self, path, body, method):
            calls.append((path, method))
            return {
                'results': {
                    'A': {'frames': [{'schema': {'fields': [{'type': 'number'}]}, 'data': {'values': [[sample]]}}]}
                }
            }

    assert bool(provisioner.probe_datasources(QueryOnly(), {canary['uid']: canary})) is expected_fail
    assert calls == [('/api/ds/query', 'POST')]
    assert 'error' not in capsys.readouterr().out


def test_query_probe_rejects_successful_empty_response(provisioner):
    canary = {
        **rule('omi-datasource-test'),
        'data': [
            {'refId': 'A', 'relativeTimeRange': {'from': 600, 'to': 0}, 'model': {'refId': 'A'}},
            {'model': {'conditions': [{'evaluator': {'type': 'lt', 'params': [0]}}]}},
        ],
    }

    class QueryOnly:
        def request(self, *args):
            return {'results': {'A': {'frames': []}}}

    assert provisioner.probe_datasources(QueryOnly(), {canary['uid']: canary})


def protected_rules(provisioner):
    source = provisioner.load_rules(provisioner.RULES)
    canaries = {
        uid: {**copy.deepcopy(source[uid]), 'folderUID': 'folder', 'ruleGroup': 'canaries'}
        for uid in provisioner.CANARY_UIDS
    }
    return {'aaa-business': {**rule('aaa-business'), 'execErrState': 'KeepLast'}, **canaries}


class CanaryGrafana(FakeGrafana):
    def __init__(self, *, drop_canary=False, probe_sample=1):
        super().__init__({})
        self.drop_canary, self.probe_sample = drop_canary, probe_sample
        self.events = []

    def request(self, path, body=None, method='GET', *, editable=False):
        if path == '/api/ds/query':
            self.events.append('probe')
            return {
                'results': {
                    'A': {
                        'frames': [
                            {'schema': {'fields': [{'type': 'number'}]}, 'data': {'values': [[self.probe_sample]]}}
                        ]
                    }
                }
            }
        if method in ('POST', 'PUT'):
            self.events.append(body['uid'])
            if self.drop_canary and body['uid'].startswith('omi-datasource-'):
                self.writes.append((method, path, body, editable))
                return body
        return super().request(path, body, method, editable=editable)


def test_apply_verifies_healthy_canaries_before_keep_last_business_writes(provisioner, tmp_path):
    api = CanaryGrafana()
    desired = protected_rules(provisioner)
    assert provisioner.reconcile(api, desired, backup=tmp_path / 'backup') == []
    assert set(api.events[:3]) == set(provisioner.CANARY_UIDS)
    assert api.events[3:6] == ['probe'] * 3
    assert api.events[6:] == ['aaa-business']


@pytest.mark.parametrize('drop_canary,probe_sample', [(True, 1), (False, -1), (False, float('nan'))])
def test_failed_canary_readback_or_query_blocks_business_updates(provisioner, tmp_path, drop_canary, probe_sample):
    api = CanaryGrafana(drop_canary=drop_canary, probe_sample=probe_sample)
    assert provisioner.reconcile(api, protected_rules(provisioner), backup=tmp_path / 'backup')
    assert 'aaa-business' not in api.events
    assert (tmp_path / 'backup').exists()


def test_keep_last_without_all_active_paging_canaries_fails_before_backup(provisioner, tmp_path):
    desired = protected_rules(provisioner)
    desired.pop(provisioner.CANARY_UIDS[0])
    api = CanaryGrafana()
    with pytest.raises(ValueError, match='every committed datasource canary'):
        provisioner.reconcile(api, desired, backup=tmp_path / 'backup')
    desired = protected_rules(provisioner)
    desired[provisioner.CANARY_UIDS[0]]['isPaused'] = True
    with pytest.raises(ValueError, match='must be active'):
        provisioner.reconcile(api, desired, backup=tmp_path / 'backup')
    assert not (tmp_path / 'backup').exists()
    assert api.events == []


@pytest.mark.parametrize(
    'field,value', [('record', {'metric': 'changed', 'from': 'A'}), ('missingSeriesEvalsToResolve', 99)]
)
def test_semantic_rule_fields_are_detected_in_drift_and_post_write_readback(provisioner, tmp_path, field, value):
    desired = {'example': {**rule(), 'record': None}}
    api = FakeGrafana({'example': {**rule(), field: value}})
    assert field in provisioner.reconcile(api, desired)[0]

    class RetainsSemanticDrift(FakeGrafana):
        def request(self, path, body=None, method='GET', *, editable=False):
            result = super().request(path, body, method, editable=editable)
            if method in ('POST', 'PUT'):
                self.live[body['uid']][field] = value
            return result

    stale = RetainsSemanticDrift({})
    assert field in provisioner.reconcile(stale, desired, backup=tmp_path / 'backup')[0]


def test_nullable_semantic_defaults_do_not_create_spurious_writes(provisioner, tmp_path):
    desired = {'example': {**rule(), 'record': None, 'missingSeriesEvalsToResolve': None}}
    api = FakeGrafana({'example': rule()})
    assert provisioner.reconcile(api, desired, backup=tmp_path / 'backup') == []
    assert api.writes == []


def test_grafana13_readback_defaults_are_not_drift(provisioner):
    desired = {
        'uid': 'r',
        'data': [{'refId': 'B', 'model': {'type': 'reduce'}}],
        'notification_settings': {'receiver': 'x', 'repeat_interval': '24h', 'group_wait': '90s'},
    }
    live = {
        'uid': 'r',
        'data': [
            {'refId': 'B', 'queryType': '', 'model': {'type': 'reduce', 'intervalMs': 1000, 'maxDataPoints': 43200}}
        ],
        'notification_settings': {'receiver': 'x', 'repeat_interval': '1d', 'group_wait': '1m30s'},
    }
    assert provisioner.comparable(desired) == provisioner.comparable(live)
    assert 'queryType' not in desired['data'][0]
    # The write payload keeps the committed strings; only comparison normalizes.
    assert provisioner.definition(desired)['notification_settings']['repeat_interval'] == '24h'


def test_empty_mute_time_intervals_readback_is_not_drift(provisioner):
    # Measured on omi-pipeline-projection-drain-stall after the 2026-11-18 prod
    # run: Grafana drops the empty list on save and re-renders 24h as 1d.
    desired = {
        'uid': 'omi-pipeline-projection-drain-stall',
        'notification_settings': {
            'receiver': 'Omi - Services Alerting (Telegram)',
            'repeat_interval': '24h',
            'mute_time_intervals': [],
        },
    }
    live = {
        'uid': 'omi-pipeline-projection-drain-stall',
        'notification_settings': {
            'receiver': 'Omi - Services Alerting (Telegram)',
            'repeat_interval': '1d',
        },
    }
    assert provisioner.comparable(desired) == provisioner.comparable(live)
    # Only comparison drops the empty list; the write payload keeps it.
    assert provisioner.definition(desired)['notification_settings']['mute_time_intervals'] == []


def test_empty_notification_lists_are_absent_but_nonempty_lists_still_drift(provisioner):
    base = {'uid': 'r', 'notification_settings': {'receiver': 'x'}}
    for key in ('group_by', 'mute_time_intervals', 'active_time_intervals'):
        assert provisioner.comparable({**base, 'notification_settings': {'receiver': 'x', key: []}}) == (
            provisioner.comparable(base)
        )
        assert provisioner.comparable({**base, 'notification_settings': {'receiver': 'x', key: ['a']}}) != (
            provisioner.comparable(base)
        )


def test_readback_still_reports_semantic_changes(provisioner):
    base = {'uid': 'r', 'execErrState': 'KeepLast', 'data': [{'refId': 'A', 'model': {'intervalMs': 30000}}]}
    assert provisioner.comparable(base) != provisioner.comparable(dict(base, execErrState='Error'))
    other = {'uid': 'r', 'execErrState': 'KeepLast', 'data': [{'refId': 'A', 'model': {'intervalMs': 1000}}]}
    assert provisioner.comparable(base) != provisioner.comparable(other)
    assert provisioner.duration_seconds('24h') == provisioner.duration_seconds('1d') == 86400
    assert provisioner.duration_seconds('5ms') == 0.005


def test_regenerate_is_offline_preserves_order_and_rejects_duplicate_sources(provisioner, tmp_path):
    path = tmp_path / 'alert-rules.json'
    sources = tmp_path / 'alerts'
    sources.mkdir()
    path.write_text(json.dumps([rule('b'), rule('removed'), rule('a')]))
    (sources / 'a.json').write_text(json.dumps([rule('a'), rule('new')]))
    (sources / 'b.json').write_text(json.dumps([{**rule('b'), 'title': 'updated'}]))
    provisioner.regenerate_export(path)
    assert list(provisioner.load_rules(path)) == ['b', 'a', 'new']
    first = path.read_bytes()
    provisioner.regenerate_export(path)
    assert path.read_bytes() == first
    (sources / 'duplicate.json').write_text(json.dumps([rule('a')]))
    with pytest.raises(ValueError, match='duplicate'):
        provisioner.regenerate_export(path)
    assert path.read_bytes() == first


@pytest.mark.parametrize(
    'uid,location,key,value,expected',
    [
        ('omi-redis-cache-conn-page', 'labels', 'paging_target', 'other', 'invalid paging_target'),
        ('omi-redis-cache-conn-page', 'notification_settings', 'receiver', 'Telegram', 'unexpected notification'),
        (
            'omi-redis-cache-conn-warn',
            'notification_settings',
            'receiver',
            'Omi - Redis phone wake',
            'unexpected notification',
        ),
    ],
)
def test_split_and_combined_reject_wrong_redis_route(provisioner, tmp_path, uid, location, key, value, expected):
    rules = [copy.deepcopy(provisioner.load_rules(provisioner.RULES)[uid])]
    rules[0][location][key] = value
    split = tmp_path / 'alerts'
    split.mkdir()
    (split / 'resilience.json').write_text(json.dumps(rules))
    combined = tmp_path / 'alert-rules.json'
    combined.write_text(json.dumps(rules))
    with pytest.raises(ValueError, match=expected):
        provisioner.load_rules(combined)


def test_redis_promtool_exercises_the_committed_instant_query(provisioner):
    import yaml

    rule = provisioner.load_rules(provisioner.RULES)[provisioner.REDIS_PAGER_UID]
    query, _, threshold = rule['data']
    assert query['datasourceUid'] == 'prometheus' and query['model']['instant'] is True
    assert rule['condition'] == threshold['refId'] and rule['for'] == '5m'
    assert threshold['model']['conditions'][0]['evaluator'] == {'type': 'gt', 'params': [0]}
    assert rule['noDataState'] == 'KeepLast'
    paging = provisioner.ROOT / 'backend/paging'
    fixture = yaml.safe_load((paging / 'redis-probe.test.yml').read_text())
    manifest = yaml.safe_load((paging / 'release.yaml').read_text())
    assert {' '.join(test['expr'].split()) for case in fixture['tests'] for test in case['promql_expr_test']} == {
        ' '.join(query['model']['expr'].split()),
        ' '.join(manifest['redisProbe']['scrape']['healthQuery'].split()),
    }


def test_bulk_apply_preserves_live_redis_pilot(provisioner, tmp_path):
    uid = provisioner.REDIS_PAGER_UID
    candidate = provisioner.load_rules(provisioner.RULES)[uid]
    previous = rule(uid)
    api = FakeGrafana({uid: previous, 'example': rule()})
    desired = {uid: candidate, 'example': rule() | {'title': 'new'}}
    backup = tmp_path / 'backup.json'

    assert provisioner.reconcile(api, {uid: candidate, 'example': rule()}) == []
    assert provisioner.reconcile(api, desired, backup=backup) == []
    assert len(api.writes) == 1
    assert api.writes[0][1] == provisioner.API + '/example'
    assert api.live[uid] == previous


# SCA-2119: a production dispatch may be narrowed to the reviewed census scope.
# These tests pin selection, write scope, backup scope and the canary gate.


def test_census_scope_selects_registry_rules_and_explicit_goal_pipeline_rules(provisioner):
    generator = SimpleNamespace(
        **runpy.run_path(str(Path(__file__).resolve().parents[2] / 'scripts/generate_batch_census_alerts.py'))
    )
    rendered = [item['uid'] for item in generator.rules()]
    scope = provisioner.monitoring_scope.resolve('census')
    assert any(uid.startswith('omi-flow-no-drain-') for uid in rendered)
    assert [path.name for path in scope.dashboards] == ['batch-stuck-census.json']
    expected = [
        *rendered,
        'omi-stuck-people-rising',
        'omi-enrichment-recovery-failing',
        'omi-summary-auto-retry-failing',
        'omi-batch-delivered-share-stale',
    ]
    assert provisioner.monitoring_scope.select_uids(scope) == expected
    assert list(provisioner.scoped_rules(provisioner.load_rules(provisioner.RULES), scope)) == expected


def test_builder_scope_only_writes_the_two_silent_rules(provisioner, tmp_path, monkeypatch):
    scope = provisioner.monitoring_scope.resolve('conversations-v3')
    assert scope.dashboards == ()
    rules = provisioner.load_rules(provisioner.RULES)
    desired = provisioner.scoped_rules(rules, scope)
    expected = {'omi-v3-recent-speech-park', 'omi-v3-backoff-owners'}
    assert set(desired) == expected
    for item in desired.values():
        assert item['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
    live = {uid: rules[uid] for uid in provisioner.CANARY_UIDS}
    live['omi-redis-cache-conn-page'] = rule('omi-redis-cache-conn-page')
    live['omi-merge-held-for-a-person'] = rule('omi-merge-held-for-a-person')
    api = FakeGrafana(live)
    monkeypatch.setitem(provisioner.reconcile.__globals__, 'probe_datasources', lambda api, canaries: [])
    backup = tmp_path / 'backup.json'
    assert provisioner.reconcile(api, desired, backup=backup, scope=scope.name, canary_rules=rules) == []
    assert {body['uid'] for _, _, body, _ in api.writes} == expected
    assert json.loads(backup.read_text())['rules'] == []


def test_staging_erase_scope_installs_and_pauses_only_its_two_rules(provisioner, tmp_path, monkeypatch):
    scope = provisioner.monitoring_scope.resolve('staging-erase')
    assert (scope.dashboards, scope.alert_sources) == ((), ())
    rules = provisioner.load_rules(provisioner.RULES)
    desired = provisioner.scoped_rules(rules, scope)
    two = {'omi-go-session-staging-erase-overdue', 'omi-go-session-staging-erase-unmeasured'}
    assert set(desired) == two
    for item in desired.values():
        assert item['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
    others = {uid: item for uid, item in rules.items() if uid not in two}
    others['omi-redis-cache-conn-page']['title'] = 'changed by hand'
    api = FakeGrafana(others)
    monkeypatch.setitem(provisioner.reconcile.__globals__, 'probe_datasources', lambda api, canaries: [])

    first = tmp_path / 'first.json'
    assert provisioner.reconcile(api, desired, backup=first, scope=scope.name, canary_rules=rules) == []
    assert sorted((method, body['uid']) for method, _, body, _ in api.writes) == [('POST', uid) for uid in sorted(two)]
    assert {uid: item for uid, item in api.live.items() if uid not in two} == others
    saved = json.loads(first.read_text())
    assert (saved['scope'], saved['rules'], saved['created_uids']) == ('staging-erase', [], sorted(two))

    installed, api.writes = copy.deepcopy(api.live), []
    paused = {uid: {**item, 'isPaused': True} for uid, item in desired.items()}
    second = tmp_path / 'second.json'
    assert provisioner.reconcile(api, paused, backup=second, scope=scope.name, canary_rules=rules) == []
    assert sorted((method, body['uid']) for method, _, body, _ in api.writes) == [('PUT', uid) for uid in sorted(two)]
    assert all(api.live[uid]['isPaused'] for uid in two)
    assert {uid: item for uid, item in api.live.items() if uid not in two} == others
    saved = json.loads(second.read_text())
    assert {item['uid']: item for item in saved['rules']} == {uid: installed[uid] for uid in two}
    assert saved['created_uids'] == []


@pytest.mark.parametrize(
    'change',
    [
        {'dashboard_files': ['batch-stuck-census.json']},
        {'alert_sources': ['alerts/go-batch.json']},
        {'alert_uids': ['omi-go-session-staging-erase-overdue']},
        {
            'alert_uids': [
                'omi-go-session-staging-erase-overdue',
                'omi-go-session-staging-erase-unmeasured',
                'omi-go-session-audio-overdue',
            ]
        },
    ],
)
def test_staging_erase_scope_cannot_be_widened(provisioner, tmp_path, change):
    entries = json.loads(provisioner.monitoring_scope.SCOPES.read_text())
    entries['staging-erase'].update(change)
    path = tmp_path / 'scopes.json'
    path.write_text(json.dumps(entries))
    with pytest.raises(ValueError, match='staging-erase must select only its two reviewed rules'):
        provisioner.monitoring_scope.load(path)


def test_shipped_scopes_resolve_against_the_repo_trees(provisioner):
    scopes = provisioner.monitoring_scope.load()
    assert set(scopes) == {'census', 'device-signals', 'conversations-v3', 'staging-erase'}
    for scope in scopes.values():
        assert provisioner.monitoring_scope.select_uids(scope)


@pytest.mark.parametrize('drift', ['missing', 'query', 'paused', None])
def test_device_signals_updates_only_two_existing_shadow_routes(provisioner, tmp_path, drift):
    scope = provisioner.monitoring_scope.resolve('device-signals')
    assert scope.dashboards == ()
    uids = ['omi-device-wal-backlog-over-cap-prom', 'omi-device-wedge-count-cap-prom']
    original = 'omi-device-wedge-count-cap'
    live = {uid: rule(uid) for uid in [*uids, original, 'omi-census-snapshot-blind']}
    for item in live.values():
        item['labels'].update(tier='page', audience='human')
    desired = copy.deepcopy(provisioner.scoped_rules(live, scope))
    assert list(desired) == uids
    for item in desired.values():
        item['labels'].update(tier='agent', audience='agent')
        item['notification_settings']['mute_time_intervals'] = ['omi-tier-silent']
    if drift == 'missing':
        del live[uids[1]]
    elif drift == 'query':
        live[uids[1]]['data'] = [{'refId': 'changed'}]
    elif drift == 'paused':
        live[uids[1]]['isPaused'] = True
    api = FakeGrafana(live)
    backup = tmp_path / 'backup'
    if drift:
        with pytest.raises(ValueError, match='missing shadow or drift'):
            provisioner.reconcile(api, desired, backup=backup, scope=scope.name)
        assert not api.writes
        return
    assert provisioner.reconcile(api, desired, backup=backup, scope=scope.name) == []
    assert [(method, path) for method, path, *_ in api.writes] == [('PUT', provisioner.API + '/' + uid) for uid in uids]
    assert json.loads(backup.read_text())['rules'] == [live[uid] for uid in uids]
    api.writes.clear()
    assert provisioner.reconcile(api, desired, backup=tmp_path / 'retry', scope=scope.name) == []
    assert not api.writes
    # A reviewed rollback restores exactly the old route, even after a partial apply.
    previous = provisioner.scoped_rules(live, scope)
    api.live[uids[0]] = live[uids[0]]
    assert provisioner.reconcile(api, previous, backup=tmp_path / 'rollback', scope=scope.name) == []
    assert [path for _, path, *_ in api.writes] == [provisioner.API + '/' + uids[1]]
    for uid in uids:
        assert provisioner.comparable(api.live[uid]) == provisioner.comparable(previous[uid])


@pytest.mark.parametrize('bad_side', ['live', 'desired'])
def test_device_signals_refuses_muted_page_on_either_side(provisioner, tmp_path, bad_side):
    uids = provisioner.monitoring_scope.DEVICE_SIGNAL_SHADOWS
    desired = {uid: rule(uid) for uid in uids}
    for item in desired.values():
        item['labels'].update(tier='page', audience='human')
    live = copy.deepcopy(desired)
    invalid = live if bad_side == 'live' else desired
    invalid[uids[1]]['notification_settings']['mute_time_intervals'] = ['omi-tier-silent']
    api = FakeGrafana(live)
    with pytest.raises(ValueError, match='unapproved shadow route|drift outside'):
        provisioner.reconcile(api, desired, backup=tmp_path / 'backup', scope='device-signals')
    assert not api.writes


def test_unknown_scope_and_absent_scope_rules_fail_closed(provisioner):
    with pytest.raises(ValueError, match='unknown monitoring scope'):
        provisioner.monitoring_scope.resolve('not-a-scope')
    scope = provisioner.monitoring_scope.resolve('census')
    only_one = {'omi-census-snapshot-blind': rule('omi-census-snapshot-blind')}
    with pytest.raises(ValueError, match='absent from the combined export'):
        provisioner.scoped_rules(only_one, scope)


def test_scoped_drift_does_not_report_out_of_scope_rules(provisioner):
    api = FakeGrafana({'example': rule(), 'unrelated': rule('unrelated')})
    assert provisioner.reconcile(api, {'example': rule()}, scope='census') == []
    assert provisioner.reconcile(api, {'example': {**rule(), 'title': 'drifted'}}, scope='census') == [
        'example: divergent fields: title'
    ]


def test_scoped_apply_writes_only_scope_rules_and_backs_up_only_them(provisioner, tmp_path):
    api = FakeGrafana({'example': {**rule(), 'title': 'old'}, 'unrelated': rule('unrelated')})
    backup = tmp_path / 'backup'
    assert provisioner.reconcile(api, {'example': rule()}, backup=backup, scope='census') == []
    assert [write[0] for write in api.writes] == ['PUT']
    snapshot = json.loads(backup.read_text())
    assert snapshot['scope'] == 'census'
    assert [item['uid'] for item in snapshot['rules']] == ['example']
    assert snapshot['created_uids'] == []
    assert backup.stat().st_mode & 0o777 == 0o600


def test_unscoped_apply_keeps_the_whole_export_backup(provisioner, tmp_path):
    api = FakeGrafana({'example': {**rule(), 'title': 'old'}, 'unrelated': rule('unrelated')})
    backup = tmp_path / 'backup'
    assert provisioner.reconcile(api, {'example': rule()}, backup=backup) == [
        'unrelated: live but uncommitted (retained)'
    ]
    snapshot = json.loads(backup.read_text())
    assert set(snapshot) == {'schema_version', 'source_sha', 'source_run_id', 'rules', 'created_uids'}
    assert {item['uid'] for item in snapshot['rules']} == {'example', 'unrelated'}


def canary(provisioner, uid):
    return {
        **rule(uid),
        'execErrState': 'Alerting',
        'noDataState': 'Alerting',
        'data': [
            {
                'refId': 'A',
                'relativeTimeRange': {'from': 900, 'to': 0},
                'datasourceUid': 'prometheus',
                'model': {},
            },
            {
                'refId': 'B',
                'datasourceUid': '__expr__',
                'model': {'conditions': [{'evaluator': {'type': 'lt', 'params': [0]}}]},
            },
        ],
    }


def test_scoped_keep_last_requires_installed_canaries_before_any_write(provisioner, tmp_path):
    keep_last = {**rule(), 'execErrState': 'KeepLast'}
    canaries = {uid: canary(provisioner, uid) for uid in provisioner.CANARY_UIDS}
    api = FakeGrafana({})
    backup = tmp_path / 'backup'
    differences = provisioner.reconcile(
        api, {'example': keep_last}, backup=backup, scope='census', canary_rules=canaries
    )
    assert differences == [
        f'{uid}: scoped apply needs the committed datasource canary installed unchanged'
        for uid in sorted(provisioner.CANARY_UIDS)
    ]
    assert api.writes == []
    assert not backup.exists()


def test_scoped_keep_last_probe_failure_blocks_writes(provisioner, tmp_path):
    keep_last = {**rule(), 'execErrState': 'KeepLast'}
    canaries = {uid: canary(provisioner, uid) for uid in provisioner.CANARY_UIDS}

    class UnhealthyProbe(FakeGrafana):
        def request(self, path, body=None, method='GET', *, editable=False):
            if path == '/api/ds/query':
                return {'results': {}}
            return super().request(path, body, method, editable=editable)

    api = UnhealthyProbe(dict(canaries))
    backup = tmp_path / 'backup'
    differences = provisioner.reconcile(
        api, {'example': keep_last}, backup=backup, scope='census', canary_rules=canaries
    )
    assert differences and all('query failed' in item for item in differences)
    assert api.writes == []
    assert not backup.exists()


def mixed_provenance_group(folder='other', rule_group='other-group', prefix='other'):
    """Two live rules in one group that no single provisioner owns."""
    return {
        f'{prefix}-ui': {**rule(f'{prefix}-ui'), 'folderUID': folder, 'ruleGroup': rule_group, 'provenance': ''},
        f'{prefix}-api': {**rule(f'{prefix}-api'), 'folderUID': folder, 'ruleGroup': rule_group, 'provenance': 'api'},
    }


def test_unscoped_apply_still_rejects_mixed_provenance_in_an_unrelated_live_group(provisioner, tmp_path):
    """A full run keeps the pre-scope guard: every live group must be single-provenance."""
    live = {'example': rule(), **mixed_provenance_group()}
    api = FakeGrafana(live)
    backup = tmp_path / 'backup'
    with pytest.raises(ValueError, match='mixed provenance'):
        provisioner.reconcile(api, {'example': {**rule(), 'title': 'new'}}, backup=backup)
    assert api.writes == []
    assert not backup.exists()


def test_scoped_apply_ignores_an_unrelated_group_even_with_mixed_provenance(provisioner, tmp_path):
    """The census scope must not be blocked by provenance drift it cannot touch."""
    live = {'example': {**rule(), 'title': 'old'}, **mixed_provenance_group()}
    api = FakeGrafana(live)
    backup = tmp_path / 'backup'
    assert provisioner.reconcile(api, {'example': rule()}, backup=backup, scope='census') == []
    assert [write[0] for write in api.writes] == ['PUT']
    snapshot = json.loads(backup.read_text())
    assert [item['uid'] for item in snapshot['rules']] == ['example']


def test_scoped_apply_still_rejects_mixed_provenance_in_a_group_it_can_write(provisioner, tmp_path):
    """Narrowing the scan must not license a partial takeover of the census group."""
    live = {'example': {**rule(), 'provenance': ''}, 'sibling': {**rule('sibling'), 'provenance': 'api'}}
    api = FakeGrafana(live)
    backup = tmp_path / 'backup'
    with pytest.raises(ValueError, match='mixed provenance'):
        provisioner.reconcile(api, {'example': {**rule(), 'title': 'new'}}, backup=backup, scope='census')
    assert api.writes == []
    assert not backup.exists()


@pytest.mark.parametrize('mode', [['--lint'], ['--soniox-alert-only', '--lint']])
def test_offline_lint_resolves_scopes_against_the_full_export(provisioner, monkeypatch, mode):
    """The Soniox dispatch lints a narrowed rule set; scopes still resolve fully."""
    monkeypatch.setattr(sys, 'argv', ['provision_monitoring_alerts.py', *mode])
    assert provisioner.main() == 0


def test_probe_datasources_cannot_be_narrowed_by_a_scope(provisioner, monkeypatch):
    """A scoped probe would skip every canary and report a hollow pass."""
    monkeypatch.setattr(sys, 'argv', ['provision_monitoring_alerts.py', '--probe-datasources', '--scope', 'census'])
    assert provisioner.main() == 1


@pytest.fixture
def queue_contacts(provisioner):
    from scripts import redis_pager_route as routes

    url = 'https://fixture-pager.run.app' + routes.QUEUE_PUBLISH_PATH
    phone = {
        'name': routes.QUEUE_PAGE_RECEIVER,
        'uid': routes.QUEUE_CONTACT_UID,
        'type': 'webhook',
        'disableResolveMessage': False,
        'settings': {
            'url': url,
            'hmacConfig': {
                'header': 'X-Grafana-Alerting-Signature',
                'timestampHeader': 'X-Grafana-Alerting-Timestamp',
                'secret': '[REDACTED]',
            },
        },
    }
    return [phone]


def test_full_apply_does_not_require_goal_pipeline_telegram_contact(provisioner, tmp_path, monkeypatch, capsys):
    desired = provisioner.load_rules(provisioner.RULES)
    queue_uids = provisioner.QUEUE_OWNER_UIDS | provisioner.QUEUE_PAGE_INSTANCES.keys()
    assert queue_uids <= desired.keys()
    existing_uid = sorted(provisioner.QUEUE_PAGE_INSTANCES)[0]
    previous = {**desired[existing_uid], 'title': 'previous title', 'provenance': 'api'}
    api = FakeGrafana({existing_uid: previous})
    backup = tmp_path / 'backup.json'
    monkeypatch.delenv('PAGER_QUEUE_PUBLISHER_URL', raising=False)
    api.policies = {'receiver': provisioner.RECEIVER}

    monkeypatch.setenv('MONITOR_GRAFANA_TOKEN', 'fixture-token')
    monkeypatch.setattr(sys, 'argv', ['provision_monitoring_alerts.py', '--apply', '--backup-file', str(backup)])
    monkeypatch.setitem(provisioner.main.__globals__, 'Grafana', lambda url, token: api)
    monkeypatch.setitem(provisioner.reconcile.__globals__, 'probe_datasources', lambda api, canaries: [])
    exit_code = provisioner.main()
    output = capsys.readouterr()

    deferred = set()
    applied = desired.keys() - {provisioner.REDIS_PAGER_UID}
    assert exit_code == 0
    assert set(api.live) == applied | {existing_uid}
    assert {body['uid'] for _, _, body, _ in api.writes} == applied
    assert not any(line.startswith('DRIFT ') for line in output.out.splitlines())
    assert [line for line in output.out.splitlines() if line.startswith('DEFERRED ')] == [
        f'DEFERRED {uid}: queue contact not installed' for uid in sorted(deferred)
    ]
    assert f'Verified {len(applied)} bulk-managed alert definitions; no drift' in output.out
    snapshot = json.loads(backup.read_text())
    assert snapshot['rules'] == [previous]
    assert snapshot['created_uids'] == sorted(applied - {existing_uid})
    assert not any(
        api.live[uid]['notification_settings']['receiver'] == provisioner.QUEUE_PAGE_RECEIVER
        for uid in QUEUE_SILENT_UIDS
    )


def test_queue_phone_contact_is_dedicated_and_cannot_shadow_the_redis_pilot(provisioner, queue_contacts):
    from scripts import redis_pager_route as routes

    contacts = queue_contacts
    phone = contacts[0]
    url = phone['settings']['url']
    page = 'omi-flow-no-drain-6-page'
    desired = provisioner.load_rules(provisioner.RULES)
    desired_rules = {page: desired[page]}
    root = {'receiver': routes.TELEGRAM_RECEIVER}
    assert routes.queue_contact_error(contacts, {page: desired[page]}, root, url, desired_rules) is None

    live_phone_rule = {
        **desired[page],
        'notification_settings': {**desired[page]['notification_settings'], 'receiver': routes.QUEUE_PAGE_RECEIVER},
    }
    assert routes.queue_contact_error([phone], {page: live_phone_rule}, root, url, desired_rules) is None
    assert routes.queue_contact_error([phone], {}, root, url, desired_rules) is None
    assert (
        routes.queue_contact_error(contacts + [dict(phone, name='another contact')], {}, root, url, desired_rules)
        is None
    )
    assert routes.queue_contact_error(contacts, {'another UID': live_phone_rule}, root, None, desired_rules)
    assert routes.queue_contact_error(contacts, {}, {'receiver': routes.QUEUE_PAGE_RECEIVER}, url, desired_rules)

    desired_phone_rule = {
        page: {
            **desired[page],
            'notification_settings': {**desired[page]['notification_settings'], 'receiver': routes.QUEUE_PAGE_RECEIVER},
        }
    }
    assert routes.queue_contact_error(contacts, {}, root, url, desired_phone_rule) is None
    assert routes.queue_contact_error([], {}, root, url, desired_phone_rule)
    invalid_phone = copy.deepcopy(phone)
    del invalid_phone['settings']['hmacConfig']
    assert 'missing verified timestamped HMAC' in routes.queue_contact_error(
        [invalid_phone], {}, root, url, desired_phone_rule
    )
    assert routes.rule_route_error(
        page, {**desired[page], 'notification_settings': {'receiver': routes.REDIS_PAGER_RECEIVER}}
    )
    assert routes.redis_receiver_scope_error({page: desired[page]}, root) is None


def test_census_apply_migrates_live_queue_phone_rules_without_owner_contact(provisioner, tmp_path, monkeypatch):
    full_desired = provisioner.load_rules(provisioner.RULES)
    census_scope = provisioner.monitoring_scope.resolve('census')
    desired = provisioner.scoped_rules(full_desired, census_scope)
    assert QUEUE_SILENT_UIDS <= desired.keys()

    live = {uid: full_desired[uid] for uid in provisioner.CANARY_UIDS}
    for uid in provisioner.QUEUE_PAGE_INSTANCES:
        live[uid] = {
            **full_desired[uid],
            'notification_settings': {
                **full_desired[uid]['notification_settings'],
                'receiver': provisioner.QUEUE_PAGE_RECEIVER,
                'mute_time_intervals': [],
            },
        }

    api = FakeGrafana(live)
    api.policies = {'receiver': provisioner.RECEIVER}
    monkeypatch.delenv('PAGER_QUEUE_PUBLISHER_URL', raising=False)
    monkeypatch.setitem(provisioner.reconcile.__globals__, 'probe_datasources', lambda api, canaries: [])

    errors = provisioner.reconcile(
        api,
        desired,
        backup=tmp_path / 'census-backup.json',
        scope='census',
        canary_rules=full_desired,
    )

    assert errors == []
    assert set(QUEUE_SILENT_UIDS) <= {body['uid'] for _, _, body, _ in api.writes}
    assert all(api.live[uid]['notification_settings']['receiver'] == TELEGRAM_RECEIVER for uid in QUEUE_SILENT_UIDS)


def reviewed_age_rules(provisioner, monkeypatch, uids):
    import hashlib

    original = {uid: {**rule(uid), 'provenance': 'api', 'ruleGroup': 'retired'} for uid in uids}
    hashes = {
        uid: hashlib.sha256(
            json.dumps(provisioner.comparable(item), sort_keys=True, separators=(',', ':')).encode()
        ).hexdigest()
        for uid, item in original.items()
    }
    monkeypatch.setattr(provisioner.census_age_retirement, 'reviewed', lambda: hashes)
    return original


def test_census_apply_leaves_all_27_active_age_rules_untouched(provisioner, tmp_path, monkeypatch):
    full_desired = provisioner.load_rules(provisioner.RULES)
    scope = provisioner.monitoring_scope.resolve('census')
    desired = provisioner.scoped_rules(full_desired, scope)
    age_uids = set(provisioner.census_age_retirement.reviewed())
    assert len(desired) == 34
    assert len(age_uids) == 27

    age_rules = {uid: {**rule(uid), 'ruleGroup': 'historical-age'} for uid in age_uids}
    canaries = {uid: full_desired[uid] for uid in provisioner.CANARY_UIDS}
    live = {**desired, **canaries, **age_rules}
    before_age = copy.deepcopy({uid: live[uid] for uid in age_uids})
    api = FakeGrafana(live)
    api.policies = {'receiver': provisioner.RECEIVER}
    monkeypatch.delenv('PAGER_QUEUE_PUBLISHER_URL', raising=False)
    monkeypatch.setitem(provisioner.reconcile.__globals__, 'probe_datasources', lambda api, rules: [])
    backup = tmp_path / 'census-backup.json'

    assert provisioner.reconcile(api, desired, backup=backup, scope='census', canary_rules=full_desired) == []
    assert api.writes == []
    assert {uid: api.live[uid] for uid in age_uids} == before_age
    assert all(api.live[uid]['isPaused'] is False for uid in age_uids)

    snapshot = json.loads(backup.read_text())
    assert snapshot['scope'] == 'census'
    assert {item['uid'] for item in snapshot['rules']} == set(desired)
    assert not (age_uids & {item['uid'] for item in snapshot['rules']})
    assert snapshot['created_uids'] == []


def test_census_drift_still_checks_each_of_its_34_scoped_rules(provisioner):
    full_desired = provisioner.load_rules(provisioner.RULES)
    desired = provisioner.scoped_rules(full_desired, provisioner.monitoring_scope.resolve('census'))
    assert len(desired) == 34

    for uid, expected in desired.items():
        live = copy.deepcopy(desired)
        live[uid]['title'] = expected['title'] + ' drift'
        api = FakeGrafana(live)
        assert provisioner.reconcile(api, desired, scope='census') == [f'{uid}: divergent fields: title']
        assert api.writes == []


def test_census_scoped_backup_can_restore_a_rule_without_touching_age_rules(provisioner, tmp_path, monkeypatch):
    full_desired = provisioner.load_rules(provisioner.RULES)
    desired = provisioner.scoped_rules(full_desired, provisioner.monitoring_scope.resolve('census'))
    age_uids = set(provisioner.census_age_retirement.reviewed())
    age_rules = {uid: {**rule(uid), 'ruleGroup': 'historical-age'} for uid in age_uids}
    canaries = {uid: full_desired[uid] for uid in provisioner.CANARY_UIDS}
    target = next(iter(desired))
    previous = {**desired[target], 'title': 'pre-apply definition'}
    live = {**desired, target: previous, **canaries, **age_rules}
    before_age = copy.deepcopy({uid: live[uid] for uid in age_uids})
    api = FakeGrafana(live)
    api.policies = {'receiver': provisioner.RECEIVER}
    monkeypatch.delenv('PAGER_QUEUE_PUBLISHER_URL', raising=False)
    monkeypatch.setitem(provisioner.reconcile.__globals__, 'probe_datasources', lambda api, rules: [])
    backup = tmp_path / 'before-apply.json'

    assert provisioner.reconcile(api, desired, backup=backup, scope='census', canary_rules=full_desired) == []
    assert [entry[2]['uid'] for entry in api.writes] == [target]
    snapshot = json.loads(backup.read_text())
    assert {item['uid'] for item in snapshot['rules']} == set(desired)
    assert next(item for item in snapshot['rules'] if item['uid'] == target) == previous

    restore_rules = {item['uid']: item for item in snapshot['rules']}
    assert (
        provisioner.reconcile(
            api,
            restore_rules,
            backup=tmp_path / 'before-restore.json',
            scope='census',
            canary_rules=full_desired,
        )
        == []
    )
    assert provisioner.comparable(api.live[target]) == provisioner.comparable(previous)
    assert {uid: api.live[uid] for uid in age_uids} == before_age
    assert all(entry[2]['uid'] not in age_uids for entry in api.writes)


def test_census_retirement_helper_sends_api_header_and_reads_back_each_put(provisioner, monkeypatch):
    uids = ('omi-census-age-b-result_ready', 'omi-census-age-b-retry')
    original = reviewed_age_rules(provisioner, monkeypatch, uids)
    live = copy.deepcopy(original)
    requests = []

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return json.dumps(self.payload).encode()

    class Opener:
        def open(self, request, timeout):
            path_uid = request.full_url.rsplit('/', 1)[-1]
            method = request.get_method()
            headers = {key.lower(): value for key, value in request.header_items()}
            requests.append((method, path_uid, headers, request.data))
            if method == 'GET':
                return Response(copy.deepcopy(live[path_uid]))
            assert method == 'PUT'
            body = json.loads(request.data)
            if headers.get('x-disable-provenance') == 'true':
                live[path_uid].update(body)
            return Response(copy.deepcopy(live[path_uid]))

    monkeypatch.setattr(provisioner.urllib.request, 'build_opener', lambda *_args: Opener())
    api = provisioner.Grafana('https://monitor.omi.me', 'test-token')
    provisioner.census_age_retirement.pause(
        api, provisioner.API, original, provisioner.definition, provisioner.comparable
    )

    assert [(method, uid) for method, uid, *_ in requests] == [
        (method, uid) for uid in uids for method in ('GET', 'PUT', 'GET')
    ]
    for index, uid in enumerate(uids):
        get_before, put, get_after = requests[index * 3 : index * 3 + 3]
        assert get_before[0] == get_after[0] == 'GET'
        assert put[0] == 'PUT' and put[1] == uid
        assert put[2]['x-disable-provenance'] == 'true'
        assert json.loads(put[3]) == {**provisioner.definition(original[uid]), 'isPaused': True}
        assert live[uid]['isPaused'] is True


def test_census_retirement_silent_noop_fails_before_success_or_next_put(provisioner, monkeypatch, capsys):
    uids = ('omi-census-age-b-result_ready', 'omi-census-age-b-retry')
    original = reviewed_age_rules(provisioner, monkeypatch, uids)
    api = FakeGrafana(original)
    api.ignore_writes = True

    with pytest.raises(ValueError, match='census pause did not persist'):
        provisioner.census_age_retirement.pause(
            api, provisioner.API, original, provisioner.definition, provisioner.comparable
        )

    assert len(api.writes) == 1
    assert api.writes[0][0] == 'PUT'
    assert api.writes[0][1] == f'{provisioner.API}/{uids[0]}'
    assert api.live[uids[0]]['isPaused'] is False
    assert capsys.readouterr().out == ''
