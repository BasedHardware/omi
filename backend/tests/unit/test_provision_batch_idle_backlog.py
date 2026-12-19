"""Exercise scoped production provisioning against an offline Grafana transport."""

import copy
import json
import shutil
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PROMOTED = 'omi-batch-idle-promoted'
HUMAN = 'omi-batch-idle-50d'
FOLDER = '/api/folders/betdycdziadc0e'
MUTE = '/api/v1/provisioning/mute-timings/omi-tier-silent'
CONTACTS = '/api/v1/provisioning/contact-points'
RULES_API = '/api/v1/provisioning/alert-rules'
DATASOURCE_QUERY = '/api/ds/query'


class FakeGrafana:
    def __init__(self, live):
        self.live = copy.deepcopy(live)
        self.dependencies = {
            '/api/org': {'id': 1},
            FOLDER: {'uid': 'betdycdziadc0e'},
            MUTE: {'name': 'omi-tier-silent'},
            CONTACTS: [{'name': 'Omi - Services Alerting (Telegram)'}],
        }
        self.calls = []
        self.writes = []
        self.query_sample = 1
        self.after_write = lambda: None

    def rules(self):
        return self.request(RULES_API)

    def request(self, path, body=None, method='GET', *, editable=False):
        self.calls.append((method, path))
        if method == 'GET':
            return copy.deepcopy(self.live if path == RULES_API else self.dependencies[path])
        if path == DATASOURCE_QUERY:
            assert method == 'POST'
            ref = body['queries'][0]['refId']
            frame = {
                'schema': {'fields': [{'type': 'number'}]},
                'data': {'values': [[self.query_sample]]},
            }
            return {'results': {ref: {'frames': [frame]}}}

        self.writes.append((method, path))
        if method == 'DELETE':
            assert body is None
            del self.live[path.rsplit('/', 1)[1]]
        else:
            uid = body['uid']
            if method == 'POST':
                assert path == RULES_API and uid not in self.live
            else:
                assert method == 'PUT' and path == f'{RULES_API}/{uid}' and uid in self.live
            self.live[uid] = copy.deepcopy(body) | {'provenance': '' if editable else 'api'}
        self.after_write()


@pytest.fixture
def provisioner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'scripts'))
    import provision_batch_idle_backlog

    return provision_batch_idle_backlog


@pytest.fixture
def scenario(provisioner, tmp_path):
    p = provisioner
    desired, canaries = p.source_definitions(p.RULES)
    previous = desired[PROMOTED] | {'title': 'Original promoted alert', 'provenance': 'api', 'id': 17}
    neighbor = desired[HUMAN] | {'uid': 'neighbor', 'provenance': 'api', 'id': 18}
    api = FakeGrafana(canaries | {PROMOTED: previous, 'neighbor': neighbor})
    path = tmp_path / 'idle-backlog.json'
    identity = p.snapshot_identity('a' * 40, '123')
    return SimpleNamespace(
        p=p, api=api, desired=desired, path=path, identity=identity, previous=previous, canaries=canaries
    )


def capture(scenario):
    s = scenario
    s.p.prepare(s.api, s.desired, s.path, s.identity, canaries=s.canaries)
    return s.p.load_snapshot(s.path, s.identity)


def test_prepare_is_read_only_and_exclusively_records_both_previews(scenario, capsys):
    s = scenario
    snapshot = capture(s)
    assert stat.S_IMODE(s.path.stat().st_mode) == 0o600
    assert snapshot['previous'] == {PROMOTED: s.previous, HUMAN: None}
    assert snapshot['preview'] == {
        PROMOTED: {'title': {'before': s.previous['title'], 'after': s.desired[PROMOTED]['title']}},
        HUMAN: {'create': s.desired[HUMAN]},
    }
    assert set(snapshot['non_targets']) == {'neighbor', *s.p.CANARY_UIDS}
    assert s.api.calls == [
        *[('GET', path) for path in ('/api/org', RULES_API, FOLDER, CONTACTS, MUTE)],
        *[('POST', DATASOURCE_QUERY)] * len(s.p.CANARY_UIDS),
    ]
    assert not s.api.writes
    logged = capsys.readouterr().out
    assert all(f'Preview for {uid}:' in logged for uid in (PROMOTED, HUMAN))
    with pytest.raises(FileExistsError):
        capture(s)
    assert s.p.load_snapshot(s.path, s.identity) == snapshot


def test_apply_and_idempotent_restore_only_delete_an_apply_created_uid(scenario):
    s = scenario
    snapshot = capture(s)
    s.p.change_rules(s.api, snapshot, restore=False)
    assert s.api.writes == [('PUT', f'{RULES_API}/{PROMOTED}'), ('POST', RULES_API)]
    assert all(s.p.definition(s.api.live[uid]) == s.desired[uid] for uid in (PROMOTED, HUMAN))

    s.api.writes.clear()
    s.p.change_rules(s.api, snapshot, restore=True)
    assert s.api.writes == [('PUT', f'{RULES_API}/{PROMOTED}'), ('DELETE', f'{RULES_API}/{HUMAN}')]
    assert s.p.definition(s.api.live[PROMOTED]) == s.p.definition(s.previous)
    assert HUMAN not in s.api.live
    s.api.writes.clear()
    s.p.change_rules(s.api, snapshot, restore=True)
    assert s.api.writes == []


def test_apply_creates_and_restore_deletes_both_when_both_preimages_are_absent(scenario):
    s = scenario
    del s.api.live[PROMOTED]
    snapshot = capture(s)
    s.p.change_rules(s.api, snapshot, restore=False)
    s.p.change_rules(s.api, snapshot, restore=True)
    assert s.api.writes == [
        ('POST', RULES_API),
        ('POST', RULES_API),
        ('DELETE', f'{RULES_API}/{PROMOTED}'),
        ('DELETE', f'{RULES_API}/{HUMAN}'),
    ]
    assert set(s.api.live) == {'neighbor', *s.p.CANARY_UIDS}


def test_restore_refuses_when_preexisting_rule_is_missing(scenario):
    s = scenario
    snapshot = capture(s)
    s.p.change_rules(s.api, snapshot, restore=False)
    s.api.writes.clear()
    del s.api.live[PROMOTED]
    with pytest.raises(ValueError, match=PROMOTED):
        s.p.change_rules(s.api, snapshot, restore=True)
    assert s.api.writes == []
    assert HUMAN in s.api.live


def test_restore_recovers_first_write_of_a_partial_apply(scenario):
    s = scenario
    snapshot = capture(s)

    def fail_after_first_write():
        raise ValueError('ambiguous first write')

    s.api.after_write = fail_after_first_write
    with pytest.raises(ValueError, match='ambiguous first write'):
        s.p.change_rules(s.api, snapshot, restore=False)
    assert HUMAN not in s.api.live

    s.api.after_write = lambda: None
    s.api.writes.clear()
    s.p.change_rules(s.api, snapshot, restore=True)
    assert s.api.writes == [('PUT', f'{RULES_API}/{PROMOTED}')]


@pytest.mark.parametrize('restore', [False, True])
def test_target_drift_refuses_before_either_write(scenario, restore):
    s = scenario
    snapshot = capture(s)
    if restore:
        s.p.change_rules(s.api, snapshot, restore=False)
    s.api.writes.clear()
    # Drift on the second target must block writes to the first target.
    s.api.live[HUMAN] = s.desired[HUMAN] | {'title': 'Concurrent title', 'provenance': 'api'}
    with pytest.raises(ValueError, match=HUMAN):
        s.p.change_rules(s.api, snapshot, restore=restore)
    assert s.api.writes == []


@pytest.mark.parametrize('before_write', [False, True])
def test_apply_non_target_drift_fails_before_writing_or_at_readback(scenario, before_write):
    s = scenario
    snapshot = capture(s)

    def drift():
        s.api.live['neighbor']['title'] = 'Unrelated concurrent edit'

    if before_write:
        drift()
    else:
        s.api.after_write = drift
    with pytest.raises(ValueError, match='non-target rules changed against captured baseline: 1'):
        s.p.change_rules(s.api, snapshot, restore=False)
    assert len(s.api.writes) == (0 if before_write else 1)


def test_restore_rejects_non_target_drift_during_readback(scenario):
    s = scenario
    snapshot = capture(s)
    s.p.change_rules(s.api, snapshot, restore=False)
    s.api.writes.clear()
    s.api.after_write = lambda: s.api.live['neighbor'].update(title='Unrelated edit during restore')

    with pytest.raises(ValueError, match='non-target rules changed against captured baseline: 1'):
        s.p.change_rules(s.api, snapshot, restore=True)
    assert s.api.writes == [('PUT', f'{RULES_API}/{PROMOTED}')]
    assert HUMAN in s.api.live


def test_restore_with_stale_apply_baseline_only_writes_the_two_targets(scenario):
    s = scenario
    snapshot = capture(s)
    s.p.change_rules(s.api, snapshot, restore=False)
    s.api.writes.clear()
    s.api.live['neighbor']['title'] = 'Unrelated edit after apply'
    before_restore = s.p.fingerprints(s.api.live)
    assert before_restore != snapshot['non_targets']
    assert all(s.p.definition(s.api.live[uid]) == s.desired[uid] for uid in (PROMOTED, HUMAN))

    s.p.change_rules(s.api, snapshot, restore=True)

    assert s.api.writes == [('PUT', f'{RULES_API}/{PROMOTED}'), ('DELETE', f'{RULES_API}/{HUMAN}')]
    assert s.p.definition(s.api.live[PROMOTED]) == s.p.definition(s.previous)
    assert HUMAN not in s.api.live
    assert s.p.fingerprints(s.api.live) == before_restore


def test_incorrect_target_readback_stops_subsequent_writes(scenario):
    s = scenario
    snapshot = capture(s)
    s.api.after_write = lambda: s.api.live[PROMOTED].update(title='Wrong readback')
    with pytest.raises(ValueError, match=PROMOTED):
        s.p.change_rules(s.api, snapshot, restore=False)
    assert s.api.writes == [('PUT', f'{RULES_API}/{PROMOTED}')]


@pytest.mark.parametrize(
    'dependency,response,expected',
    [
        ('/api/org', {'id': 2}, 'expected production Grafana org 1'),
        (FOLDER, {}, 'production folder .* is missing'),
        (CONTACTS, [{'name': 'Another receiver'}], 'idle-backlog receiver is missing'),
        (MUTE, {}, 'reviewed mute timing omi-tier-silent is missing'),
    ],
)
def test_prepare_refuses_missing_dependencies(scenario, dependency, response, expected):
    s = scenario
    s.api.dependencies[dependency] = response
    with pytest.raises(ValueError, match=expected):
        capture(s)
    assert not s.path.exists()
    assert not s.api.writes


@pytest.mark.parametrize('field', ['folderUID', 'ruleGroup'])
def test_prepare_refuses_preimage_outside_reviewed_group(scenario, field):
    s = scenario
    s.api.live[PROMOTED][field] = 'elsewhere'
    with pytest.raises(ValueError, match=f'{PROMOTED}: preimage is outside the reviewed folder or rule group'):
        capture(s)
    assert not s.path.exists()
    assert not s.api.writes


@pytest.mark.parametrize('field', ['folderUID', 'ruleGroup'])
def test_load_snapshot_refuses_preimage_outside_reviewed_group(scenario, field):
    s = scenario
    snapshot = capture(s)
    snapshot['previous'][PROMOTED][field] = 'elsewhere'
    s.path.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError, match=f'{PROMOTED}: preimage is outside the reviewed folder or rule group'):
        s.p.load_snapshot(s.path, s.identity)


@pytest.mark.parametrize(
    'change',
    [None, {'isPaused': True}, {'execErrState': 'Error'}, {'noDataState': 'NoData'}, {'title': 'Live drift'}],
    ids=['missing', 'paused', 'wrong-error-state', 'wrong-no-data-state', 'definition-drift'],
)
def test_prepare_refuses_invalid_live_datasource_canary(scenario, change):
    s = scenario
    uid = s.p.CANARY_UIDS[0]
    if change is None:
        del s.api.live[uid]
    else:
        s.api.live[uid].update(change)
    with pytest.raises(ValueError, match=f'{uid}: expected an active, source-matching datasource canary'):
        capture(s)
    assert ('POST', DATASOURCE_QUERY) not in s.api.calls
    assert not s.path.exists()
    assert not s.api.writes


@pytest.mark.parametrize(
    'case,expected_error',
    [
        ('matching', None),
        ('drift', 'expected an active, source-matching datasource canary'),
        ('missing', 'datasource canary is missing from the pinned rules export'),
        ('failed-probe', 'query failed'),
    ],
)
def test_prepare_cli_checks_canaries_from_pinned_export(scenario, tmp_path, monkeypatch, capsys, case, expected_error):
    s = scenario
    uid = s.p.CANARY_UIDS[0]
    pinned = tmp_path / 'monitoring'
    shutil.copytree(s.p.RULES.parent / 'alerts', pinned / 'alerts')
    export = pinned / s.p.RULES.name
    shutil.copyfile(s.p.RULES, export)
    pinned_title = 'Pinned datasource canary'
    for path in (export, pinned / 'alerts' / 'datasource-health.json'):
        rules = json.loads(path.read_text())
        canary = next(rule for rule in rules if rule['uid'] == uid)
        if case == 'missing':
            rules.remove(canary)
        else:
            canary['title'] = pinned_title
        path.write_text(json.dumps(rules))
    if case in ('matching', 'failed-probe'):
        s.api.live[uid]['title'] = pinned_title
    if case == 'failed-probe':
        s.api.query_sample = None
    monkeypatch.setattr(s.p, 'Grafana', lambda *_: s.api)
    monkeypatch.setenv('MONITOR_GRAFANA_TOKEN', 'test-token')
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'provision_batch_idle_backlog.py',
            'prepare',
            '--rules-file',
            str(export),
            '--backup-file',
            str(s.path),
            '--source-sha',
            s.identity['source_sha'],
            '--source-run-id',
            s.identity['source_run_id'],
        ],
    )

    assert s.p.main() == (1 if expected_error else 0)
    if expected_error:
        assert f'{uid}: {expected_error}' in capsys.readouterr().err
    assert s.path.exists() == (expected_error is None)
    assert (('POST', DATASOURCE_QUERY) in s.api.calls) == (case in ('matching', 'failed-probe'))
    assert not s.api.writes


@pytest.mark.parametrize('restore', [False, True])
def test_wrong_org_refuses_mutation(scenario, restore):
    s = scenario
    snapshot = capture(s)
    s.api.dependencies['/api/org'] = {'id': 2}
    with pytest.raises(ValueError, match='expected production Grafana org 1'):
        s.p.change_rules(s.api, snapshot, restore=restore)
    assert not s.api.writes


@pytest.mark.parametrize('provenance,expected', [('', 'mixed provenance'), ('file', 'another provisioner')])
def test_prepare_refuses_mixed_or_foreign_group(scenario, provenance, expected):
    s = scenario
    s.api.live['neighbor']['provenance'] = provenance
    if provenance == 'file':
        s.api.live[PROMOTED]['provenance'] = provenance
    with pytest.raises(ValueError, match=expected):
        capture(s)
    assert not s.path.exists()
    assert not s.api.writes


def test_apply_rechecks_group_provenance(scenario):
    s = scenario
    del s.api.live[PROMOTED]
    snapshot = capture(s)
    # A provenance change must refuse even if the non-target hashes match.
    s.api.live['neighbor']['provenance'] = ''
    snapshot['non_targets'] = s.p.fingerprints(s.api.live)
    with pytest.raises(ValueError, match='destination group provenance changed'):
        s.p.change_rules(s.api, snapshot, restore=False)
    assert not s.api.writes


@pytest.mark.parametrize('field,value', [('source_run_id', '124'), ('source_sha', 'b' * 40), ('scope', 'other')])
def test_snapshot_from_another_apply_refuses(scenario, field, value):
    s = scenario
    capture(s)
    with pytest.raises(ValueError, match='does not match the selected apply run'):
        s.p.load_snapshot(s.path, s.identity | {field: value})


@pytest.mark.parametrize('tamper', ['digest', 'missing preimage', 'foreign preimage', 'target fingerprint'])
def test_invalid_snapshot_refuses(scenario, tamper):
    s = scenario
    snapshot = capture(s)
    if tamper == 'digest':
        snapshot['desired'][HUMAN]['title'] = 'Unreviewed'
    elif tamper == 'missing preimage':
        del snapshot['previous'][PROMOTED]
    elif tamper == 'foreign preimage':
        snapshot['previous'][PROMOTED]['uid'] = 'neighbor'
    else:
        snapshot['non_targets'][PROMOTED] = 'a' * 64
    s.path.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError, match='reviewed|preimage|fingerprints'):
        s.p.load_snapshot(s.path, s.identity)


@pytest.mark.parametrize('tamper', ['missing', 'extra', 'different'])
def test_bad_definitions_refuse_before_any_grafana_call(scenario, tamper):
    s = scenario
    if tamper == 'missing':
        del s.desired[HUMAN]
    elif tamper == 'extra':
        s.desired['neighbor'] = s.api.live['neighbor']
    else:
        s.desired[HUMAN]['title'] = 'Unreviewed'
    with pytest.raises(ValueError, match='reviewed'):
        capture(s)
    assert not s.api.calls and not s.path.exists()


def test_extra_rule_in_the_split_scope_refuses_even_if_combined_export_matches(scenario, tmp_path):
    s = scenario
    source = tmp_path / 'monitoring'
    shutil.copytree(s.p.RULES.parent / 'alerts', source / 'alerts')
    export = source / 'alert-rules.json'
    shutil.copyfile(s.p.RULES, export)
    split = source / 'alerts' / 'batch-idle-backlog.json'
    separate = source / 'alerts' / 'batch-queue-safety.json'
    rules = json.loads(separate.read_text())
    split.write_text(json.dumps(json.loads(split.read_text()) + [rules.pop()]))
    separate.write_text(json.dumps(rules))
    with pytest.raises(ValueError, match='must contain exactly the two'):
        s.p.source_definitions(export)


def test_dry_run_uses_no_credentials_and_reports_exactly_two_targets(provisioner, monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['provision_batch_idle_backlog.py', 'dry-run'])
    monkeypatch.delenv('MONITOR_GRAFANA_TOKEN', raising=False)
    assert provisioner.main() == 0
    assert capsys.readouterr().out.splitlines() == [f'Selected alert UID: {uid}' for uid in (PROMOTED, HUMAN)]


def test_copyback_age_definition_is_accepted_only_for_restore(scenario, monkeypatch):
    s = scenario
    snapshot = capture(s)
    old = snapshot['desired'][HUMAN]
    old['data'][0]['datasourceUid'] = 'prometheus'
    monkeypatch.setattr(s.p, 'COPYBACK_50D', s.p.digest(old))
    s.path.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError, match='reviewed idle-backlog'):
        s.p.load_snapshot(s.path, s.identity)
    assert s.p.load_snapshot(s.path, s.identity, restore=True) == snapshot
    old['for'] = '12h'
    s.path.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError, match='reviewed idle-backlog'):
        s.p.load_snapshot(s.path, s.identity, restore=True)
