"""SCA-3508 (c'): the shared owner privacy certificate (BPP_CERT_MODE off|shadow|on).

Covers the earlier design review (SCA-3508 01a238b2) points 1-4 and the
00:49Z change requests that are code: one Redis-error behaviour (walk live),
no mint or reuse with a missing, malformed, frozen or unreadable epoch,
attempt-local acceptance with the commit budget, and pre-call rechecks.
"""

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import inspect
import json

import fakeredis
from google.api_core import exceptions as google_errors
import pytest

from database import batch_pipeline_privacy as privacy
from database import batch_privacy_cert as cert
from database import batch_privacy_owner_cache as storage
from database.batch_pipeline_quarantine_recovery import RecoveryStore
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.sync.capture import chunk_identity
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument


@pytest.fixture(autouse=True)
def _bpp_shadow_not_expired(monkeypatch):
    """These tests exercise BPP_CERT_MODE=shadow itself, so they must not depend on the wall clock.

    config/shadow_expiry.py turns an expired shadow into off from its registry date
    (BPP_CERT_MODE: 2026-12-11), which turned main red at 00:00Z that day. The expiry
    behaviour keeps its own test (test_bpp_cert.py::test_expired_shadow_is_off).
    """
    from config import refactor_modes

    monkeypatch.setitem(refactor_modes.SHADOW_EXPIRES, 'BPP_CERT_MODE', '2999-01-01')


UID = 'cert-test-owner'
OWNER = privacy.privacy_owner_key(UID)
TOKEN = ('batch_pipeline_privacy', OWNER)
DELETION_MARKER = ('account_deletions', UID)
USER = ('users', UID)
SOURCE = ('users', UID, 'conversations', 'source')
OTHER = ('users', UID, 'conversations', 'other')
TOMBSTONE = ('users', UID, 'deleted_conversations', 'source')
EPOCH = (cert.EPOCH_COLLECTION, cert.EPOCH_DOCUMENT)
T0 = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)


class World:
    def __init__(self, monkeypatch):
        self.db = StrictFirestore(
            {
                USER: {'data_protection_level': 'standard'},
                SOURCE: {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True},
                OTHER: {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True},
                TOKEN: {'memo_token': 'a' * 32, 'memo_schema': 1, 'generation': 7},
                EPOCH: {'value': 'e' * 32, 'seq': 1, 'frozen': False},
            }
        )
        self.db._database_string = 'projects/synthetic/databases/(default)'
        self.reads: list[tuple] = []
        self.now = [T0]  # server clock: every snapshot's read_time
        self.revision = [T0 - timedelta(days=1)]  # token update_time
        self.redis = fakeredis.FakeRedis()
        self.next_id = 0
        world = self
        original = StrictFirestoreDocument.get

        def get(ref, **kwargs):
            if ref.path == EPOCH and world.epoch_error:
                raise google_errors.ServiceUnavailable('synthetic epoch outage')
            world.reads.append(ref.path)
            result = original(ref, **kwargs)
            result.update_time = world.revision[0] if result.exists else None
            result.read_time = world.now[0]
            return result

        self.epoch_error = False
        monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
        monkeypatch.setattr(storage, '_redis', lambda: self.redis)
        monkeypatch.setattr(storage, '_redis_retry_at', 0.0)
        monkeypatch.setattr(privacy, 'ttl_disabled', lambda: False)
        for name in ('_epochs', '_epoch_floors', '_accepted', '_ambiguous', '_inflight', '_exported_epoch'):
            monkeypatch.setattr(cert, name, {})
        monkeypatch.setattr(cert, '_exported_inflight', set())
        # Serving-path tests pin the owner outside the 1 % parallel-walk sample.
        monkeypatch.setattr(cert, 'parallel_sample', lambda _uid: False)
        monkeypatch.setenv('REDIS_DB_HOST', 'synthetic')
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 100}))
        from config import refactor_modes

        # Keep shadow-mode unit tests independent of the wall clock after BPP_CERT_MODE's shadow expiry.
        monkeypatch.setitem(refactor_modes.SHADOW_EXPIRES, 'BPP_CERT_MODE', '2999-01-01')
        monkeypatch.setenv('BPP_CERT_MODE', 'on')

    def transaction(self):
        tx = self.db.transaction()
        self.next_id += 1
        tx._id = b'tx-%d' % self.next_id
        return tx

    def check(self, ids=('source',), site='store_post_intake', tx=None, **kwargs):
        tx = tx or self.transaction()
        return privacy.assert_batch_write_allowed(
            self.db, tx, UID, conversation_ids=list(ids), cert_site=site, **kwargs
        )

    def walked(self):
        return SOURCE in self.reads or OTHER in self.reads

    def certificate(self):
        return storage.read_certificate(self.db, OWNER)


@pytest.fixture
def w(monkeypatch):
    world = World(monkeypatch)
    yield world
    world.redis.close()


def count(counter, *labels):
    return counter.labels(*labels)._value.get()


def test_recovery_uses_covered_post_intake_certificate_without_enrolling_account(w, monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    store = FirestoreStore('batch_pipeline_dev', firestore_client=w.db)
    binding = ProjectionBinding(UID, 'bp_upload', 'content', ('unit',), privacy_generation=7)
    cid = chunk_identity(UID, binding.source, binding.client_device_id, binding.is_locked, 1)
    w.db.rows['batch_pipeline_dev_jobs', 'unit'] = {
        'owner_id': UID,
        'capture_at': 1,
        'privacy_generation': 7,
        'projection_binding': asdict(binding),
    }
    w.db.rows['users', UID, 'sync_content_ledger_dev', 'content'] = {
        'dispatch_protocol': 'batch_v1',
        'status': 'processing',
        'job_id': binding.job_id,
        'batch_pipeline': {'protocol_version': 1, 'namespace': store.namespace, 'segment_ids': ['unit']},
    }
    assert w.check((cid,)) == 7
    w.now[0] += timedelta(seconds=60)  # Too old for intake, still inside the post-intake commit budget.
    w.reads.clear()
    protocol = RecoveryStore(store)
    _, checked = protocol._run(lambda tx: protocol.checked(tx, 'unit'))
    assert checked == binding
    assert TOKEN in w.reads and DELETION_MARKER in w.reads and USER not in w.reads

    w.db.rows[DELETION_MARKER] = {'wipe_status': 'completed'}
    with pytest.raises(privacy.BatchPrivacyBlocked, match='account_deleted'):
        protocol._run(lambda tx: protocol.checked(tx, 'unit'))


# --- mode parsing and rollout cohort ----------------------------------------------------------
@pytest.mark.parametrize(
    'raw, expected',
    [('', 'off'), ('off', 'off'), ('shadow', 'shadow'), ('ON', 'on'), ('serve', 'off'), ('true', 'off'), ('1', 'off')],
)
def test_unknown_values_are_off(raw, expected, monkeypatch):
    from config import refactor_modes

    monkeypatch.setitem(refactor_modes.SHADOW_EXPIRES, 'BPP_CERT_MODE', '2999-01-01')
    assert cert.mode({'BPP_CERT_MODE': raw}) == expected


def test_expired_shadow_is_off(monkeypatch):
    from config import refactor_modes

    monkeypatch.setattr(refactor_modes, 'SHADOW_EXPIRES', {'BPP_CERT_MODE': '2026-01-01'})
    assert cert.mode({'BPP_CERT_MODE': 'shadow'}) == 'off'
    assert cert.mode({'BPP_CERT_MODE': 'on'}) == 'on'


def test_on_serves_only_the_lever_cohort(w, monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 0}))
    assert cert.owner_mode(UID) == 'shadow'
    assert w.check() == 7 and w.certificate() is not None
    w.reads.clear()
    assert w.check() == 7
    assert w.walked(), 'outside the cohort the live walk still decides'


_REAL_PARALLEL_SAMPLE = cert.parallel_sample


def _sampled_uid(want: bool) -> str:
    return next(f'uid-{n}' for n in range(100_000) if _REAL_PARALLEL_SAMPLE(f'uid-{n}') is want)


def test_parallel_sample_is_one_percent_of_the_serving_cohort():
    sampled = sum(_REAL_PARALLEL_SAMPLE(f'uid-{n}') for n in range(20_000))
    assert 140 <= sampled <= 260


def test_on_keeps_a_one_percent_live_sample_comparing_by_cohort(w, monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 100}))
    monkeypatch.setattr(cert, 'parallel_sample', _REAL_PARALLEL_SAMPLE)
    assert cert.owner_mode(_sampled_uid(False)) == 'on'
    assert cert.owner_mode(_sampled_uid(True)) == 'sample'
    monkeypatch.setattr(cert, 'parallel_sample', lambda _uid: True)
    assert cert.owner_mode(UID) == 'sample'
    agree = count(cert.DECISIONS, 'store_post_intake', 'sample', 'agree')
    hits = count(cert.HITS, 'store_post_intake', 'sample')
    assert w.check() == 7 and w.certificate() is not None
    w.reads.clear()
    assert w.check() == 7
    assert w.walked(), 'the sampled owner still walks live while on'
    assert count(cert.HITS, 'store_post_intake', 'sample') == hits + 1
    assert count(cert.DECISIONS, 'store_post_intake', 'sample', 'agree') == agree + 2


def test_serving_fallbacks_are_not_counted_as_comparisons(w, monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 100}))
    monkeypatch.setattr(cert, 'parallel_sample', lambda _uid: False)
    before = sum(count(cert.DECISIONS, 'store_post_intake', c, o) for c in cert.COHORTS for o in cert.OUTCOMES)
    assert w.check() == 7
    after = sum(count(cert.DECISIONS, 'store_post_intake', c, o) for c in cert.COHORTS for o in cert.OUTCOMES)
    assert after == before


def test_off_never_touches_redis_or_the_epoch(w, monkeypatch):
    monkeypatch.setenv('BPP_CERT_MODE', 'off')
    assert w.check() == 7
    assert EPOCH not in w.reads and w.redis.keys() == []


# --- minting and serving ----------------------------------------------------------------------
def test_live_walk_mints_and_the_next_check_reads_only_token_and_deletion_marker(w):
    assert w.check() == 7
    entry = w.certificate()
    assert entry.issued_at == T0.timestamp() and entry.generation == 7 and entry.epoch == 'e' * 32
    assert UID.encode() not in w.redis.keys()[0] and b'source' not in w.redis.get(w.redis.keys()[0])
    w.reads.clear()
    hits = count(cert.HITS, 'store_post_intake', 'on')
    assert w.check() == 7
    assert w.reads == [TOKEN, DELETION_MARKER]
    assert count(cert.HITS, 'store_post_intake', 'on') == hits + 1


def test_a_hit_never_extends_issued_at(w):
    w.check()
    w.now[0] = T0 + timedelta(seconds=100)
    w.check()
    assert w.certificate().issued_at == T0.timestamp()


def test_redirect_hops_are_covered(w):
    w.db.rows[SOURCE] = {'deleted': True, 'sync_merged_into': 'other'}
    assert w.check() == 7
    w.reads.clear()
    assert w.check(ids=('other',)) == 7
    assert w.reads == [TOKEN, DELETION_MARKER]


def test_shadow_never_serves_and_counts_agreement(w, monkeypatch):
    monkeypatch.setenv('BPP_CERT_MODE', 'shadow')
    w.check()
    agree = count(cert.DECISIONS, 'store_post_intake', 'shadow', 'agree')
    shadow_hits = count(cert.HITS, 'store_post_intake', 'shadow')
    w.reads.clear()
    assert w.check() == 7
    assert w.walked()
    assert count(cert.DECISIONS, 'store_post_intake', 'shadow', 'agree') == agree + 1
    assert count(cert.HITS, 'store_post_intake', 'shadow') == shadow_hits + 1


def test_shadow_counts_an_unfenced_change_as_cert_allow_full_deny(w, monkeypatch):
    """An unfenced writer (Go before SCA-6041, console) tombstones without rotating the token."""
    w.check()
    w.db.rows[TOMBSTONE] = {}
    monkeypatch.setenv('BPP_CERT_MODE', 'shadow')
    unsafe = count(cert.DECISIONS, 'store_post_intake', 'shadow', 'cert_allow_full_deny')
    with pytest.raises(privacy.BatchPrivacyBlocked, match='conversation_deleted'):
        w.check()
    assert count(cert.DECISIONS, 'store_post_intake', 'shadow', 'cert_allow_full_deny') == unsafe + 1
    # This is exactly the exposure the 1 h shadow gate and SCA-6041 exist for:
    # in on mode the certificate would still allow within its lifetime.
    monkeypatch.setenv('BPP_CERT_MODE', 'on')
    assert w.check() == 7


# --- invalidation -----------------------------------------------------------------------------
def test_token_rotation_invalidates(w):
    w.check()
    w.db.rows[TOKEN] = {**w.db.rows[TOKEN], 'memo_token': 'b' * 32}
    w.db.rows[TOMBSTONE] = {}
    mismatches = count(cert.FALLBACKS, 'store_post_intake', 'mismatch')
    with pytest.raises(privacy.BatchPrivacyBlocked, match='conversation_deleted'):
        w.check()
    assert count(cert.FALLBACKS, 'store_post_intake', 'mismatch') == mismatches + 1


def test_server_revision_alone_invalidates(w):
    w.check()
    w.revision[0] += timedelta(seconds=1)  # the same opaque token replayed by another writer
    w.reads.clear()
    w.check()
    assert w.walked()


@pytest.mark.parametrize('field', ['blocked', 'purging', 'memo_blocked'])
def test_blocked_purging_or_memo_blocked_owner_never_accepts(w, field):
    w.check()
    w.db.rows[TOKEN] = {**w.db.rows[TOKEN], field: True}
    w.reads.clear()
    try:
        w.check()
    except privacy.BatchPrivacyBlocked:
        pass
    assert w.walked() or USER in w.reads


def test_generation_and_expected_generation_mismatch_walk(w):
    w.check()
    w.reads.clear()
    with pytest.raises(privacy.BatchPrivacyBlocked, match='privacy_generation_changed'):
        w.check(expected_generation=8)
    assert USER in w.reads


def test_scope_widening_walks_and_mints_the_union(w):
    w.check(ids=('source',))
    scopes = count(cert.FALLBACKS, 'store_post_intake', 'scope')
    w.reads.clear()
    assert w.check(ids=('source', 'other')) == 7
    assert OTHER in w.reads
    assert count(cert.FALLBACKS, 'store_post_intake', 'scope') == scopes + 1
    w.reads.clear()
    assert w.check(ids=('other',)) == 7
    assert w.reads == [TOKEN, DELETION_MARKER]


# --- server-time expiry -----------------------------------------------------------------------
@pytest.mark.parametrize(
    'site, age, hit',
    [
        ('store_intake', 300 - 270, True),
        ('store_intake', 300 - 269, False),
        ('store_post_intake', 300 - 269, True),
        ('store_post_intake', 900 - 270, True),
        ('store_post_intake', 900 - 269, False),
        ('projection_session', 900 - 270, True),
        ('projection_session', 900 - 269, False),
    ],
)
def test_expiry_is_static_per_site_and_uses_server_time(w, site, age, hit):
    """No token rotation: only server time moves. The 270 s Firestore transaction
    lifetime is reserved inside L, so an accepted commit lands by issued_at + L."""
    w.check()
    w.now[0] = T0 + timedelta(seconds=age)
    w.reads.clear()
    w.check(site=site)
    assert (w.reads == [TOKEN, DELETION_MARKER]) is hit


def test_intake_never_accepts_an_entry_older_than_300s_even_one_minted_later(w):
    w.now[0] = T0
    w.check(site='projection_session')  # minted after intake, post-intake site
    w.now[0] = T0 + timedelta(seconds=290)
    w.reads.clear()
    w.check(site='store_intake')
    assert w.walked()


def test_store_site_defaults_to_intake_and_admission_wins_over_post_intake():
    assert cert.store_site() == 'store_intake'
    with cert.post_intake_scope():
        assert cert.store_site() == 'store_post_intake'
        with cert.intake_scope():
            assert cert.store_site() == 'store_intake'


def test_listed_post_intake_origins_only(monkeypatch):
    from database import firestore_read_origin

    monkeypatch.setattr(firestore_read_origin, 'current_read_origin', lambda: 'http:/v2/sync-local-files')
    assert cert.store_site() == 'store_intake'
    monkeypatch.setattr(firestore_read_origin, 'current_read_origin', lambda: 'http:/v2/enrichment/run')
    assert cert.store_site() == 'store_post_intake'
    with cert.intake_scope():
        assert cert.store_site() == 'store_intake'


def test_unlisted_site_never_uses_a_certificate(w):
    w.check()
    w.reads.clear()
    w.check(site='some_new_site')
    assert w.walked()


# --- attempt-local acceptance and the commit budget -------------------------------------------
def test_retry_that_crosses_expiry_walks_in_that_attempt(w):
    """No token rotation: the retry's own token read is past issued_at + L - 270 s."""
    w.check()
    first = w.transaction()
    w.now[0] = T0 + timedelta(seconds=620)
    w.reads.clear()
    w.check(tx=first)
    assert w.reads == [TOKEN, DELETION_MARKER] and cert.transaction_id(first) in cert._accepted
    retry = w.transaction()  # a retry is a new transaction id and a new token read
    w.now[0] = T0 + timedelta(seconds=640)
    w.reads.clear()
    w.check(tx=retry)
    assert w.walked() and cert.transaction_id(retry) not in cert._accepted


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cert.time, 'monotonic', lambda: now[0])
    return now


def accept(w, tx, sent, site='store_post_intake'):
    return cert.register_acceptance(tx, sent, site, w.db, cert.global_epoch(w.db))


def test_commit_budget_aborts_a_slow_attempt(w, clock):
    tx = w.transaction()
    assert accept(w, tx, 1000.0)
    clock[0] = 1000.0 + cert.COMMIT_BUDGET_SECONDS + 0.001
    budget = count(cert.FALLBACKS, 'store_post_intake', 'commit_budget')
    with pytest.raises(google_errors.Aborted):
        cert.enforce_commit({'transaction': tx._id, 'writes': []}, {})
    assert count(cert.FALLBACKS, 'store_post_intake', 'commit_budget') == budget + 1
    assert tx._id not in cert._accepted  # never carried to the retry
    assert cert.inflight('txn') == 0, 'an aborted attempt leaves the drain count'


def test_commit_inside_budget_gets_the_deadline_and_no_resend(w, clock):
    tx = w.transaction()
    assert accept(w, tx, 1000.0)
    assert accept(w, tx, 1005.0)  # earliest send wins
    assert cert.inflight('txn') == 1, 'one attempt counts once'
    clock[0] = 1000.0 + cert.COMMIT_BUDGET_SECONDS - 0.5
    kwargs = {'timeout': 60.0, 'retry': object()}
    assert cert.enforce_commit({'transaction': tx._id}, kwargs) == tx._id
    assert kwargs == {'timeout': cert.COMMIT_DEADLINE_SECONDS, 'retry': None}
    untouched = {'timeout': 60.0}
    assert cert.enforce_commit({'transaction': b'other-attempt'}, untouched) is None
    assert untouched == {'timeout': 60.0}


def test_commit_budget_is_wired_into_the_installed_commit_fence():
    from database import batch_privacy_write_fence as fence

    assert 'enforce_certificate_commit(source, kwargs)' in inspect.getsource(fence._wrap_commit)


def test_unbegun_or_read_only_transaction_never_accepts(w):
    w.check()
    for tx in (w.db.transaction(), w.transaction()):
        if tx._id is not None:
            tx._read_only = True
        w.reads.clear()
        privacy.assert_batch_write_allowed(w.db, tx, UID, conversation_ids=['source'], cert_site='store_post_intake')
        assert w.walked()


def test_registry_full_fails_closed(w, monkeypatch):
    w.check()
    monkeypatch.setattr(cert, '_ACCEPTED_MAX', 0)
    w.reads.clear()
    assert w.check() == 7
    assert w.walked()


# --- global epoch -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    'row',
    [
        None,
        {'value': 'e' * 32, 'seq': 2, 'frozen': True},
        {'value': 7, 'seq': 2, 'frozen': False},
        {'value': 'e' * 32, 'seq': 2},
        {'value': 'e' * 32, 'frozen': False},
        {'value': 'e' * 32, 'seq': True, 'frozen': False},
    ],
)
def test_missing_frozen_or_malformed_epoch_never_mints_or_accepts(w, row):
    w.check()  # a certificate under the good epoch
    cert._epochs.clear()
    if row is None:
        del w.db.rows[EPOCH]
    else:
        w.db.rows[EPOCH] = row
    w.redis.flushall()
    w.reads.clear()
    assert w.check() == 7
    assert w.walked() and w.certificate() is None, 'no mint'
    # and an entry minted before the freeze is not accepted either
    w.db.rows[EPOCH] = {'value': 'e' * 32, 'seq': 1, 'frozen': False}
    cert._epochs.clear()
    cert._epoch_floors.clear()
    w.check()
    cert._epochs.clear()
    if row is None:
        del w.db.rows[EPOCH]
    else:
        w.db.rows[EPOCH] = row
    w.reads.clear()
    w.check()
    assert w.walked()


def test_unreadable_epoch_is_frozen_for_5s_then_read_again(w, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(cert.time, 'monotonic', lambda: clock[0])
    w.epoch_error = True
    epochs = count(cert.EPOCH_FETCHES, 'unreadable')
    assert w.check() == 7 and w.certificate() is None
    w.check()
    assert count(cert.EPOCH_FETCHES, 'unreadable') == epochs + 1  # cached as frozen
    w.epoch_error = False
    clock[0] += cert.EPOCH_UNREADABLE_SECONDS
    w.check()
    assert w.certificate() is not None


def test_epoch_is_cached_60s_and_a_new_value_invalidates(w, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(cert.time, 'monotonic', lambda: clock[0])
    w.check()
    w.db.rows[EPOCH] = {'value': 'f' * 32, 'seq': 2, 'frozen': False}
    w.reads.clear()
    w.check()
    assert w.reads == [TOKEN, DELETION_MARKER], 'served within the 60 s convergence window'
    clock[0] += cert.EPOCH_CACHE_SECONDS
    w.reads.clear()
    w.check()
    assert w.walked(), 'a new epoch value kills every earlier certificate'


# --- drain mechanism 1: monotonic epoch --------------------------------------------------------
def _held(w):
    entry = cert._epochs[w.db._database_string]
    return entry.state, entry.seq


def test_inflight_refresh_returning_the_older_doc_after_the_freeze_is_discarded(w, clock, monkeypatch):
    """Two refreshes race: the one sent first returns the pre-freeze doc after the freeze installed."""
    assert cert.global_epoch(w.db) == cert.Epoch('e' * 32, 1)
    clock[0] += cert.EPOCH_CACHE_SECONDS  # the cache expired: the next check refreshes
    original = StrictFirestoreDocument.get
    old_doc = {'value': 'e' * 32, 'seq': 1, 'frozen': False}
    started = []

    def slow_get(ref, **kwargs):
        if ref.path == EPOCH and not started:
            started.append(clock[0])
            # While this read is in flight, the freeze commits and a later-sent refresh installs it.
            w.db.rows[EPOCH] = {'value': 'f' * 32, 'seq': 2, 'frozen': True}
            clock[0] += 1
            assert cert.global_epoch(w.db) is None and _held(w) == ('frozen', 2)
            w.db.rows[EPOCH] = old_doc  # what the slow read observed
            try:
                return original(ref, **kwargs)
            finally:
                w.db.rows[EPOCH] = {'value': 'f' * 32, 'seq': 2, 'frozen': True}
        return original(ref, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', slow_get)
    stale = count(cert.EPOCH_FETCHES, 'stale_read')
    assert cert.global_epoch(w.db) is None, 'the older doc is discarded: the process stays frozen'
    assert _held(w) == ('frozen', 2) and count(cert.EPOCH_FETCHES, 'stale_read') == stale + 1


def test_a_lower_seq_is_never_served_even_when_read_later(w, clock):
    """A restored doc with an older seq: a warm process accepts nothing until a higher seq."""
    w.check()
    assert w.certificate() is not None
    w.db.rows[EPOCH] = {'value': 'r' * 32, 'seq': 5, 'frozen': False}
    clock[0] += cert.EPOCH_CACHE_SECONDS
    assert cert.global_epoch(w.db) == cert.Epoch('r' * 32, 5)
    w.db.rows[EPOCH] = {'value': 'e' * 32, 'seq': 1, 'frozen': False}  # restored to the old doc
    clock[0] += cert.EPOCH_CACHE_SECONDS
    assert cert.global_epoch(w.db) is None and _held(w) == ('regressed', None)
    w.reads.clear()
    w.check()
    assert w.walked(), 'the certificate minted under the restored value is not accepted'
    w.db.rows[EPOCH] = {'value': 'n' * 32, 'seq': 6, 'frozen': False}
    clock[0] += cert.EPOCH_UNREADABLE_SECONDS
    assert cert.global_epoch(w.db) == cert.Epoch('n' * 32, 6)


def test_equal_seq_with_different_content_is_malformed(w, clock):
    assert cert.global_epoch(w.db) is not None
    w.db.rows[EPOCH] = {'value': 'x' * 32, 'seq': 1, 'frozen': False}
    clock[0] += cert.EPOCH_CACHE_SECONDS
    assert cert.global_epoch(w.db) is None and _held(w)[0] == 'malformed'


def test_authority_expires_60s_after_the_read_was_sent(w, clock, monkeypatch):
    """The convergence bound: an epoch read sent before a freeze is unusable 60 s after it was sent."""
    original = StrictFirestoreDocument.get

    def slow_get(ref, **kwargs):
        result = original(ref, **kwargs)
        if ref.path == EPOCH:
            clock[0] += 10  # the read takes 10 s to return
        return result

    monkeypatch.setattr(StrictFirestoreDocument, 'get', slow_get)
    sent = clock[0]
    epoch = cert.global_epoch(w.db)
    entry = cert._epochs[w.db._database_string]
    assert epoch is not None and entry.sent == sent and entry.expires == sent + cert.EPOCH_CACHE_SECONDS


def test_a_cold_process_joining_during_a_restore_accepts_nothing(w, clock, monkeypatch):
    """Restore keeps both modes off until the fresh epoch is verified, so a cold process reads nothing."""
    w.check()
    w.db.rows[EPOCH] = {'value': 'e' * 32, 'seq': 1, 'frozen': False}  # the restored, older doc
    monkeypatch.setenv('BPP_CERT_MODE', 'off')
    for name in ('_epochs', '_epoch_floors'):
        monkeypatch.setattr(cert, name, {})  # cold: no prior seq
    w.reads.clear()
    assert w.check() == 7 and w.walked() and EPOCH not in w.reads
    assert cert.authorize_precall(w.db, UID, ('source',), 'stt_precall').source == 'off'
    assert cert._epochs == {}, 'mode off never consults the epoch'
    # restore-finish writes a fresh seq and value; only then the modes come back on
    w.db.rows[EPOCH] = {'value': 'n' * 32, 'seq': 1_800_000_000_000, 'frozen': False}
    monkeypatch.setenv('BPP_CERT_MODE', 'on')
    w.reads.clear()
    w.check()
    assert w.walked(), 'the certificate minted before the restore is never accepted'
    w.redis.flushall()
    w.check()
    w.reads.clear()
    w.check()
    assert not w.walked(), 'a certificate minted under the fresh epoch serves'


# --- drain mechanism 2: convergence gauge -------------------------------------------------------
def _series(gauge):
    from prometheus_client import REGISTRY  # noqa: F401  (the gauges live in the default registry)

    return {
        tuple(sorted(sample.labels.items())): sample.value for metric in gauge.collect() for sample in metric.samples
    }


def _mine(series):
    pod = cert.process_labels()[2]
    return {key: value for key, value in series.items() if dict(key)['pod'] == pod}


def test_epoch_seen_reports_the_installed_seq_after_the_cache_updates(w, clock, monkeypatch):
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('K_REVISION', 'backend-sync-00042-abc')
    cert.global_epoch(w.db)
    seen = {dict(key)['seq']: (dict(key), value) for key, value in _mine(_series(cert.EPOCH_SEEN)).items()}
    labels, value = seen['1']
    assert labels['frozen'] == 'false' and labels['service'] == 'backend-sync'
    assert labels['revision'] == 'backend-sync-00042-abc'
    assert value > 1_000_000_000, 'the unix time its authority expires'
    w.db.rows[EPOCH] = {'value': 'f' * 32, 'seq': 2, 'frozen': True}
    clock[0] += cert.EPOCH_CACHE_SECONDS
    cert.global_epoch(w.db)
    seen = {dict(key)['seq']: (dict(key), value) for key, value in _mine(_series(cert.EPOCH_SEEN)).items()}
    assert seen['2'][0]['frozen'] == 'true' and '1' not in seen, 'the superseded series is retired'


def test_cloud_run_and_worker_group_scrapes_keep_the_drain_series():
    import re
    from pathlib import Path

    from utils.sync import worker_metrics, worker_privacy_metrics

    root = Path(__file__).resolve().parents[2] / 'deploy'
    for config in (
        'cloud_run_gmp_sidecar.yaml',
        'cloud_run_gmp_sync.yaml',
        'cloud_run_gmp_backend_sync.yaml',
    ):
        (line,) = [line for line in (root / config).read_text().splitlines() if 'privacy_ttl_cache_disabled' in line]
        pattern = line.split('regex:', 1)[1].strip().strip("'")
        for name in ('bpp_global_epoch_seen', 'bpp_cert_inflight'):
            assert re.fullmatch(pattern, name), (config, name)
    for name in ('bpp_global_epoch_seen', 'bpp_cert_inflight'):
        assert name in worker_metrics._SUM_GAUGES, 'both backend-sync workers are exported, not the first only'
        assert name in worker_privacy_metrics.RUNTIME_GAUGES, 'the executing sync job child is exported'


# --- drain mechanism 3: in-flight attempts ------------------------------------------------------
def test_acceptance_is_atomic_against_the_installed_epoch(w, clock):
    """An epoch that changed between the evaluation and the acceptance is not counted: walk live."""
    epoch = cert.global_epoch(w.db)
    w.db.rows[EPOCH] = {'value': 'f' * 32, 'seq': 2, 'frozen': True}
    clock[0] += cert.EPOCH_CACHE_SECONDS
    assert cert.global_epoch(w.db) is None
    assert not cert.register_acceptance(w.transaction(), clock[0], 'store_post_intake', w.db, epoch)
    assert cert.inflight('txn') == 0


def test_a_check_racing_a_freeze_walks_live(w, monkeypatch):
    w.check()
    real = cert.evaluate

    def evaluate_then_freeze(*args, **kwargs):
        result = real(*args, **kwargs)
        w.db.rows[EPOCH] = {'value': 'f' * 32, 'seq': 2, 'frozen': True}
        cert._epochs.clear()
        cert.global_epoch(w.db)  # another thread installs the freeze before the acceptance
        return result

    monkeypatch.setattr(cert, 'evaluate', evaluate_then_freeze)
    w.reads.clear()
    assert w.check() == 7
    assert w.walked() and cert.inflight('txn') == 0


def _commit_fence():
    from database import batch_privacy_write_fence as fence

    return fence


@pytest.mark.parametrize(
    'error, ambiguous',
    [
        (None, False),
        (google_errors.Aborted('contention'), False),
        (google_errors.FailedPrecondition('stale'), False),
        (google_errors.DeadlineExceeded('unknown outcome'), True),
        (google_errors.ServiceUnavailable('unknown outcome'), True),
        (ConnectionResetError('transport'), True),
    ],
)
def test_txn_count_ends_on_every_commit_path_and_keeps_ambiguous_commits(w, clock, error, ambiguous):
    fence = _commit_fence()
    tx = w.transaction()
    assert accept(w, tx, clock[0])
    assert cert.inflight('txn') == 1

    def commit(_client, request=None, **_kwargs):
        if error is not None:
            raise error
        from google.cloud.firestore_v1.types import CommitResponse

        return CommitResponse()

    wrapped = fence._wrap_commit(commit)
    request = {'database': 'projects/p/databases/(default)', 'writes': [], 'transaction': tx._id}
    if error is None:
        wrapped(object(), request=request)
    else:
        with pytest.raises(type(error)):
            wrapped(object(), request=request)
    fence._wrap_rollback(lambda _client, request=None, **_kwargs: None)(
        object(), request={'database': 'd', 'transaction': tx._id}
    )
    if not ambiguous:
        assert cert.inflight('txn') == 0
        return
    # An ambiguous commit is still counted after the counter would have reached zero,
    # including after the SDK's rollback, until its server deadline.
    assert cert.inflight('txn') == 1
    clock[0] += cert.FIRESTORE_TRANSACTION_LIFETIME_SECONDS - 1
    assert cert.inflight('txn') == 1
    clock[0] += 2
    assert cert.inflight('txn') == 0


def test_txn_count_ends_when_the_commit_request_cannot_be_prepared(w, clock, monkeypatch):
    fence = _commit_fence()
    tx = w.transaction()
    assert accept(w, tx, clock[0])
    monkeypatch.setattr(fence, 'augment_commit', lambda *_a, **_k: (_ for _ in ()).throw(ValueError('refused')))
    with pytest.raises(ValueError):
        fence._wrap_commit(lambda *_a, **_k: None)(object(), request={'writes': [], 'transaction': tx._id})
    assert cert.inflight('txn') == 0


def test_txn_count_ends_on_rollback_and_at_the_server_deadline(w, clock):
    fence = _commit_fence()
    rolled, abandoned = w.transaction(), w.transaction()
    assert accept(w, rolled, clock[0]) and accept(w, abandoned, clock[0])
    assert cert.inflight('txn') == 2
    with pytest.raises(RuntimeError):

        def rollback(_client, request=None, **_kwargs):
            raise RuntimeError('rollback RPC failed')

        fence._wrap_rollback(rollback)(object(), request={'database': 'd', 'transaction': rolled._id})
    assert cert.inflight('txn') == 1, 'a rollback ends its attempt even when the RPC fails'
    clock[0] += cert.FIRESTORE_TRANSACTION_LIFETIME_SECONDS + 0.1
    assert cert.inflight('txn') == 0, 'an attempt nobody ended cannot commit past the server lifetime'


def test_rollback_and_commit_are_wired_into_the_installed_fence():
    from google.cloud.firestore_v1.services.firestore import FirestoreAsyncClient, FirestoreClient

    from database import _client  # noqa: F401  installs the fence

    for cls in (FirestoreClient, FirestoreAsyncClient):
        assert getattr(cls.commit, '_omi_batch_privacy_fence', False)
        assert getattr(cls.rollback, '_omi_batch_privacy_fence', False)


def test_external_hold_ends_with_its_scope_on_success_and_on_raise(w):
    w.check()
    with cert.authorize_precall(w.db, UID, ('source',), 'stt_precall') as permit:
        assert permit.source == 'certificate' and cert.inflight('external') == 1
    assert cert.inflight('external') == 0
    with pytest.raises(RuntimeError):
        with cert.authorize_precall(w.db, UID, ('source',), 'stt_precall'):
            raise RuntimeError('vendor failed')
    assert cert.inflight('external') == 0
    permit.close()
    assert cert.inflight('external') == 0, 'release is idempotent'


def test_a_stale_permit_releases_its_hold_when_rechecked(w, clock):
    w.check()
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert cert.inflight('external') == 1
    clock[0] += cert.PRECALL_MARGIN_SECONDS + 0.1
    with cert.ensure_precall(w.db, UID, ('source',), 'stt_precall', permit) as again:
        assert again is not permit and cert.inflight('external') == 1
    assert cert.inflight('external') == 0


def test_timed_out_request_with_a_late_result_stays_counted_until_the_worker_ends(w):
    """A client timeout is not proof the work stopped: the worker thread keeps the hold."""
    import concurrent.futures
    import threading

    w.check()
    release = threading.Event()
    results = []
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        with pytest.raises(concurrent.futures.TimeoutError):
            with cert.authorize_precall(w.db, UID, ('source',), 'stt_precall') as permit:
                future = pool.submit(lambda: release.wait(5) and results.append('late result'))
                permit.track(future)
                future.result(timeout=0.01)  # the caller gives up
        assert cert.inflight('external') == 1, 'the scope ended but the vendor call has not'
        release.set()
        future.result(timeout=5)
    assert results == ['late result'] and cert.inflight('external') == 0


def test_a_serving_owner_precall_fallback_is_not_a_comparison(w):
    """Panel review-20261203t050735-2fe9 F2: an 'on' fallback walk never lands in the shadow cohort."""
    before = {
        (cohort, outcome): count(cert.DECISIONS, 'stt_precall', cohort, outcome)
        for cohort in cert.COHORTS
        for outcome in cert.OUTCOMES
    }
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')  # miss: walks live
    assert permit.source == 'live'
    w.db.rows[TOMBSTONE] = {}
    with pytest.raises(privacy.BatchPrivacyBlocked):
        cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    after = {key: count(cert.DECISIONS, 'stt_precall', *key) for key in before}
    assert after == before


def test_shadow_and_live_permits_hold_nothing(w, monkeypatch):
    w.check()
    monkeypatch.setenv('BPP_CERT_MODE', 'shadow')
    with cert.authorize_precall(w.db, UID, ('source',), 'stt_precall') as permit:
        assert permit.source == 'shadow' and cert.inflight('external') == 0


# --- one Redis behaviour: walk live, never raise ----------------------------------------------
def test_redis_errors_walk_live(w, monkeypatch):
    from redis.exceptions import ConnectionError

    w.check()

    def broken(*args, **kwargs):
        raise ConnectionError('synthetic outage')

    monkeypatch.setattr(w.redis, 'get', broken)
    monkeypatch.setattr(w.redis, 'set', broken)
    w.reads.clear()
    assert w.check() == 7
    assert w.walked()
    # During the cooldown the check is not even attempted.
    w.reads.clear()
    down = count(cert.FALLBACKS, 'store_post_intake', 'redis_down')
    assert w.check() == 7
    assert w.walked() and count(cert.FALLBACKS, 'store_post_intake', 'redis_down') == down + 1


def test_malformed_entry_walks_live(w):
    w.check()
    (key,) = w.redis.keys()
    w.redis.set(key, b'[1, 2]')
    w.reads.clear()
    assert w.check() == 7
    assert w.walked()


def test_unreadable_token_keeps_raising_and_never_mints(w, monkeypatch):
    from database import privacy_check_metrics as metrics

    def broken(*args, **kwargs):
        raise google_errors.ServiceUnavailable('synthetic outage')

    monkeypatch.setattr(metrics, 'read_snapshot', broken)
    with pytest.raises(google_errors.ServiceUnavailable):
        w.check()
    assert w.redis.keys() == []


def test_negative_cache_walk_never_mints(w, monkeypatch):
    monkeypatch.setenv(
        'FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 100, 'privacy_negative_lookup_cache': 100})
    )
    w.check()
    assert w.certificate() is None


def test_old_v1_entries_are_never_read(w):
    w.redis.set(f'batch-privacy-owner:v1:x:{OWNER}', b'anything')
    w.reads.clear()
    w.check()
    assert w.walked()


# --- Postgres store exclusion -----------------------------------------------------------------
def test_postgres_store_never_uses_a_certificate():
    from database.jobstore import postgres_store

    source = inspect.getsource(postgres_store.PostgresStore.check_privacy_for)
    assert 'cert_site' not in source


def test_check_without_a_site_never_touches_redis(w):
    privacy.assert_batch_write_allowed(w.db, w.transaction(), UID, conversation_ids=['source'])
    assert w.redis.keys() == []


# --- nontransactional pre-call checks ---------------------------------------------------------
def test_precall_off_reads_nothing(w, monkeypatch):
    monkeypatch.setenv('BPP_CERT_MODE', 'off')
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert permit.source == 'off' and w.reads == []


def test_precall_hit_reads_one_token_and_miss_walks_without_minting(w):
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert permit.source == 'live' and w.certificate() is None, 'nontransactional walks never mint'
    w.check()  # a transactional walk mints
    w.reads.clear()
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall', expected_generation=7)
    assert permit.source == 'certificate' and w.reads == [TOKEN]


def test_precall_uses_a_5s_margin(w):
    w.check()
    w.now[0] = T0 + timedelta(seconds=900 - 5)
    w.reads.clear()
    assert cert.authorize_precall(w.db, UID, ('source',), 'summary_precall').source == 'certificate'
    w.now[0] = T0 + timedelta(seconds=900 - 4)
    assert cert.authorize_precall(w.db, UID, ('source',), 'summary_precall').source == 'live'


def test_stale_permit_is_checked_again_and_a_revocation_refuses(w, monkeypatch):
    w.check()
    clock = [500.0]
    monkeypatch.setattr(cert.time, 'monotonic', lambda: clock[0])
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert cert.ensure_precall(w.db, UID, ('source',), 'stt_precall', permit) is permit
    clock[0] += cert.PRECALL_MARGIN_SECONDS + 0.1
    w.db.rows[TOKEN] = {**w.db.rows[TOKEN], 'memo_token': 'c' * 32}  # fenced revocation
    w.db.rows[TOMBSTONE] = {}
    stale = count(cert.FALLBACKS, 'stt_precall', 'precall_stale')
    with pytest.raises(privacy.BatchPrivacyBlocked):
        cert.ensure_precall(w.db, UID, ('source',), 'stt_precall', permit)
    assert count(cert.FALLBACKS, 'stt_precall', 'precall_stale') == stale + 1


def test_precall_shadow_compares_and_only_observes(w, monkeypatch):
    """Shadow keeps provider behaviour: the refusal is recorded as would_deny, never raised."""
    w.check()
    w.db.rows[TOMBSTONE] = {}  # unfenced change: certificate still matches
    monkeypatch.setenv('BPP_CERT_MODE', 'shadow')
    unsafe = count(cert.DECISIONS, 'stt_precall', 'shadow', 'cert_allow_full_deny')
    would_deny = count(cert.PRECALL_OBSERVED, 'stt_precall', 'precall', 'would_deny')
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert permit.source == 'shadow' and not permit.enforce and permit.denied is None
    assert count(cert.DECISIONS, 'stt_precall', 'shadow', 'cert_allow_full_deny') == unsafe + 1
    assert count(cert.PRECALL_OBSERVED, 'stt_precall', 'precall', 'would_deny') == would_deny + 1


def test_transactional_site_is_not_a_precall_site(w):
    assert cert.authorize_precall(w.db, UID, ('source',), 'store_post_intake').source == 'off'


@pytest.mark.parametrize(
    'config',
    [
        'cloud_run_gmp_sidecar.yaml',
        'cloud_run_gmp_sync.yaml',
        'cloud_run_gmp_backend_sync.yaml',
    ],
)
def test_cloud_run_scrapes_keep_the_certificate_metrics(config):
    import re
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / 'deploy' / config).read_text()
    (line,) = [line for line in text.splitlines() if 'privacy_ttl_cache_disabled' in line]
    pattern = line.split('regex:', 1)[1].strip().strip("'")
    for name in (
        'bpp_cert_decision_total',
        'bpp_cert_fallback_total',
        'bpp_cert_hit_total',
        'bpp_cert_mint_total',
        'bpp_cert_global_epoch_fetch_total',
        'bpp_cert_precall_observed_total',
        'bpp_cert_precall_dispatch_total',
        'bpp_cert_global_epoch_state',
        'bpp_cert_mode',
    ):
        assert re.fullmatch(pattern, name), (config, name)


def test_epoch_operator_script_requires_a_reason_and_dry_runs_by_default(tmp_path):
    from unittest.mock import MagicMock

    from scripts import bpp_cert_epoch as ops

    client = MagicMock()
    receipts = ops.Receipts(tmp_path / 'receipts.jsonl')
    with pytest.raises(SystemExit):
        ops.run(client, 'freeze', ' ', apply=True, receipts=receipts)
    with pytest.raises(SystemExit):
        ops.run(client, 'freeze', 'edit', apply=True, receipts=None)
    for action in ('provision', 'freeze', 'unfreeze', 'restore-finish'):
        assert ops.run(client, action, 'drill', apply=False, receipts=receipts) == {'action': action, 'applied': False}
    reference = client.collection.return_value.document.return_value
    assert not reference.create.called and not reference.update.called and not reference.get.called
    assert receipts.entries() == []
