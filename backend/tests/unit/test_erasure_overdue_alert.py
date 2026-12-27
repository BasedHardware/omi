"""An erasure or a cut that a delete still owes after three hours alerts, whatever day the delete was made."""

from datetime import timedelta
import json
from pathlib import Path
import re
from types import SimpleNamespace

from prometheus_client import REGISTRY
import pytest
import yaml

from database import conversation_batch_purge_jobs as purge_jobs
from database import conversation_tombstones
from database.privacy_check_metrics import ERASURE_OVERDUE, observe_erasures_overdue
from scripts.check_prometheus_gmp_keep import effective_rules
from tests.unit.test_conversation_delete_accept import UID, gate_client, plane  # noqa: F401 - fixtures

BACKEND = Path(__file__).resolve().parents[2]
CHARTS = BACKEND / 'charts'
METRIC = 'omi_sync_conversation_erasure_passes_total'
FULL = purge_jobs.ERASURE_COLLECTION
JOB = purge_jobs.erasure_job_id(UID, 'c1')


def _owed(client):
    return client.docs.get(f'{FULL}/{JOB}')


class _Queue:
    """The jobs of one queue, with the one query shape that the check makes."""

    def __init__(self, client, name):
        self.rows = [row for path, row in client.docs.items() if path.startswith(f'{name}/')]

    def where(self, *, filter):
        assert filter.op_string == '<='
        self.rows = [row for row in self.rows if row[filter.field_path] <= filter.value]
        return self

    def order_by(self, field):
        self.rows.sort(key=lambda row: row[field])
        return self

    def limit(self, count):
        self.rows = self.rows[:count]
        return self

    def stream(self, **kwargs):
        return [SimpleNamespace(to_dict=lambda row=row: dict(row)) for row in self.rows]


def _pass(client, now):
    """The one result that a dispatcher's scan of a queue counts."""

    def read():
        return {
            r: REGISTRY.get_sample_value(METRIC, {'result': r, 'reason': 'other'})
            for r in ('clear', 'overdue', 'held', 'error')
        }

    before = read()
    observe_erasures_overdue(_Queue(client, FULL), now)
    [result] = [name for name, value in read().items() if value == before[name] + 1]
    return result


def _owe(client, job=JOB, **fields):
    row = {**purge_jobs.accept_fields(UID, 'c1'), **fields}
    client.docs[f'{FULL}/{job}'] = row
    return row['accepted_at']


def test_only_what_is_owed_for_three_hours_counts_overdue(plane):  # noqa: F811
    since = _owe(plane, last_outcome='failed')
    assert _pass(plane, since + ERASURE_OVERDUE - timedelta(minutes=1)) == 'clear'
    assert _pass(plane, since + ERASURE_OVERDUE) == 'overdue'
    assert _pass(plane, since + timedelta(days=9)) == 'overdue'
    del plane.docs[f'{FULL}/{JOB}']
    assert _pass(plane, since + timedelta(days=9)) == 'clear'


def test_a_legal_hold_is_counted_apart_and_hides_nothing_else(plane):  # noqa: F811
    since = _owe(plane, last_outcome='held')
    late = since + timedelta(days=2)
    assert _pass(plane, late) == 'held'
    _owe(plane, job='another', last_outcome='failed')
    assert _pass(plane, late) == 'overdue'


def test_a_job_that_never_ran_is_overdue(plane):  # noqa: F811
    assert _pass(plane, _owe(plane) + timedelta(days=1)) == 'overdue'


def test_held_jobs_that_fill_the_scan_are_not_an_all_clear(plane):  # noqa: F811
    for number in range(200):
        since = _owe(plane, job=f'held-{number}', last_outcome='held')
    assert _pass(plane, since + timedelta(days=1)) == 'error'


@pytest.mark.parametrize('collection', [FULL, purge_jobs.PARTIAL_ERASURE_COLLECTION])
@pytest.mark.parametrize('fails', ['scan', 'check'])
def test_a_failure_is_counted_and_a_failed_check_never_stops_the_dispatch(fails, collection):
    class Broken:
        """The scan of due jobs is the first query and the overdue check is the second."""

        order_by = limit = lambda self, *args: self
        collection = lambda self, name: self
        queries = 0

        def where(self, **kwargs):
            self.queries += 1
            return self

        def stream(self, **kwargs):
            if self.queries == ('scan', 'check').index(fails) + 1:
                raise ConnectionError('no answer')
            return []

    before = REGISTRY.get_sample_value(METRIC, {'result': 'error', 'reason': 'other'})
    if fails == 'scan':
        with pytest.raises(ConnectionError):
            purge_jobs.due_jobs(firestore_client=Broken(), collection=collection)
    else:
        assert purge_jobs.due_jobs(firestore_client=Broken(), collection=collection) == []
    assert REGISTRY.get_sample_value(METRIC, {'result': 'error', 'reason': 'other'}) == before + 1


def test_a_repeated_accept_keeps_the_age(plane):  # noqa: F811
    conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=plane)
    first = _owed(plane)['accepted_at'] = _owed(plane)['accepted_at'] - timedelta(days=1)
    conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=plane)
    assert _owed(plane)['accepted_at'] == first


def test_a_failing_erasure_is_overdue_until_it_finishes(plane):  # noqa: F811
    def stop(*args):
        raise RuntimeError('no room')

    def run(erase):
        generation, _ = purge_jobs.claim_dispatch(JOB, firestore_client=plane, collection=FULL)
        return purge_jobs.run_erasure_job(JOB, generation, erase=erase, firestore_client=plane)

    conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=plane)
    since = _owed(plane)['accepted_at']
    with pytest.raises(RuntimeError):
        run(stop)
    assert _owed(plane)['last_outcome'] == 'failed'
    conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=plane)
    late = since + timedelta(days=1)
    assert _pass(plane, late) == 'overdue'
    _owed(plane)['due_at'] = since
    assert run(lambda *args: None) == 'erased'
    assert _pass(plane, late) == 'clear'


def _rule(name):
    rules = json.loads((CHARTS / 'monitoring' / name).read_text())
    [rule] = [rule for rule in rules if rule['uid'] == 'omi-conversation-erasure-overdue']
    return rule


def test_the_alert_reads_what_every_possible_dispatcher_exports():
    rule = _rule('alerts/backend-sync.json')
    assert rule == _rule('alert-rules.json')
    expr = rule['data'][0]['model']['expr']
    assert f'{METRIC}{{result=~"overdue|error"}}[30m]' in expr
    # One pass a minute, so one late job passes this by itself.
    assert rule['data'][2]['model']['expression'] == '$A > 10' and rule['for'] == '15m'
    for values in ('backend-listen/prod_omi_backend_listen_values.yaml', 'pusher/prod_omi_pusher_values.yaml'):
        assert METRIC in (CHARTS / values).read_text()


@pytest.mark.parametrize('metric', [METRIC, 'omi_sync_merged_sources_total'])
@pytest.mark.parametrize('service', ['backend_integration', 'backend_sync', 'sync'])
def test_the_cloud_run_scrape_keeps_the_metric(service, metric):
    profile = yaml.safe_load((BACKEND / 'deploy' / f'cloud_run_gmp_{service}.yaml').read_text())
    rules = [
        rule for endpoint in profile['spec']['endpoints'] for rule in effective_rules(endpoint['metricRelabeling'])
    ]
    named = [rule for rule in rules if rule.get('sourceLabels') == ['__name__']]
    matches = {rule['action'] for rule in named if re.fullmatch(rule['regex'], metric)}
    assert 'keep' in matches and 'drop' not in matches


@pytest.mark.parametrize('field', ['sync_merged_from', 'unresolved_source_ids'])
def test_accept_refuses_malformed_source_lists(plane, field):  # noqa: F811
    plane.docs[f'users/{UID}/conversations/c1'][field] = 'abc'
    with pytest.raises(conversation_tombstones.ConversationDeleteTargetChanged):
        conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=plane)
    assert not _owed(plane)


@pytest.mark.parametrize('defer', [True, False])
def test_rearming_keeps_the_first_acceptance(plane, defer):  # noqa: F811
    conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=plane)
    first = _owed(plane)['accepted_at'] = _owed(plane)['accepted_at'] - timedelta(days=1)
    if defer:
        conversation_tombstones.defer_audio_erasure(UID, 'c1', source_ids=[])
    else:
        conversation_tombstones.owe_audio_purge(UID, 'c1', source_ids=[], due_in_seconds=60)
    assert _owed(plane)['accepted_at'] == first


def test_overdue_scan_names_a_held_merge(plane):  # noqa: F811
    since = _owe(plane, last_outcome='held_merge')
    labels = {'result': 'overdue', 'reason': 'held_merge'}
    before = REGISTRY.get_sample_value(METRIC, labels)
    observe_erasures_overdue(_Queue(plane, FULL), since + ERASURE_OVERDUE)
    assert REGISTRY.get_sample_value(METRIC, labels) == before + 1
    rule = _rule('alerts/backend-sync.json')
    assert 'sum by (reason)' in rule['data'][0]['model']['expr']
    assert 'waiting for a held merge' in rule['annotations']['summary'].lower()


def test_mixed_overdue_jobs_count_each_reason_and_use_a_general_summary(plane):
    from database.privacy_check_metrics import ERASURE_PASSES

    counters = [ERASURE_PASSES.labels('overdue', reason)._value for reason in ('held_merge', 'hop_limit', 'other')]
    before = [counter.get() for counter in counters]
    for i, outcome in enumerate(('held_merge', 'hop_limit', 'failed', 'busy', 'held')):
        since = _owe(plane, job=str(i), last_outcome=outcome)
    observe_erasures_overdue(_Queue(plane, FULL), since + ERASURE_OVERDUE)
    assert [counter.get() - value for counter, value in zip(counters, before)] == [1, 1, 2]
    rule = _rule('alerts/backend-sync.json')
    assert 'reason!="held_merge"' in rule['data'][1]['model']['expr']
    # Alert text carries no template: it names each reason instead.
    assert all(reason in rule['annotations']['summary'] for reason in ('held_merge', 'hop_limit', 'other'))


def test_a_failed_batch_read_still_checks_overdue_interrupted_deletes(plane, monkeypatch):
    from database.privacy_check_metrics import ERASURE_PASSES
    from utils.conversations import deletion_batch_purge as dispatcher

    partial = purge_jobs.PARTIAL_ERASURE_COLLECTION
    job = purge_jobs.accept_fields(UID, 'c1')
    job['accepted_at'] -= timedelta(days=1)
    plane.docs[f'{partial}/{JOB}'] = job
    scan = purge_jobs.due_jobs

    def read(*, limit, collection=purge_jobs.COLLECTION):
        if collection == purge_jobs.COLLECTION:
            raise ConnectionError('batch unavailable')
        if collection == partial:
            client = SimpleNamespace(collection=lambda name: _Queue(plane, name))
            return scan(limit=limit, collection=collection, firestore_client=client)
        return []

    monkeypatch.setattr(dispatcher, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr(purge_jobs, 'due_jobs', read)
    overdue = ERASURE_PASSES.labels('overdue', 'other')._value
    before = overdue.get()
    with pytest.raises(ConnectionError, match='batch unavailable'):
        dispatcher.reconcile_conversation_batch_purges()
    assert overdue.get() == before + 1
