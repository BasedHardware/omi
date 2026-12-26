"""The initial write refusal is never authority to reorder a later snapshot."""

from copy import deepcopy

import pytest

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from tests.unit.test_batch_pipeline_merge_fresh_first import NOW, OWNER, admitted, complete, merge_for
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction


class DeletionStore(MemoryStore):
    def __init__(self):
        super().__init__()
        self.deleted = set()
        self.after_refusal = None
        self.refused = None
        self.checks = []

    def check(self, uid, conversation_ids=(), expected_generation=None):
        self.checks.append((uid, tuple(conversation_ids), expected_generation))
        if self.refused:
            raise self.refused
        for cid in conversation_ids:
            if cid in self.deleted:
                raise BatchPrivacyBlocked('conversation_deleted', conversation_id=cid)

    def run(self, body):
        with self.lock:
            snapshot = deepcopy(self.rows)
            tx = MemoryTransaction(snapshot)
            tx.check_privacy = self.check
            result = body(tx)
            for table, key in snapshot.keys() - self.rows.keys():
                if table != 'results':
                    continue
                job = snapshot['jobs', key]
                try:
                    self.check(job['owner_id'], [job['conversation_id']], job['privacy_generation'])
                except BatchPrivacyBlocked:
                    if self.after_refusal:
                        update, self.after_refusal = self.after_refusal, None
                        update()
                    raise
            self.rows = snapshot
            return result


def ready(count=3):
    store, queue, leases = admitted({str(i): (1000 + i, None) for i in range(count)}, DeletionStore())
    for segment in leases:
        complete(queue, leases, segment)
        store.rows['jobs', segment].update(conversation_id='c' + segment, privacy_generation=3)
    store.deleted.add('c0')
    store.checks.clear()
    return store


@pytest.mark.parametrize('engine', ['python', 'to_go'])
@pytest.mark.parametrize('count', [1, 2, 3, 8])
def test_only_the_next_live_result_commits(count, engine):
    store = ready(count + 2)
    store.rows['owners', OWNER].update(batch_engine=engine, batch_engine_epoch=1)
    store.deleted.update('c' + str(i) for i in range(count))
    before = deepcopy(store.rows)
    merge = merge_for(store)
    assert merge.commit_next('heavy', NOW)['segment_id'] == str(count)
    assert merge.commit_next('heavy', NOW)['previous_segment_id'] == str(count)
    with pytest.raises(BatchPrivacyBlocked):
        merge.commit_next('heavy', NOW)
    assert store.rows['owners', OWNER]['log_sequence'] == 2
    for i in range(count):
        assert store.rows['jobs', str(i)] == before['jobs', str(i)]
        assert ('results', str(i)) not in store.rows
        assert ('heavy', ('c' + str(i),), 3) in store.checks


def test_bounded_prefix():
    store = ready(10)
    store.deleted.update('c' + str(i) for i in range(9))
    before = deepcopy(store.rows)
    with pytest.raises(BatchPrivacyBlocked):
        merge_for(store).commit_next('heavy', NOW)
    assert before == store.rows


@pytest.mark.parametrize(
    'change',
    [
        {'state': 'leased'},
        {'state': 'privacy_blocked'},
        {'state': 'provider_running'},
        {'owner_id': 'different'},
        {'shadow': True},
        {'source_alias_fallback': {'source_segment_id': '0'}},
        {'projection_binding': {'native_record': True, 'segment_ids': ['0', '1']}},
    ],
)
def test_never_jump_an_ineligible_intervening_job(change):
    store = ready()
    store.rows['jobs', '1'].update(change)
    before = deepcopy(store.rows)
    with pytest.raises(BatchPrivacyBlocked):
        merge_for(store).commit_next('heavy', NOW)
    assert store.rows == before


@pytest.mark.parametrize(
    'reason,target',
    [
        ('account_deleted', None),
        ('privacy_generation_changed', None),
        ('recording_privacy_changed', 'c0'),
        ('conversation_deleted', 'redirect'),
        ('conversation_deleted', None),
        ('conversation_redirect_missing', None),
    ],
)
def test_second_transaction_rechecks_authority(reason, target):
    store = ready()
    store.after_refusal = lambda: setattr(store, 'refused', BatchPrivacyBlocked(reason, conversation_id=target))
    with pytest.raises(BatchPrivacyBlocked) as caught:
        merge_for(store).commit_next('heavy', NOW)
    assert caught.value is store.refused
    assert not any(table == 'results' for table, _ in store.rows)


@pytest.mark.parametrize('race', ['restored', 'different_target', 'engine', 'owner'])
def test_stale_refusal_cannot_skip_a_changed_head(race):
    store = ready()

    def change():
        if race == 'restored':
            store.deleted.clear()
        elif race == 'different_target':
            store.deleted.add('replacement')
            store.rows['jobs', '0']['conversation_id'] = 'replacement'
        elif race == 'owner':
            store.rows['jobs', '0']['owner_id'] = 'different'
        else:
            store.rows['owners', OWNER].update(batch_engine='go', batch_engine_epoch=1)

    store.after_refusal = change
    with pytest.raises(BatchPrivacyBlocked):
        merge_for(store).commit_next('heavy', NOW)
    assert not any(table == 'results' for table, _ in store.rows)


def backlog(count=8):
    store = ready(count + 2)
    for i in range(count + 2):
        segment = str(i)
        store.rows['jobs', segment].update(
            fresh_capture=i in (0, count + 1), projection_binding={'segment_ids': [segment]}
        )
    return store


@pytest.mark.parametrize('at_cap', [False, True])
def test_deleted_fresh_head_cannot_let_backlog_starve_a_new_recording(at_cap):
    store = backlog()
    if at_cap:
        store.rows['owners', OWNER].update(log_sequence=4)
    merge = merge_for(store, wait=60)
    first = merge.commit_next('heavy', NOW)
    assert first['segment_id'] == '9' and first['fresh_first'] is True
    assert ('results', '0') not in store.rows
    if at_cap:
        with pytest.raises(BatchPrivacyBlocked):
            merge.commit_next('heavy', NOW)
        store.rows['owners', OWNER]['projection_watermark'] = '9'
    assert merge.commit_next('heavy', NOW)['segment_id'] == '1'


@pytest.mark.parametrize('has_fresh', [True, False])
def test_full_backlog_tail_preserves_fresh_priority(has_fresh):
    store = backlog(40)
    store.rows['jobs', '41']['fresh_capture'] = has_fresh
    entry = merge_for(store, wait=60).commit_next('heavy', NOW)
    assert entry['segment_id'] == ('41' if has_fresh else '1')
    assert bool(entry.get('fresh_first')) is has_fresh
    assert ('results', '0') not in store.rows


def test_unready_fresh_after_full_backlog_blocks_later_ready_fresh():
    store = backlog(40)
    store.rows['jobs', '40'].update(fresh_capture=True, state='leased')
    with pytest.raises(BatchPrivacyBlocked):
        merge_for(store, wait=60).commit_next('heavy', NOW)
    assert not any(table == 'results' for table, _ in store.rows)


@pytest.mark.parametrize('change', [{'shadow': True}, {'state': 'leased'}, {'owner_id': 'someone_else'}])
def test_invalid_fresh_candidate_aborts_deleted_head_retry(change):
    store = backlog()
    store.rows['jobs', '9'].update(change)
    with pytest.raises(BatchPrivacyBlocked):
        merge_for(store, wait=60).commit_next('heavy', NOW)
    assert not any(table == 'results' for table, _ in store.rows)
