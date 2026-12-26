"""Pre-PR main and new workers against real loopback Firestore transactions.

No cloud fallback. These tests inherit the isolated synthetic project fixture.
"""

from contextlib import contextmanager
from copy import deepcopy

import pytest

from database import batch_pipeline_conversation_purge as purge
from database import batch_pipeline_conversation_purge_scans as scans
from database import conversation_batch_purge_jobs as jobs
from tests.integration.test_conversation_purge_coalescing_emulator import (
    _assert_erased,
    _dispatch,
    _expire,
    _run,
    _seed,
    world,  # noqa: F401
)
from tests.integration.test_conversation_batch_purge_emulator import plane  # noqa: F401
from tests.support.pre_coalescing_worker import load_worker

pytestmark = pytest.mark.integration


@pytest.fixture
def old(monkeypatch, world):
    old = load_worker()
    # Only external side effects differ from production. Runner, traversal,
    # leases, journals, row deletion and transaction retries are the old source.
    monkeypatch.setattr(old.purge, 'conversation_objects', lambda *a, **k: [])
    monkeypatch.setattr(old.purge, 'purge_jobstore_owner', lambda *a: 0)
    monkeypatch.setattr(old.purge, 'mirror_refresh', lambda *a: None)
    monkeypatch.setattr(old.jobs, 'UNIT_YIELD_SECONDS', 0)
    return old


def _old_run(old, world, job, generation, **kwargs):
    return old.jobs.run_job(job, generation, firestore_client=world.client, sleep=lambda _: None, **kwargs)


def _row(world, job):
    return world.client.collection(jobs.COLLECTION).document(job).get().to_dict()


def _redrive(monkeypatch, old, world):
    # Run ordinary dispatch with the pre-PR jobs API, which has no delayed queue
    # to read. Only Cloud Tasks transport and probing are replaced.
    from utils.conversations import deletion_batch_purge as reconcile

    queued = []
    ordinary_due = old.jobs.due_jobs
    with monkeypatch.context() as scoped:
        scoped.setattr(reconcile, 'purge_jobs', old.jobs)
        scoped.setattr(
            old.jobs, 'due_jobs', lambda *, post_window=False, **kwargs: [] if post_window else ordinary_due(**kwargs)
        )
        scoped.setattr(reconcile, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
        scoped.setattr(reconcile, 'conversation_batch_purge_consumer_ready', lambda: True)
        scoped.setattr(reconcile, 'conversation_batch_purge_task_pending', lambda *a, **k: False)
        scoped.setattr(reconcile, 'enqueue_conversation_batch_purge', lambda job, gen, **k: queued.append((job, gen)))
        counts = reconcile.reconcile_conversation_batch_purges()
    assert counts.get('dispatched', 0) == len(queued)
    return queued


def test_old_dispatcher_picks_ordinary_work_and_leaves_paused_delayed_job(monkeypatch, world, old):
    monkeypatch.delenv('FIRESTORE_READ_LEVERS', raising=False)
    cid = 'synthetic-delayed'
    ordinary = world.arm(cid)
    delayed, fields = jobs.post_window_job(world.client, world.uid, cid)
    delayed.set(fields, merge=True)
    scheduled = delayed.get().get('post_window_due_at')
    assert delayed.id not in {doc.id for doc in old.jobs.due_jobs(now=scheduled, firestore_client=world.client)}
    assert old.jobs.claim_dispatch(delayed.id, now=scheduled, firestore_client=world.client) is None
    assert {job for job, _ in _redrive(monkeypatch, old, world)} == {ordinary}
    assert delayed.get().exists


def test_disabled_coalescing_allows_both_binaries_to_finish_redriven_tasks(monkeypatch, world, old):
    monkeypatch.setenv(scans.SWITCH, 'off')
    cids = ['one', 'two', 'three', 'four']
    ids = [world.arm(cid) for cid in cids]
    _seed(world, cids)
    for n, job in enumerate(ids):
        generation = _dispatch(world, job)
        runner = _run if n % 2 else lambda *a, **k: _old_run(old, *a, **k)
        # Interrupt each real legacy traversal at its first checkpoint.
        assert runner(world, job, generation, budget_seconds=0) == 'checkpointed'
        row = _row(world, job)
        assert not row.get('owner_scan') and not row.get('scan_epoch')
        assert row.get('progress')
    queued = _redrive(monkeypatch, old, world)
    assert {job for job, _ in queued} == set(ids)
    for n, (job, generation) in enumerate(queued):
        # Swap versions on redrive: old -> new and new -> old.
        if ids.index(job) % 2:
            assert _old_run(old, world, job, generation) == 'purged'
        else:
            assert _run(world, job, generation) == 'purged'
    _assert_erased(world, cids)


@pytest.mark.parametrize('role', ['leader', 'follower'])
def test_actual_old_delivery_into_leased_group_is_acknowledged_then_redriven(monkeypatch, world, old, role):
    cids = ['one', 'two']
    leader, follower = [world.arm(cid) for cid in cids]
    original = {job: _dispatch(world, job) for job in (leader, follower)}
    _seed(world, cids)
    _, scan = scans._claim(world.client, leader, original[leader])
    # A leaked old binary during rollback must not consume the shared cursor.
    progress = scans.ScanProgress(world.client, leader, scan, sleep=lambda _: None)
    progress.checkpoint({'ns': 1, 'phase': 'segments'})
    job = leader if role == 'leader' else follower
    assert _old_run(old, world, job, scan['members'][job]['generation']) == 'in_progress'
    if role == 'follower':
        assert _old_run(old, world, job, original[job]) == 'superseded'
    assert _row(world, job) and _row(world, leader)['owner_scan']['position']['ns'] == 1
    # Simulate the pre-floor binary receiving tasks after leases expire.
    _expire(world, scan)
    queued = _redrive(monkeypatch, old, world)
    assert {key for key, _ in queued} == {leader, follower}
    for key, generation in queued:
        assert _old_run(old, world, key, generation) == 'purged'
    _assert_erased(world, cids)


@pytest.mark.parametrize('role', ['leader', 'follower'])
@pytest.mark.parametrize('switch', ['on', 'off'])
def test_old_takeover_mid_group_then_new_worker_never_rejoins_stale_cursor(monkeypatch, world, old, role, switch):
    cids = ['one', 'two']
    leader, follower = [world.arm(cid) for cid in cids]
    generation = _dispatch(world, leader)
    _seed(world, cids)
    _, scan = scans._claim(world.client, leader, generation)
    progress = scans.ScanProgress(world.client, leader, scan, sleep=lambda _: None)
    progress.add_segments(follower, purge.NAMESPACES[0], ['mine-1'])
    progress.checkpoint({'ns': 2})  # Must never be used by the old binary or successor.
    _expire(world, scan)
    job = leader if role == 'leader' else follower
    pages = []
    query = old.purge.queries.owner_documents

    def observe(client, ns, table, key, **kwargs):
        pages.append((ns, table, kwargs.get('after')))
        return query(client, ns, table, key, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(old.purge.queries, 'owner_documents', observe)
        assert _old_run(old, world, job, scan['members'][job]['generation'], budget_seconds=0) == 'checkpointed'
    assert pages[0] == (purge.NAMESPACES[0], 'jobs', None)
    original_progress = deepcopy(_row(world, job)['progress'])
    with pytest.raises(jobs.RunSuperseded):
        progress.finish('completed')
    # Kill-switch handback must keep a replacement old worker's progress AND
    # each member's canonical journal, including the segment-only fallback.
    journals = {
        key: jobs.segment_records(key, purge.NAMESPACES[0], firestore_client=world.client) for key in (leader, follower)
    }
    monkeypatch.setenv(scans.SWITCH, switch)
    assert scans._claim(world.client, leader, generation) == ('legacy', None)
    assert _row(world, job)['progress'] == original_progress
    for key in (leader, follower):
        assert jobs.segment_records(key, purge.NAMESPACES[0], firestore_client=world.client) == journals[key]
        row = _row(world, key)
        assert not row.get('scan_epoch')
        assert _run(world, key, row['generation']) == 'purged'
    _assert_erased(world, cids)


def test_readiness_metadata_is_never_a_job_for_either_version(monkeypatch, world, old):
    marker = world.client.collection(jobs.COLLECTION).document('_owner_scan_v1_readiness')
    marker.set({'all_consumers_new': True})
    assert marker.id != jobs.job_id(world.uid, marker.id)
    assert old.jobs.claim_dispatch(marker.id, firestore_client=world.client) is None
    assert jobs.claim_dispatch(marker.id, firestore_client=world.client) is None
    assert old.jobs.due_jobs(firestore_client=world.client) == []
    assert jobs.due_jobs(firestore_client=world.client) == []
    assert scans.owner_candidates(world.uid, firestore_client=world.client) == []
    assert _redrive(monkeypatch, old, world) == []
    assert marker.get().exists


@pytest.mark.parametrize('when', ['during_seal', 'after_seal', 'after_checkpoint'])
@pytest.mark.parametrize('producer', ['old', 'new'])
def test_rearm_during_and_after_sealing_is_not_completed_by_old_group(monkeypatch, world, old, when, producer):
    cids = ['one', 'two']
    leader, follower = [world.arm(cid) for cid in cids]
    generation = _dispatch(world, leader)
    _seed(world, cids)

    def rearm():
        fields = (old.jobs if producer == 'old' else jobs).arm_fields(world.uid, 'two')
        world.client.collection(jobs.COLLECTION).document(follower).set(fields, merge=True)
        return fields

    armed = []
    candidates = scans.owner_candidates

    def during_seal(*args, **kwargs):
        snapshots = candidates(*args, **kwargs)
        armed.append(rearm())  # stale enumeration, fresh transactional seal reads
        return snapshots

    with monkeypatch.context() as scoped:
        if when == 'during_seal':
            scoped.setattr(scans, 'owner_candidates', during_seal)
        _, scan = scans._claim(world.client, leader, generation)
    progress = scans.ScanProgress(world.client, leader, scan, sleep=lambda _: None)
    if when == 'during_seal':
        assert scan['members'][follower]['armed_at'] == armed[0]['armed_at']
        progress.check_authority()
    else:
        if when == 'after_checkpoint':
            progress.checkpoint({'ns': 1, 'phase': 'discover'})
        rearm()
        with pytest.raises(jobs.RunSuperseded):
            progress.finish('completed')
        assert scans.handback(world.client, leader, scan['epoch'], scan['token'])
        assert _row(world, follower)
    # New rows behind a shared cursor and a newly armed post-seal conversation
    # must be visited by a fresh successor, never added to the old membership.
    late = world.arm('late')
    assert late not in scan['members']
    if when == 'during_seal':
        scans.handback(world.client, leader, scan['epoch'], scan['token'])
    _seed(world, [*cids, 'late'])
    assert _run(world, leader, generation) == 'purged'
    _assert_erased(world, [*cids, 'late'])


def test_switch_off_mid_group_hands_journals_back_before_legacy(monkeypatch, world, old):
    cids = ['one', 'two']
    leader, follower = [world.arm(cid) for cid in cids]
    generation = _dispatch(world, leader)
    _seed(world, cids)
    query = purge.queries.owner_documents
    before = {}

    def interrupt(client, ns, table, key, page=None, **kwargs):
        rows = query(client, ns, table, key, **kwargs) if page is None else page
        if table == 'artifacts' and not before:
            for job in (leader, follower):
                before[job] = (
                    deepcopy(_row(world, job).get('progress')),
                    jobs.segment_records(job, ns, firestore_client=client),
                )
                assert before[job][1]
            monkeypatch.setenv(scans.SWITCH, 'false')
        return rows

    union_query = purge.queries.owner_artifacts

    def interrupt_union(client, ns, key, uid, **kwargs):
        rows = union_query(client, ns, key, uid, **kwargs)
        interrupt(client, ns, 'artifacts', key, page=rows)
        return rows

    with monkeypatch.context() as scoped:
        scoped.setattr(purge.queries, 'owner_documents', interrupt)
        scoped.setattr(purge.queries, 'owner_artifacts', interrupt_union)
        assert _run(world, leader, generation) == 'superseded'
    for job, (position, segments) in before.items():
        row = _row(world, job)
        assert row.get('progress') == position and not row.get('scan_epoch')
        assert jobs.segment_records(job, purge.NAMESPACES[0], firestore_client=world.client) == segments
    queued = _redrive(monkeypatch, old, world)
    assert {job for job, _ in queued} == {leader, follower}
    for job, gen in queued:
        assert _old_run(old, world, job, gen) == 'purged'
    _assert_erased(world, cids)


def test_frozen_old_rearm_gap_demonstrates_why_the_floor_is_required(monkeypatch, world, old):
    """Reproduce the old binary's limitation on synthetic data, then recover it.

    The release floor excludes old binaries that cannot compare arm revisions.
    """
    cids = ['one', 'two']
    leader, follower = [world.arm(cid) for cid in cids]
    generation = _dispatch(world, leader)
    _seed(world, cids)
    _, scan = scans._claim(world.client, leader, generation)
    _expire(world, scan)
    rearmed = []

    def rearm_after_first_namespace(ns, uid):
        if not rearmed:
            world.arm('one')
            world.client.collection(f'{ns}_results').document('rearmed-behind-cursor').set(
                {'owner_key': world.key, 'owner_id': uid, 'conversation_id': 'one', 'segment_id': 'rearmed'}
            )
            rearmed.append(True)
        return 0

    monkeypatch.setattr(old.purge, 'purge_jobstore_owner', rearm_after_first_namespace)
    assert _old_run(old, world, leader, generation) == 'purged'
    assert rearmed and not _row(world, leader)
    remaining = world.client.collection(f'{purge.NAMESPACES[0]}_results').document('rearmed-behind-cursor')
    assert remaining.get().to_dict().get('projection_state') != 'erased'
    # Old completion ignored the re-arm. The follower's stale delegation keeps
    # it out of a new group. Per-conversation recovery can still erase the row.
    world.arm('one')
    generation = _dispatch(world, leader)
    assert scans._claim(world.client, leader, generation) == ('legacy', None)
    assert _run(world, leader, generation) == 'purged'
    row = _row(world, follower)
    assert _run(world, follower, row['generation']) == 'purged'
    assert remaining.get().to_dict()['projection_state'] == 'erased'
    _assert_erased(world, cids)


@pytest.mark.parametrize('boundary', ['checkpoint', 'unit', 'completion'])
def test_new_legacy_rearm_behind_cursor_is_redriven_without_early_completion(monkeypatch, world, boundary):
    """A real fallback traversal passes the new row before its obligation is re-armed."""
    monkeypatch.setenv(scans.SWITCH, 'off')
    leader = world.arm('one')
    _seed(world, ['one'])
    generation = _dispatch(world, leader)
    rearmed = []
    original_finish = jobs.finish_run

    def rearm():
        world.arm('one')
        remaining = world.client.collection(f'{purge.NAMESPACES[0]}_results').document('behind-cursor')
        remaining.set({'owner_key': world.key, 'conversation_id': 'one', 'segment_id': 'behind-cursor'})
        rearmed.append(remaining)

    def shadow(namespace, uid):
        if namespace == purge.NAMESPACES[0] and not rearmed and boundary == 'checkpoint':
            rearm()
        return 0

    def finish(*args, **kwargs):
        if args[3] == 'completed' and not rearmed and boundary == 'completion':
            rearm()  # after every traversal checkpoint, immediately before completion's transaction
        return original_finish(*args, **kwargs)

    original_unit = jobs.RunProgress.unit

    @contextmanager
    def unit(self):
        changed = boundary == 'unit' and not rearmed and self.position.get('ns', 0) >= 1
        if changed:
            rearm()  # outside the previous unit, just before the next unit transaction
        with original_unit(self) as authority:
            assert not changed, 're-armed run entered destructive work'
            yield authority

    monkeypatch.setattr(jobs.RunProgress, 'unit', unit)
    monkeypatch.setattr(purge, 'purge_jobstore_owner', shadow)
    monkeypatch.setattr(jobs, 'finish_run', finish)
    assert _run(world, leader, generation) == 'superseded'
    row = _row(world, leader)
    assert row['last_outcome'] == 'rearmed' and row['progress'] == {}
    assert row['lease_until'] is None and row['run_token'] is None
    assert rearmed[0].get().to_dict()['conversation_id'] == 'one'
    next_generation = _dispatch(world, leader)
    assert next_generation > generation
    assert _run(world, leader, next_generation) == 'purged'
    assert not _row(world, leader)
    assert rearmed[0].get().to_dict()['projection_state'] == 'erased'
    _assert_erased(world, ['one'])


@pytest.mark.parametrize('consumer', ['direct', 'accepted-old', 'old', 'coalesced'])
def test_go_notice_survives_mixed_consumers_and_lost_ack(monkeypatch, world, old, consumer):
    from database import batch_go_privacy, conversation_tombstones, go_conversation_purge

    cid = 'go-published'
    ref = world.client.document(f'users/{world.uid}/conversations/{cid}')
    ref.set({go_conversation_purge.GO_SESSION_BINDING: 'synthetic-session'})
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://fixture.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'fixture')
    accepted = set()
    deliveries = []

    def send(_target, payload, *, read_timeout):
        identity = (payload['uid'], payload['conversation_id'])
        deliveries.append(identity)
        accepted.add(identity)
        if len(deliveries) == 1:
            raise TimeoutError('response lost after workerd committed')

    monkeypatch.setattr(batch_go_privacy, '_send', send)
    if consumer == 'direct':
        go_conversation_purge.delete_document(world.client, ref, world.uid, cid)
        assert not ref.get().exists
    elif consumer == 'accepted-old':
        conversation_tombstones.accept_deletion(uid=world.uid, conversation_id=cid, firestore_client=world.client)
        obligation = jobs.erasure_job_ref(world.client, world.uid, cid)
        generation, _ = jobs.claim_dispatch(
            obligation.id, collection=jobs.ERASURE_COLLECTION, firestore_client=world.client
        )
        assert (
            old.jobs.run_erasure_job(
                obligation.id, generation, erase=lambda *_: ref.delete(), firestore_client=world.client
            )
            == 'erased'
        )
    else:
        with conversation_tombstones.defer_batch_purges(world.uid):
            conversation_tombstones.record_deletion(world.uid, cid, expected_exists=True)
        job = jobs.job_id(world.uid, cid)
        if consumer == 'old':
            [(dispatched, generation)] = _redrive(monkeypatch, old, world)
            assert dispatched == job
            assert _old_run(old, world, job, generation) == 'purged'
        else:
            sibling = world.arm('sibling')
            assert _run(world, job, _dispatch(world, job)) == 'purged'
            assert _row(world, sibling) is None

    [notice] = [row for row in world.client.collection(jobs.COLLECTION).stream() if 'go_notice_due_at' in row.to_dict()]
    assert not {'uid', 'due_at', 'post_window_due_at'} & notice.to_dict().keys()
    assert go_conversation_purge.reconcile() == 0
    assert notice.reference.get().exists
    notice.reference.update({'go_notice_due_at': jobs._now()})
    assert go_conversation_purge.reconcile() == 1
    assert go_conversation_purge.reconcile() == 0
    assert deliveries == [(world.uid, cid)] * 2
    assert accepted == {(world.uid, cid)}


def test_go_merge_redirect_owes_no_notice_until_its_survivor_is_deleted(world):
    from database import conversation_tombstones, go_conversation_purge

    rows = world.client.collection(f'users/{world.uid}/conversations')
    source, survivor = rows.document('source'), rows.document('survivor')
    source.set({go_conversation_purge.GO_SESSION_BINDING: 'synthetic-session', 'transcript_segments': ['words']})
    survivor.set({'status': 'completed'})

    def notices():
        jobs_ref = world.client.collection(jobs.COLLECTION).stream()
        return [row.get('conversation_id') for row in jobs_ref if 'go_notice_due_at' in row.to_dict()]

    go_conversation_purge.delete_document(world.client, source, world.uid, 'source', 'survivor')
    assert notices() == []
    redirect = source.get().to_dict()
    redirect.pop('home_source_version', None)  # the commit hook stamps every conversation write
    assert redirect == {
        'id': 'source',
        'deleted': True,
        'discarded': True,
        'sync_merged_into': 'survivor',
        'sync_content_revision': 1,
        go_conversation_purge.GO_SESSION_BINDING: 'synthetic-session',
    }
    merged = survivor.get().to_dict()
    merged.pop('home_source_version', None)
    assert merged == {'status': 'completed', 'sync_merged_from': ['source']}

    conversation_tombstones.accept_deletion(uid=world.uid, conversation_id='survivor', firestore_client=world.client)
    for donor in survivor.get().get('sync_merged_from'):
        go_conversation_purge.delete_document(world.client, rows.document(donor), world.uid, donor)
    assert notices() == ['source']
    assert not source.get().exists


@pytest.mark.parametrize('path', ['accepted', 'deferred', 'direct', 'merge'])
def test_every_deletion_by_the_owner_owes_a_go_notice(monkeypatch, world, path):
    """Go names the live recording it holds audio for only in its own ledger, so the row has no binding."""
    from database import conversation_tombstones

    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://fixture.invalid')
    ref = world.client.document(f'users/{world.uid}/conversations/live')
    ref.set({'status': 'completed'})
    for _ in range(2):  # a retried delete owes it once
        if path == 'accepted':
            conversation_tombstones.accept_deletion(
                uid=world.uid, conversation_id='live', firestore_client=world.client
            )
        elif path == 'deferred':
            with conversation_tombstones.defer_batch_purges(world.uid):
                conversation_tombstones.record_deletion(world.uid, 'live', expected_exists=True)
        else:
            conversation_tombstones.record_deletion(
                world.uid, 'live', merged_into='merged' if path == 'merge' else None
            )
    owed = [
        row.get('conversation_id')
        for row in world.client.collection(jobs.COLLECTION).stream()
        if 'go_notice_due_at' in row.to_dict()
    ]
    assert owed == ([] if path == 'merge' else ['live'])
    marker = world.client.document(f'users/{world.uid}/deleted_conversations/live')
    # Only a merge says where the words went.
    assert marker.get().to_dict().get('sync_merged_into') == ('merged' if path == 'merge' else None)


def test_a_merge_marker_never_replaces_a_deletion_and_goes_with_the_account(monkeypatch, world):
    from database import batch_pipeline_purge, conversation_tombstones, user_data_deletion
    from database.users import delete_collection_recursive
    from utils.conversations import merge_conversations_job

    monkeypatch.delenv('GO_BATCH_WORKERD_URL', raising=False)
    markers = world.client.collection(f'users/{world.uid}/deleted_conversations')
    for cid in ('deleted', 'merged'):
        world.client.document(f'users/{world.uid}/conversations/{cid}').set({'status': 'completed'})
    conversation_tombstones.record_deletion(world.uid, 'deleted')
    for cid in ('deleted', 'merged'):
        conversation_tombstones.record_deletion(world.uid, cid, merged_into='target')
    stored = {doc.id: doc.to_dict().get('sync_merged_into') for doc in markers.stream()}
    assert stored == {'deleted': None, 'merged': 'target'}
    # A resumed merge deletes the remaining sources only if the owner deleted the card, not if a merge took it.
    assert merge_conversations_job._owner_deleted(world.uid, 'deleted')
    assert not merge_conversations_job._owner_deleted(world.uid, 'merged')

    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda _uid: None)  # its own emulator proofs
    for name in ('purge_plugin_user_state', 'delete_generic_cache', 'invalidate_public_approved_apps_cache'):
        monkeypatch.setattr(user_data_deletion, name, lambda *_a: None)
    user_data_deletion.purge_user_subtree(world.uid, world.client, delete_collection_recursive)
    assert not list(markers.stream())


def test_meeting_pictures_follow_a_merges_deletion_marker(monkeypatch, world):
    from database import conversation_tombstones
    from utils.screen_frames import merge

    monkeypatch.delenv('GO_BATCH_WORKERD_URL', raising=False)
    user = world.client.collection('users').document(world.uid)
    for cid in ('source', 'target', 'last', 'removed'):
        user.collection('conversations').document(cid).set({'status': 'completed'})
    conversation_tombstones.record_deletion(world.uid, 'source', merged_into='target')
    conversation_tombstones.record_deletion(world.uid, 'removed')
    marker = user.collection('deleted_conversations').document('source').get().to_dict()
    assert conversation_tombstones.marked_by_merge(world.uid, 'source')
    assert 'merged_into' not in marker
    assert merge._living_end(world.uid, 'source') == ('target', False)
    conversation_tombstones.record_deletion(world.uid, 'target', merged_into='last')
    assert merge._living_end(world.uid, 'source', 'removed') == ('last', False)
    # Same ID in a different account is not evidence of an owner deletion.
    world.client.document('users/other/deleted_conversations/last').set({'conversation_id': 'last'})
    assert merge._living_end(world.uid, 'source') == ('last', False)
    conversation_tombstones.record_deletion(world.uid, 'last')
    assert merge._living_end(world.uid, 'source') == (None, True)
    assert not conversation_tombstones.marked_by_merge(world.uid, 'removed')
    assert merge._living_end(world.uid, 'removed') == (None, True)
