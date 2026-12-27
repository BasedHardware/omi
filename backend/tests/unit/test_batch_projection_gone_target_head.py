"""#28140: a chain head whose output target is gone stops holding every later result of its owner.

Real ProjectionStore, ProjectionSession, privacy guard, source-reuse alias and owner walk over
StrictFirestore. Only the content planner is replaced in the walk test.
"""

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import Mock

from google.api_core.exceptions import NotFound, ServiceUnavailable
import pytest
import yaml

from scripts.check_prometheus_gmp_keep import effective_rules
from config.policy import ProjectionPolicy
from database import batch_pipeline_source_reuse as reuse
from database.batch_pipeline_privacy import PRIVACY_COLLECTION, BatchPrivacyBlocked, privacy_owner_key
from database.batch_pipeline_projection_release import ProjectionReleaseStore
from database.batch_pipeline_projection import ProjectionBlocked, ProjectionStore
from database.batch_pipeline_projection_protocol import DeletedTargetRefused
from database.batch_pipeline_source_projection import project_alias
from database.batch_pipeline_source_reuse import CanonicalSourceUnavailable
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_source_reuse import (
    COPY,
    KEY,
    NOW,
    SOURCE,
    UID,
    patch_document,
    prepare_copy,
    setup_store,
)
from utils.batch_pipeline import projection_park, source_reuse
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.projection import Projector
from utils.batch_pipeline.projection_disposition import settle_deleted
from utils.batch_pipeline.projection_park import PARK_AGE_SECONDS, PARK_REASON_FIELD, PARKED, park_head
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.capture import chunk_identity

SWITCH = 'BATCH_PIPELINE_PROJECTION_GONE_TARGET_HEAD_ENABLED'
POLICY = ProjectionPolicy()
GONE = 'gone-conversation'
COMMITTED = 1000.0
BACKEND = Path(__file__).resolve().parents[2]
LOG = 'event=batch_projection action=head_park outcome=quarantine_held reason={} age_hours=24'


@pytest.fixture(autouse=True)
def local(monkeypatch):
    from database import batch_pipeline_store

    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-source-secret')
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    monkeypatch.delenv('BATCH_SOURCE_REUSE_ENABLED', raising=False)
    monkeypatch.delenv(SWITCH, raising=False)
    monkeypatch.setattr(batch_pipeline_store, 'service_frontier', lambda *args, **kwargs: 0.0)


def parked(reason):
    return PARKED.labels(reason)._value.get()


def conversations(client, uid):
    """Every conversation and deletion tombstone of the user: what a park must never write."""
    return {
        path: row
        for path, row in client.rows.items()
        if path[:2] == ('users', uid) and len(path) > 2 and path[2] in {'conversations', 'deleted_conversations'}
    }


# Shape (a): a racer (own computed result) behind a canonical source result.


def racer(*, own='no_recoverable_speech', canonical='no_recoverable_speech', canonical_state='ready', receipt=None):
    store, original = setup_store(outcome='success' if canonical == 'no_recoverable_speech' else canonical)
    source = store.ref('results', SOURCE).get().to_dict()
    result = {**source['result'], 'outcome': canonical}
    receipt = {**source['projection'], 'state': canonical_state, **(receipt or {})}
    if canonical == 'no_recoverable_speech':
        # An empty canonical never had an output conversation.
        receipt.update(conversation_id=None, created=False, speech_seconds=0.0)
        patch_document(store, store.ref(reuse.TABLE, reuse.receipt_id(KEY)), {'source_conversation_ids': ['input']})
    patch_document(store, store.ref('jobs', SOURCE), {'result': result})
    patch_document(store, store.ref('results', SOURCE), {'result': result, 'projection': receipt})
    if canonical_state != 'ready':
        patch_document(store, store.ref('results', SOURCE), {'projection_state': canonical_state})
    copy, binding = prepare_copy(store, original, accepted=False)
    own_result = {'segment_id': COPY, 'result_uri': 'gs://synthetic/copy-result#1', 'outcome': own}
    patch_document(
        store, store.ref('jobs', COPY), {'result': own_result, 'policy_parts': {'projection': POLICY.to_dict()}}
    )
    patch_document(store, store.ref('results', COPY), {'result': own_result})
    return store, copy, binding


def read(store, sid):
    return store.ref('jobs', sid).get().to_dict(), store.ref('results', sid).get().to_dict()


def refusal(store, copy, binding, now):
    return refusal_with(store, copy, binding, now)


def refusal_with(store, copy, binding, now, **kwargs):
    with pytest.raises(CanonicalSourceUnavailable, match='canonical source result not ready') as raised:
        project_alias(store, copy, binding, now, policy=POLICY, **kwargs)
    return raised.value


@pytest.mark.parametrize('own', ['no_recoverable_speech', 'silence'])
def test_empty_racer_aliases_terminal_empty_canonical_without_text(own):
    store, copy, binding = racer(own=own)
    before = conversations(store.client, UID)
    aliases = source_reuse.EVENTS.labels('empty_alias')._value.get()
    assert project_alias(store, copy, binding, NOW, policy=POLICY)
    receipt = store.ref('results', COPY).get().to_dict()['projection']
    assert receipt['state'] == 'ready' and receipt['disposition'] == 'source_alias'
    assert receipt['source_segment_id'] == SOURCE
    assert receipt['conversation_id'] is None and receipt['size_rollover_outputs'] == []
    assert receipt['speech_seconds'] == 0 and not receipt['enrichment_required']
    assert conversations(store.client, UID) == before
    assert store.projection_watermark(owner_key(UID)) == COPY
    assert store.ref(reuse.TABLE, reuse.receipt_id(KEY)).get().to_dict()['segment_id'] == SOURCE
    assert source_reuse.EVENTS.labels('empty_alias')._value.get() == aliases + 1


@pytest.mark.parametrize('case', ['racer_has_text', 'switch_off'])
def test_racer_keeps_waiting_when_aliasing_would_drop_its_text_or_switch_is_off(case, monkeypatch):
    store, copy, binding = racer(own='success' if case == 'racer_has_text' else 'no_recoverable_speech')
    if case == 'switch_off':
        monkeypatch.setenv(SWITCH, 'false')
    refusal(store, copy, binding, NOW)
    assert 'projection' not in store.ref('results', COPY).get().to_dict()


def settled_unaliasable():
    # A settled canonical that current() refuses for good (prod: superseded canonicals).
    return racer(own='success', canonical='success', receipt={'disposition': 'superseded'})


def test_racer_behind_settled_unaliasable_canonical_parks_once_after_the_bound(caplog):
    store, copy, binding = settled_unaliasable()
    error = refusal(store, copy, binding, NOW)
    job, entry = read(store, COPY)
    rows = deepcopy(store.client.rows)
    before = conversations(store.client, UID)
    counter = parked('canonical_source_unavailable')
    assert not park_head(store, COPY, job, entry, binding, error, NOW + PARK_AGE_SECONDS - 1)
    assert store.client.rows == rows
    with caplog.at_level(logging.WARNING, logger=projection_park.__name__):
        assert park_head(store, COPY, job, entry, binding, error, NOW + PARK_AGE_SECONDS)
    held = store.ref('results', COPY).get().to_dict()
    assert held['projection_state'] == 'quarantine_held'
    assert held['projection']['state'] == 'quarantined' and held['projection']['conversation_id'] is None
    assert held[PARK_REASON_FIELD] == 'canonical_source_unavailable'
    assert held['result'] == entry['result']
    job_after = store.ref('jobs', COPY).get().to_dict()
    assert job_after['recovery_state'] == 'held'
    assert job_after['audio_uri'] == job['audio_uri'] and job_after['result'] == job['result']
    assert store.projection_watermark(owner_key(UID)) == COPY
    # The hold never claims the canonical's source range or touches any conversation.
    assert store.ref(reuse.TABLE, reuse.receipt_id(KEY)).get().to_dict()['segment_id'] == SOURCE
    assert conversations(store.client, UID) == before
    assert parked('canonical_source_unavailable') == counter + 1
    assert [r.getMessage() for r in caplog.records if 'action=head_park' in r.getMessage()] == [
        LOG.format('canonical_source_unavailable')
    ]
    # Idempotent: a repeat run is a replay, with no second hold, watermark move or count.
    settled = deepcopy(store.client.rows)
    job, entry = read(store, COPY)
    assert not park_head(store, COPY, job, entry, binding, error, NOW + PARK_AGE_SECONDS + 60)
    assert store.client.rows == settled
    assert parked('canonical_source_unavailable') == counter + 1


def test_racer_whose_canonical_becomes_aliasable_is_not_parked():
    store, copy, binding = racer(own='success', canonical='success', canonical_state='pending')
    error = refusal(store, copy, binding, NOW)
    later = NOW + PARK_AGE_SECONDS
    # The canonical settled after the refusal: the in-transaction recheck finds it aliasable.
    source = store.ref('results', SOURCE).get().to_dict()
    patch_document(
        store,
        store.ref('results', SOURCE),
        {'projection_state': 'completed', 'projection': {**source['projection'], 'state': 'ready'}},
    )
    expires = datetime.fromtimestamp(later, timezone.utc) + timedelta(days=1)
    patch_document(store, store.ref(reuse.TABLE, reuse.receipt_id(KEY)), {'expires_at': expires})
    job, entry = read(store, COPY)
    rows = deepcopy(store.client.rows)
    counter = parked('canonical_source_unavailable')
    assert not park_head(store, COPY, job, entry, binding, error, later)
    assert store.client.rows == rows
    assert parked('canonical_source_unavailable') == counter
    assert project_alias(store, copy, binding, later, policy=POLICY)
    assert store.ref('results', COPY).get().to_dict()['projection']['disposition'] == 'source_alias'


@pytest.mark.parametrize('flight', ['projection_pending', 'upload_incomplete', 'job_running'])
def test_racer_behind_in_flight_canonical_is_never_parked(flight):
    # Review of #28383: an old racer refused while its canonical was still finishing parked at once.
    store, copy, binding = racer(own='success', canonical='success')
    if flight == 'projection_pending':
        patch_document(store, store.ref('results', SOURCE), {'projection_state': 'pending', 'projection': {}})
    elif flight == 'upload_incomplete':
        patch_document(store, store.ref(reuse.TABLE, reuse.receipt_id(KEY)), {'complete': False})
    elif flight == 'job_running':
        patch_document(store, store.ref('jobs', SOURCE), {'state': 'result_ready'})
    later = NOW + PARK_AGE_SECONDS
    expires = datetime.fromtimestamp(later, timezone.utc) + timedelta(days=1)
    patch_document(store, store.ref(reuse.TABLE, reuse.receipt_id(KEY)), {'expires_at': expires})
    error = refusal(store, copy, binding, later)
    job, entry = read(store, COPY)
    rows = deepcopy(store.client.rows)
    counter = parked('canonical_source_unavailable')
    assert not park_head(store, COPY, job, entry, binding, error, later)
    assert store.client.rows == rows
    assert parked('canonical_source_unavailable') == counter
    # The canonical finishes: the racer still aliases it on its ordinary path.
    source = store.ref('results', SOURCE).get().to_dict()
    patch_document(
        store,
        store.ref('results', SOURCE),
        {'projection_state': 'completed', 'projection': {**source['projection'], 'state': 'ready'}},
    )
    patch_document(store, store.ref(reuse.TABLE, reuse.receipt_id(KEY)), {'complete': True})
    patch_document(store, store.ref('jobs', SOURCE), {'state': 'committed'})
    assert project_alias(store, copy, binding, later + 1, policy=POLICY)
    assert store.ref('results', COPY).get().to_dict()['projection']['disposition'] == 'source_alias'


def test_empty_racer_without_terminal_evidence_never_aliases_an_empty_canonical():
    store, copy, binding = racer()
    error = refusal_with(store, copy, binding, NOW, empty_evidence=False)
    assert error.empty_evidence is False
    assert 'projection' not in store.ref('results', COPY).get().to_dict()


@pytest.mark.parametrize(
    ('version', 'payload', 'expected_load'),
    [
        (None, None, False),
        (1, {'audio_seconds': 99.0}, True),
        (1, {'audio_seconds': float('nan')}, True),
        (1, ['not', 'a', 'payload'], True),
        (1, {'audio_seconds': 4.0, 'outcome': 'no_recoverable_speech'}, True),
    ],
)
def test_empty_evidence_refuses_payloads_projection_would_refuse(version, payload, expected_load):
    item = SimpleNamespace(duration_seconds=4.0)
    entry = {'result': {'outcome': 'no_recoverable_speech'}, **({'recovery_version': version} if version else {})}
    loads = []

    def load():
        loads.append(1)
        return payload

    assert projection_park.empty_evidence(load, item, entry) is False
    assert bool(loads) == expected_load


def test_empty_evidence_accepts_the_recovery_payload_projection_accepts(monkeypatch):
    monkeypatch.setattr(projection_park, 'result_outcome', lambda payload: 'no_recoverable_speech')
    item = SimpleNamespace(duration_seconds=4.0)
    entry = {'result': {'outcome': 'no_recoverable_speech'}, 'recovery_version': 1}
    assert projection_park.empty_evidence(lambda: {'audio_seconds': 4.05}, item, entry)


def unreadable():
    raise NotFound('result artifact cleaned up')


def racer_alias(store, copy, binding, now, load=unreadable):
    job, entry = read(store, COPY)
    return projection_park.project_racer_alias(
        store, copy, binding, now, policy=POLICY, job=job, entry=entry, load_payload=load
    )


def test_racer_alias_reads_no_payload_for_a_text_canonical_or_a_replay():
    # Re-review of #28383: the evidence read must not run before an alias that never needed it.
    store, copy, binding = racer(own='no_recoverable_speech', canonical='success')
    patch_document(store, store.ref('results', COPY), {'recovery_version': 1})
    assert racer_alias(store, copy, binding, NOW)
    assert store.ref('results', COPY).get().to_dict()['projection']['disposition'] == 'source_alias'
    assert racer_alias(store, copy, binding, NOW + 1)  # replay


@pytest.mark.parametrize('own', ['no_recoverable_speech', 'silence'])
def test_racer_alias_onto_an_empty_canonical_needs_evidence_only_for_no_recoverable_speech(own, monkeypatch):
    store, copy, binding = racer(own=own)
    patch_document(store, store.ref('results', COPY), {'recovery_version': 1})
    if own == 'no_recoverable_speech':
        with pytest.raises(CanonicalSourceUnavailable) as raised:
            racer_alias(store, copy, binding, NOW, load=lambda: {'audio_seconds': 99.0})
        assert raised.value.empty_evidence is False
        monkeypatch.setattr(projection_park, 'result_outcome', lambda payload: 'no_recoverable_speech')
        assert racer_alias(store, copy, binding, NOW, load=lambda: {'audio_seconds': copy.duration_seconds})
    else:
        assert racer_alias(store, copy, binding, NOW)
    assert store.ref('results', COPY).get().to_dict()['projection']['disposition'] == 'source_alias'


def test_unreadable_racer_payload_is_no_evidence_and_records_one_wait():
    # Third review of #28383: a missing or corrupt result must not escape the alias path, and the
    # two-pass alias must record the wait once.
    store, copy, binding = racer()
    patch_document(store, store.ref('results', COPY), {'recovery_version': 1})
    waits = source_reuse.EVENTS.labels('alias_wait')._value.get()
    with pytest.raises(CanonicalSourceUnavailable) as raised:
        racer_alias(store, copy, binding, NOW)
    assert raised.value.empty_evidence is False
    assert source_reuse.EVENTS.labels('alias_wait')._value.get() == waits + 1


def test_transient_evidence_read_keeps_the_wait_and_never_parks():
    # Final review of #28383: a storage hiccup on a settled empty canonical must not park a healthy racer.
    store, copy, binding = racer()
    patch_document(store, store.ref('results', COPY), {'recovery_version': 1})
    waits = source_reuse.EVENTS.labels('alias_wait')._value.get()

    def hiccup():
        raise ServiceUnavailable('storage busy')

    with pytest.raises(CanonicalSourceUnavailable) as raised:
        racer_alias(store, copy, binding, NOW, load=hiccup)
    assert raised.value.empty_evidence is None
    assert source_reuse.EVENTS.labels('alias_wait')._value.get() == waits + 1
    job, entry = read(store, COPY)
    rows = deepcopy(store.client.rows)
    assert not park_head(store, COPY, job, entry, binding, raised.value, NOW + PARK_AGE_SECONDS)
    assert store.client.rows == rows


def test_racer_alias_that_succeeds_on_the_second_pass_records_no_wait(monkeypatch):
    store, copy, binding = racer()
    patch_document(store, store.ref('results', COPY), {'recovery_version': 1})
    monkeypatch.setattr(projection_park, 'result_outcome', lambda payload: 'no_recoverable_speech')
    waits = source_reuse.EVENTS.labels('alias_wait')._value.get()
    assert racer_alias(store, copy, binding, NOW, load=lambda: {'audio_seconds': copy.duration_seconds})
    assert source_reuse.EVENTS.labels('alias_wait')._value.get() == waits


@pytest.mark.parametrize('case', ['privacy_hold', 'unsettled_ledger'])
def test_racer_behind_a_canonical_that_can_still_resume_is_never_parked(case, monkeypatch):
    store, copy, binding = settled_unaliasable()
    if case == 'privacy_hold':
        patch_document(store, store.ref('results', SOURCE), {'projection_privacy_refusal': {'version': 1}})
    else:
        monkeypatch.setenv('BATCH_SOURCE_RACER_UNSETTLED_LEDGER_ENABLED', 'false')
        content = store.ref('jobs', SOURCE).get().to_dict()['projection_binding']['content_id']
        ledger = sync_content_ledger_ref(store.client, UID, content)
        store.client.rows[ledger.path]['status'] = 'processing'
    error = refusal(store, copy, binding, NOW)
    job, entry = read(store, COPY)
    rows = deepcopy(store.client.rows)
    assert not park_head(store, COPY, job, entry, binding, error, NOW + PARK_AGE_SECONDS)
    assert store.client.rows == rows


# Shape (b): an own-source row whose planned output (or donor) is a deleted conversation.


@pytest.fixture
def lane():
    client = StrictFirestore()
    store = ProjectionStore(SimpleNamespace(client=client, namespace='gone_target'))
    store.run = lambda operation, **kwargs: operation(client.transaction())
    binding = ProjectionBinding('synthetic-owner', 'job', 'content', ('head',))
    user = client.collection('users').document(binding.owner_id)
    user.create({'data_protection_level': 'standard'})
    source = chunk_identity(binding.owner_id, binding.source, binding.client_device_id, binding.is_locked, COMMITTED)
    # The row's own input is live; only its planned output is gone.
    user.collection('conversations').document(source).create({'deleted': False})
    result = {'outcome': 'success', 'result_uri': 'gs://synthetic/result'}
    job = {
        'segment_id': 'head',
        'owner_id': binding.owner_id,
        'capture_at': COMMITTED,
        'audio_uri': 'gs://synthetic/audio',
        'duration_seconds': 4,
        'privacy_generation': 0,
        'state': 'committed',
        'projection_binding': asdict(binding),
        'result': result,
        'policy_parts': {'projection': POLICY.to_dict()},
    }
    store.ref('jobs', 'head').create(job)
    store.ref('results', 'head').create(
        {
            'protocol_version': 1,
            'segment_id': 'head',
            'owner_key': owner_key(binding.owner_id),
            'capture_at': COMMITTED,
            'committed_at': COMMITTED,
            'previous_segment_id': None,
            'projection_state': 'pending',
            'result': result,
        }
    )
    store.ref('owners', owner_key(binding.owner_id)).create({'projection_watermark': None})
    ledger = sync_content_ledger_ref(client, binding.owner_id, binding.content_id)
    ledger.create(
        {
            'dispatch_protocol': 'batch_v1',
            'status': 'processing',
            'job_id': binding.job_id,
            'batch_pipeline': {'protocol_version': 1, 'namespace': store.store.namespace, 'segment_ids': ['head']},
        }
    )
    return SimpleNamespace(client=client, store=store, binding=binding, user=user, source=source, ledger=ledger)


def gone(f, case):
    if case == 'tombstone':
        # The user deleted it: the purge left a tombstone and no row.
        f.user.collection('deleted_conversations').document(GONE).create({})
    elif case == 'deleted_row':
        f.user.collection('conversations').document(GONE).create({'deleted': True})


def deleted_refusal(f, now):
    """The real refusal: the planned output's privacy refusal, then the no-text settlement attempt."""
    session = f.store.session('head', f.binding, now, policy=POLICY)
    with pytest.raises(DeletedTargetRefused, match='requires a source deletion tombstone') as raised:
        try:
            session.validate_plan(f.client.transaction(), {'id': GONE})
        except BatchPrivacyBlocked as error:
            settle_deleted(session, error)
    return raised.value


def head(f):
    job = f.store.ref('jobs', 'head').get().to_dict()
    return job, f.store.ref('results', 'head').get().to_dict()


@pytest.mark.parametrize('case', ['tombstone', 'deleted_row'])
def test_refusal_names_the_deleted_output_and_writes_nothing(lane, case):
    gone(lane, case)
    before = deepcopy(lane.client.rows)
    error = deleted_refusal(lane, COMMITTED + 1)
    assert isinstance(error, ProjectionBlocked) and error.conversation_id == GONE
    assert projection_park.park_reason(error) == 'deleted_target'
    assert lane.client.rows == before


@pytest.mark.parametrize('case', ['tombstone', 'deleted_row'])
def test_deleted_target_head_parks_after_bound_without_creating_or_restoring(lane, case, caplog):
    f = lane
    gone(f, case)
    error = deleted_refusal(f, COMMITTED + 1)
    job, entry = head(f)
    counter = parked('deleted_target')
    rows = deepcopy(f.client.rows)
    before = conversations(f.client, f.binding.owner_id)
    assert not park_head(f.store, 'head', job, entry, f.binding, error, COMMITTED + PARK_AGE_SECONDS - 1)
    assert f.client.rows == rows
    with caplog.at_level(logging.WARNING, logger=projection_park.__name__):
        assert park_head(f.store, 'head', job, entry, f.binding, error, COMMITTED + PARK_AGE_SECONDS)
    held = f.store.ref('results', 'head').get().to_dict()
    assert held['projection_state'] == 'quarantine_held'
    assert held['projection']['state'] == 'quarantined' and held['projection']['conversation_id'] is None
    assert held[PARK_REASON_FIELD] == 'deleted_target' and held['result'] == entry['result']
    assert f.store.ref('jobs', 'head').get().to_dict()['recovery_state'] == 'held'
    assert f.store.ref('jobs', 'head').get().to_dict()['audio_uri'] == job['audio_uri']
    assert f.store.projection_watermark(owner_key(f.binding.owner_id)) == 'head'
    # The fixture stores the ArrayUnion transform as written.
    assert list(f.ledger.get().to_dict()['quarantined_segment_ids'].values) == ['head']
    # Nothing under the user changed: no conversation created, the deleted one not restored.
    assert conversations(f.client, f.binding.owner_id) == before
    assert parked('deleted_target') == counter + 1
    assert [r.getMessage() for r in caplog.records if 'action=head_park' in r.getMessage()] == [
        LOG.format('deleted_target')
    ]
    settled = deepcopy(f.client.rows)
    job, entry = head(f)
    assert not park_head(f.store, 'head', job, entry, f.binding, error, COMMITTED + PARK_AGE_SECONDS + 60)
    assert f.client.rows == settled
    assert parked('deleted_target') == counter + 1


@pytest.mark.parametrize('case', ['live', 'missing', 'redirected'])
def test_target_that_is_not_deleted_at_park_time_is_never_parked(lane, case):
    f = lane
    gone(f, 'deleted_row')
    error = deleted_refusal(f, COMMITTED + 1)
    target = f.user.collection('conversations').document(GONE)
    if case == 'live':
        f.client.rows[target.path]['deleted'] = False
    elif case == 'missing':
        # A record that is briefly absent, with no tombstone, is not a user deletion.
        f.client.rows.pop(target.path)
    else:
        f.client.rows[target.path]['sync_merged_into'] = 'survivor'
        f.user.collection('conversations').document('survivor').create({'deleted': False})
    job, entry = head(f)
    rows = deepcopy(f.client.rows)
    assert not park_head(f.store, 'head', job, entry, f.binding, error, COMMITTED + PARK_AGE_SECONDS)
    assert f.client.rows == rows


def test_kill_switch_off_keeps_both_heads_waiting(lane, monkeypatch):
    f = lane
    gone(f, 'tombstone')
    error = deleted_refusal(f, COMMITTED + 1)
    monkeypatch.setenv(SWITCH, 'false')
    job, entry = head(f)
    rows = deepcopy(f.client.rows)
    assert not park_head(f.store, 'head', job, entry, f.binding, error, COMMITTED + 10 * PARK_AGE_SECONDS)
    assert f.client.rows == rows
    store, copy, binding = settled_unaliasable()
    canonical = refusal(store, copy, binding, NOW)
    job, entry = read(store, COPY)
    rows = deepcopy(store.client.rows)
    assert not park_head(store, COPY, job, entry, binding, canonical, NOW + 10 * PARK_AGE_SECONDS)
    assert store.client.rows == rows


def test_deleted_target_park_never_claims_the_source_range(lane):
    # Re-review of #28383: a quarantined hold that claimed its source range (complete=False) left
    # every later racer of the same audio waiting on a canonical that never completes.
    f = lane
    gone(f, 'tombstone')
    patch_document(f.store, f.store.ref('jobs', 'head'), {'source_reuse_key': KEY})
    error = deleted_refusal(f, COMMITTED + 1)
    job, entry = head(f)
    assert park_head(f.store, 'head', job, entry, f.binding, error, COMMITTED + PARK_AGE_SECONDS)
    assert not f.store.ref(reuse.TABLE, reuse.receipt_id(KEY)).get().exists


def test_multipart_deleted_target_is_never_parked(lane):
    # One part's deleted output must not hold the other parts' transcripts.
    f = lane
    gone(f, 'tombstone')
    session = f.store.session('head', f.binding, COMMITTED + 1, part_index=0, part_count=2, policy=POLICY)
    with pytest.raises(DeletedTargetRefused) as raised:
        try:
            session.validate_plan(f.client.transaction(), {'id': GONE})
        except BatchPrivacyBlocked as error:
            settle_deleted(session, error)
    assert raised.value.part_count == 2 and raised.value.conversation_id == GONE
    job, entry = head(f)
    rows = deepcopy(f.client.rows)
    assert not park_head(f.store, 'head', job, entry, f.binding, raised.value, COMMITTED + PARK_AGE_SECONDS)
    assert f.client.rows == rows


def test_other_blocks_and_redriven_rows_are_never_parked(lane):
    f = lane
    gone(f, 'tombstone')
    job, entry = head(f)
    now = COMMITTED + PARK_AGE_SECONDS
    assert not park_head(f.store, 'head', job, entry, f.binding, ProjectionBlocked('other'), now)
    error = deleted_refusal(f, COMMITTED + 1)
    assert not park_head(f.store, 'head', job, {**entry, 'projection_redriven_at': now}, f.binding, error, now)
    assert not park_head(f.store, 'head', {**job, 'shadow': True}, entry, f.binding, error, now)
    assert f.store.ref('results', 'head').get().to_dict()['projection_state'] == 'pending'


# The owner walk: the parked head no longer holds the rows behind it.


@pytest.fixture
def chain(lane):
    return build_chain(lane)


def build_chain(f, plan=None):
    gone(f, 'tombstone')
    plan = plan or {'id': GONE}
    policy = ProjectionPolicy(async_projection=True)
    bindings = {'head': f.binding}
    for sid, previous in (('next', 'head'), ('tail', 'next')):
        binding = ProjectionBinding(f.binding.owner_id, f'job-{sid}', f'content-{sid}', (sid,))
        bindings[sid] = binding
        job = {**f.store.ref('jobs', 'head').get().to_dict(), 'segment_id': sid, 'projection_binding': asdict(binding)}
        f.store.ref('jobs', sid).create(job)
        f.store.ref('results', sid).create(
            {**f.store.ref('results', 'head').get().to_dict(), 'segment_id': sid, 'previous_segment_id': previous}
        )
        sync_content_ledger_ref(f.client, f.binding.owner_id, binding.content_id).create(
            {
                'dispatch_protocol': 'batch_v1',
                'status': 'processing',
                'job_id': binding.job_id,
                'batch_pipeline': {'protocol_version': 1, 'namespace': f.store.store.namespace, 'segment_ids': [sid]},
            }
        )
    for sid in bindings:
        patch_document(f.store, f.store.ref('jobs', sid), {'policy_parts': {'projection': policy.to_dict()}})
    rows = lambda: {sid: f.store.ref('results', sid).get().to_dict() for sid in bindings}  # noqa: E731
    f.store.read = lambda sid: (*read(f.store, sid), bindings[sid])
    f.store.store.projection_successor = lambda key, previous: next(
        (sid for sid, row in rows().items() if row['previous_segment_id'] == previous), None
    )
    now = [COMMITTED + 1]
    projector = Projector(f.store.store, Mock(), clock=lambda: now[0])
    projector.store = f.store

    def persist(sid, job, entry, binding, **_):
        # Only planning is replaced: the planner picks the deleted conversation for the head.
        session = f.store.session(sid, binding, now[0], policy=policy)
        if sid != 'head':
            session.persist_empty(superseded=True)
            return
        try:
            transaction = f.client.transaction()
            session.prepare(transaction)
            session.validate_plan(transaction, plan)
        except BatchPrivacyBlocked as error:
            settle_deleted(session, error)

    projector._persist_read = persist
    return SimpleNamespace(**vars(f), projector=projector, now=now)


def walk(f):
    return f.projector._walk_rows(
        f.binding.owner_id,
        recovered=None,
        limit=10,
        budget_seconds=30,
        seed=None,
        drain=False,
        prefetch=None,
        deferred=False,
    )


def test_owner_walk_moves_past_a_gone_target_head_only_after_the_bound(chain):
    f = chain
    before = conversations(f.client, f.binding.owner_id)
    stuck = walk(f)
    assert stuck.advanced == [] and stuck.stop.startswith('blocked_privacy_')
    f.now[0] = COMMITTED + PARK_AGE_SECONDS - 1
    assert walk(f).advanced == []
    f.now[0] = COMMITTED + PARK_AGE_SECONDS
    moved = walk(f)
    assert moved.advanced == ['head', 'next', 'tail'] and moved.stop == 'end'
    assert f.store.projection_watermark(owner_key(f.binding.owner_id)) == 'tail'
    assert f.store.ref('results', 'head').get().to_dict()['projection_state'] == 'quarantine_held'
    assert conversations(f.client, f.binding.owner_id) == before
    # A repeat walk finds nothing left to do.
    rows = deepcopy(f.client.rows)
    assert walk(f).advanced == []
    assert f.client.rows == rows


@pytest.mark.parametrize('service', ['backend_integration', 'backend_sync', 'sync'])
@pytest.mark.parametrize('reason', projection_park.PARK_REASONS)
def test_park_counter_survives_every_cloud_run_scrape_filter(service, reason):
    config = yaml.safe_load((BACKEND / f'deploy/cloud_run_gmp_{service}.yaml').read_text())
    labels = {'__name__': PARKED._name + '_total', 'reason': reason}
    for rule in effective_rules(config['spec']['endpoints'][0]['metricRelabeling']):
        value = ';'.join(labels.get(label, '') for label in rule['sourceLabels'])
        matched = re.fullmatch(rule['regex'], value) is not None
        assert matched if rule['action'] == 'keep' else not matched, f'{service} drops the park counter'


def test_privacy_hold_on_a_released_park_never_rewinds_the_watermark(lane):
    # Review of #28383: park the head (deleted donor), project the rows behind it, release the head
    # into its live target, then change the privacy generation. The hold must not rewind the chain.
    f = lane
    f.binding = replace(f.binding, target_conversation_id='live')
    f.user.collection('conversations').document('live').create({'status': 'completed', 'sync_merged_from': [GONE]})
    patch_document(f.store, f.store.ref('jobs', 'head'), {'projection_binding': asdict(f.binding), 'priority': 1})
    c = build_chain(f, plan={'id': 'live', 'sync_merged_from': [GONE]})
    for index, sid in enumerate(['head', 'next', 'tail'], 1):
        patch_document(c.store, c.store.ref('results', sid), {'log_sequence': index})
    c.now[0] = COMMITTED + PARK_AGE_SECONDS
    watermark = lambda: c.store.projection_watermark(owner_key(c.binding.owner_id))  # noqa: E731
    assert walk(c).advanced == ['head', 'next', 'tail'] and watermark() == 'tail'
    assert ProjectionReleaseStore(c.store).release('head', c.now[0] + 1)
    assert watermark() == 'tail'
    c.client.collection(PRIVACY_COLLECTION).document(privacy_owner_key(c.binding.owner_id)).create({'generation': 1})
    projector = Projector(c.store.store, Mock(), clock=lambda: c.now[0] + 2)
    projector.store = c.store
    projector.apply_outbox_snapshot('head', *c.store.read('head'))
    held = c.store.ref('results', 'head').get().to_dict()
    assert held['projection_privacy_refusal']['reason'] == 'privacy_generation_changed'
    assert watermark() == 'tail'
