"""Validate the per-rule Soniox inverse through Grafana's legacy API."""

import copy
import json
import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts/restore_soniox_alert.py'


@pytest.fixture(scope='module')
def restore_tool():
    return SimpleNamespace(**runpy.run_path(str(SCRIPT)))


def resource(uid, title, provenance='api'):
    return {
        'uid': uid,
        'folderUID': 'folder',
        'ruleGroup': 'group',
        'title': title,
        'condition': 'A',
        'data': [],
        'isPaused': False,
        'provenance': provenance,
    }


class FakeGrafana:
    def __init__(self, rules):
        self.live = copy.deepcopy(rules)
        self.writes = []
        self.read_count = 0
        self.before_second_read = None
        self.before_write = None
        self.after_write = None

    def rules(self):
        self.read_count += 1
        if self.read_count == 2 and self.before_second_read is not None:
            callback, self.before_second_read = self.before_second_read, None
            callback()
        return copy.deepcopy(self.live)

    def request(self, path, body=None, method='GET', *, editable=False):
        self.writes.append((method, path, copy.deepcopy(body), editable))
        if self.before_write is not None:
            callback, self.before_write = self.before_write, None
            callback()
        uid = path.rsplit('/', 1)[-1]
        if method == 'PUT':
            restored = copy.deepcopy(body)
            restored['provenance'] = '' if editable else 'api'
            self.live[uid] = restored
        elif method == 'DELETE':
            self.live.pop(uid, None)
        else:
            raise AssertionError(f'unexpected method {method}')
        if self.after_write is not None:
            callback, self.after_write = self.after_write, None
            callback()
        return None


def snapshot_file(path, uid, prior, desired, source_sha='a' * 40, source_run_id='123'):
    payload = {
        'schema_version': 3,
        'source_sha': source_sha,
        'source_run_id': source_run_id,
        'rules': [] if prior is None else [prior],
        'created_uids': [] if prior is not None else [uid],
        'soniox_alert_rollback': {
            'uid': uid,
            'desired': desired,
            'previous_rule': prior,
            'desired_provenance': 'api',
        },
    }
    path.write_text(json.dumps(payload))
    return payload


def test_existing_rule_is_restored_with_exact_legacy_preimage(restore_tool, tmp_path):
    uid = restore_tool.SONIOX_DAILY_HOURS_UID
    prior = resource(uid, 'before')
    desired = resource(uid, 'after')
    path = tmp_path / 'backup.json'
    snapshot_file(path, uid, prior, desired)
    snapshot = restore_tool.load_snapshot(path, 'a' * 40, '123')
    api = FakeGrafana({uid: desired})

    message = restore_tool.restore_soniox_alert(api, snapshot, apply=True)

    assert message.endswith('verified legacy read-back')
    assert [(method, path) for method, path, _, _ in api.writes] == [('PUT', restore_tool.API + '/' + uid)]
    assert api.writes[0][2] == restore_tool.definition(prior)
    assert api.live[uid] == prior


def test_created_rule_is_deleted_through_legacy_api(restore_tool, tmp_path):
    uid = restore_tool.SONIOX_DAILY_HOURS_UID
    desired = resource(uid, 'new Soniox page')
    path = tmp_path / 'backup.json'
    snapshot_file(path, uid, None, desired)
    snapshot = restore_tool.load_snapshot(path, 'a' * 40, '123')
    api = FakeGrafana({uid: desired, 'other-rule': resource('other-rule', 'keep')})

    restore_tool.restore_soniox_alert(api, snapshot, apply=True)

    assert [(method, path, body, editable) for method, path, body, editable in api.writes] == [
        ('DELETE', restore_tool.API + '/' + uid, None, False)
    ]
    assert uid not in api.live
    assert 'other-rule' in api.live


def test_dry_run_and_already_restored_state_do_not_write(restore_tool, tmp_path):
    uid = restore_tool.SONIOX_DAILY_HOURS_UID
    prior = resource(uid, 'before')
    desired = resource(uid, 'after')
    path = tmp_path / 'backup.json'
    snapshot_file(path, uid, prior, desired)
    snapshot = restore_tool.load_snapshot(path, 'a' * 40, '123')

    api = FakeGrafana({uid: desired})
    assert restore_tool.restore_soniox_alert(api, snapshot, apply=False) == f'Would restore only {uid}'
    assert api.writes == []

    api = FakeGrafana({uid: prior})
    assert restore_tool.restore_soniox_alert(api, snapshot, apply=True).startswith('Soniox alert already')
    assert api.writes == []


def test_diverged_rule_refuses_to_overwrite(restore_tool, tmp_path):
    uid = restore_tool.SONIOX_DAILY_HOURS_UID
    prior, desired = resource(uid, 'before'), resource(uid, 'after')
    path = tmp_path / 'backup.json'
    snapshot_file(path, uid, prior, desired)
    snapshot = restore_tool.load_snapshot(path, 'a' * 40, '123')
    api = FakeGrafana({uid: resource(uid, 'concurrent edit')})

    with pytest.raises(ValueError, match='refusing to overwrite'):
        restore_tool.restore_soniox_alert(api, snapshot, apply=True)
    assert api.writes == []


@pytest.mark.parametrize('prior', [True, False])
def test_edit_between_rollback_reads_fails_the_drift_check(restore_tool, tmp_path, prior):
    uid = restore_tool.SONIOX_DAILY_HOURS_UID
    old = resource(uid, 'before') if prior else None
    desired = resource(uid, 'after')
    path = tmp_path / 'backup.json'
    snapshot_file(path, uid, old, desired)
    snapshot = restore_tool.load_snapshot(path, 'a' * 40, '123')
    api = FakeGrafana({uid: desired})

    def concurrent_edit():
        api.live[uid]['title'] = 'concurrent edit'

    api.before_second_read = concurrent_edit
    with pytest.raises(ValueError, match='changed after rollback planning'):
        restore_tool.restore_soniox_alert(api, snapshot, apply=True)
    assert api.live[uid]['title'] == 'concurrent edit'
    assert api.writes == []


def test_rollback_fails_if_post_write_readback_differs(restore_tool, tmp_path):
    uid = restore_tool.SONIOX_DAILY_HOURS_UID
    prior, desired = resource(uid, 'before'), resource(uid, 'after')
    path = tmp_path / 'backup.json'
    snapshot_file(path, uid, prior, desired)
    snapshot = restore_tool.load_snapshot(path, 'a' * 40, '123')
    api = FakeGrafana({uid: desired})

    def concurrent_post_write_edit():
        api.live[uid]['title'] = 'edit after rollback write'

    api.after_write = concurrent_post_write_edit
    with pytest.raises(ValueError, match='read-back differs'):
        restore_tool.restore_soniox_alert(api, snapshot, apply=True)
    assert api.live[uid]['title'] == 'edit after rollback write'


def test_wrong_run_or_sha_and_non_soniox_snapshot_fail_closed(restore_tool, tmp_path):
    uid = restore_tool.SONIOX_DAILY_HOURS_UID
    path = tmp_path / 'backup.json'
    snapshot_file(path, uid, None, resource(uid, 'new'))

    with pytest.raises(ValueError, match='selected source run'):
        restore_tool.load_snapshot(path, 'b' * 40, '123')
    with pytest.raises(ValueError, match='selected source run'):
        restore_tool.load_snapshot(path, 'a' * 40, '124')

    snapshot_file(path, 'other-rule', None, resource('other-rule', 'not Soniox'))
    with pytest.raises(ValueError, match='Soniox alert inverse'):
        restore_tool.load_snapshot(path, 'a' * 40, '123')
